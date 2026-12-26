"""
独立 Python FastAPI AI / OCR 合规服务（无主业务库直写权限）
支持：
- 本地部署 Qwen（vLLM / Ollama OpenAI-Compatible，全异步 + 连接池 + SSE 流式输出）
- 并发信号量限流与排队超时降级保护（LLM_MAX_CONCURRENCY / LLM_QUEUE_TIMEOUT_S）
- 运营审核发布的场景上下文/输出模版分层注入
- 本地 OCR 双模式：默认内嵌 RapidOCR（ONNX Runtime CPU），可选 PaddleOCR HTTP 服务
所有输出必须经 compliance_guard.py 硬拦截。
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .compliance_guard import (
    FORBIDDEN_MEDICAL_PATTERNS,
    OFFLINE_REFERRAL_SUFFIX,
    detect_high_risk,
    sanitize_ai_output,
    validate_plan_draft,
    validate_prompt_template_content,
)
from .ingestion import StructIngestionService
from .llm_client import LocalQwenClient
from .ocr_client import LocalPaddleOCRClient, LocalRapidOCRClient

LOW_CONF_THRESHOLD = 0.85

app = FastAPI(title="VelaHealth AI Compliance Gateway (Local Qwen + RapidOCR)", version="1.4.0")
ingestion_svc = StructIngestionService()
qwen_client = LocalQwenClient()
rapidocr_client = LocalRapidOCRClient()
paddleocr_client = LocalPaddleOCRClient()

# SECURITY_HEADERS_ADDED
MAX_BODY_BYTES = 10 * 1024 * 1024  # 10 MB

@app.middleware("http")
async def _ai_security_middleware(request: Request, call_next):
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > MAX_BODY_BYTES:
        return JSONResponse(status_code=413, content={"detail": "请求体超过安全上限"})
    # 生产环境强制 Fail-Closed：未配置 INTERNAL_AI_API_KEY 一律拒绝 /v1/ 调用
    expected_key = os.environ.get("INTERNAL_AI_API_KEY", "").strip()
    app_env = os.environ.get("APP_ENV", "dev").strip().lower()
    if request.url.path.startswith("/v1/"):
        if app_env in ("prod", "production") and not expected_key:
            return JSONResponse(status_code=503, content={"detail": "AI 网关未配置内部通信密钥，拒绝服务"})
        if expected_key:
            got_key = request.headers.get("x-internal-api-key", "")
            if not hmac.compare_digest(expected_key, got_key):
                return JSONResponse(status_code=401, content={"detail": "无效的内部 AI 网关密钥"})
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if request.url.path.startswith("/v1/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.exception_handler(Exception)
async def _ai_unhandled_exc(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": "AI 网关内部异常，请稍后重试"})


# 并发限流状态（按当前事件循环惰性初始化，支持环境变量热配）
_llm_sem: Optional[asyncio.Semaphore] = None
_llm_sem_limit: int = 0
_llm_in_flight: int = 0
_llm_queued: int = 0

RATE_LIMIT_REPLY = (
    "当前 AI 健康咨询人数较多，已为您暂缓排队。"
    "您可以稍后重试，或直接点击「向健管师咨询」转接人工服务。"
)


def _get_llm_concurrency_config() -> tuple[int, float]:
    max_c = max(1, int(os.environ.get("LLM_MAX_CONCURRENCY", "16")))
    timeout_s = max(0.05, float(os.environ.get("LLM_QUEUE_TIMEOUT_S", "5.0")))
    return max_c, timeout_s


def _get_llm_semaphore() -> tuple[asyncio.Semaphore, int, float]:
    global _llm_sem, _llm_sem_limit
    max_c, timeout_s = _get_llm_concurrency_config()
    if _llm_sem is None or _llm_sem_limit != max_c:
        _llm_sem = asyncio.Semaphore(max_c)
        _llm_sem_limit = max_c
    return _llm_sem, max_c, timeout_s


def _sse_event(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ReportIngestReq(BaseModel):
    raw_ocr_text: str


class ReportImageIngestReq(BaseModel):
    image_base64: str


class ChatReplyReq(BaseModel):
    user_message: str
    rag_context: List[str] = []
    template_code: Optional[str] = None
    context_prompt: Optional[str] = None
    output_template: Optional[str] = None


class PlanDraftReq(BaseModel):
    template_code: str
    scale_codes: List[str] = []


@app.get("/health")
def health() -> Dict[str, Any]:
    max_c, queue_t = _get_llm_concurrency_config()
    return {
        "status": "ok",
        "llm_mode": os.environ.get("LLM_MODE", "local_qwen"),
        "llm_model": qwen_client.model,
        "ocr_mode": os.environ.get("OCR_MODE", "local_rapidocr"),
        "llm_max_concurrency": max_c,
        "llm_queue_timeout_s": queue_t,
        "llm_in_flight": _llm_in_flight,
        "llm_queued": _llm_queued,
    }


@app.post("/v1/ingest/report")
def ingest_report(req: ReportIngestReq) -> Dict[str, Any]:
    items = ingestion_svc.extract_indicators(req.raw_ocr_text)
    return {
        "source_type": "AI",
        "ocr_engine": "text_passthrough",
        "items": items,
        "notice": "仅提取客观指标，不存诊断结论；须用户逐条确认后方可入库。",
    }


@app.post("/v1/ingest/report-image")
def ingest_report_image(req: ReportImageIngestReq) -> Dict[str, Any]:
    """
    默认使用内嵌 RapidOCR（ONNX CPU），可通过 OCR_MODE=local_paddleocr 切换至独立 PaddleOCR 服务。
    低置信度项（<0.85）标记 low_confidence=true，提示前端高亮供用户逐条复核。
    """
    ocr_mode = os.environ.get("OCR_MODE", "local_rapidocr")
    client = paddleocr_client if ocr_mode == "local_paddleocr" else rapidocr_client

    try:
        lines = client.recognize_base64(req.image_base64)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"本地 OCR ({ocr_mode}) 不可用: {exc}") from exc

    raw_text = client.lines_to_raw_text(lines)
    items = ingestion_svc.extract_indicators(raw_text)
    for item in items:
        line_no = item.get("evidence_bbox", {}).get("line", 0)
        if 1 <= line_no <= len(lines):
            conf = float(lines[line_no - 1].get("confidence", 0.0))
            item["evidence_bbox"]["confidence"] = conf
            item["low_confidence"] = conf < LOW_CONF_THRESHOLD
            if lines[line_no - 1].get("text_region"):
                item["evidence_bbox"]["polygon"] = lines[line_no - 1]["text_region"]

    return {
        "source_type": "AI",
        "ocr_engine": ocr_mode,
        "ocr_line_count": len(lines),
        "items": items,
        "notice": "仅提取客观指标，不存诊断结论；低置信度项请重点核对，逐条确认后方可入库。",
    }


@app.post("/v1/chat/reply")
async def chat_reply(req: ChatReplyReq) -> Dict[str, Any]:
    global _llm_in_flight, _llm_queued

    hit_kw = detect_high_risk(req.user_message)
    if hit_kw:
        return {
            "source_type": "SYSTEM",
            "force_handoff": True,
            "rate_limited": False,
            "handoff_reason": f"HIGH_RISK_KEYWORD:{hit_kw}",
            "matched_template_code": None,
            "reply": "检测到您描述的情况可能存在风险，已为您立即转接人工健管师；如有紧急不适请直接前往线下医院就诊或拨打急救电话。",
        }

    # 二次兜底校验运营传入的上下文/模版内容，防止越权提示词
    if req.context_prompt or req.output_template:
        try:
            validate_prompt_template_content(req.context_prompt or "", req.output_template or "")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    llm_mode = os.environ.get("LLM_MODE", "local_qwen")
    sem, _, queue_timeout_s = _get_llm_semaphore()
    acquired = False
    _llm_queued += 1
    try:
        await asyncio.wait_for(sem.acquire(), timeout=queue_timeout_s)
        acquired = True
    except asyncio.TimeoutError:
        return {
            "source_type": "SYSTEM",
            "force_handoff": False,
            "rate_limited": True,
            "matched_template_code": req.template_code,
            "reply": RATE_LIMIT_REPLY,
        }
    finally:
        _llm_queued = max(0, _llm_queued - 1)

    _llm_in_flight += 1
    try:
        if llm_mode == "local_qwen":
            try:
                raw_answer = await qwen_client.achat(
                    req.user_message,
                    req.rag_context,
                    context_prompt=req.context_prompt,
                    output_template=req.output_template,
                )
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"本地 Qwen 服务不可用: {exc}") from exc
        else:
            tpl_note = f"【已匹配模版：{req.template_code}】\n" if req.template_code else ""
            raw_answer = (
                f"{tpl_note}已收到您的问题：{req.user_message[:60]}。"
                + (
                    f"\n参考科普摘要：{req.rag_context[0][:120]}。"
                    if req.rag_context
                    else "\n您可以持续记录饮食、运动与自测指标，或点击「向健管师咨询」转接人工。"
                )
            )
    finally:
        _llm_in_flight = max(0, _llm_in_flight - 1)
        if acquired:
            sem.release()

    safe_text, intercepted, _ = sanitize_ai_output(raw_answer)
    return {
        "source_type": "AI",
        "llm_model": qwen_client.model if llm_mode == "local_qwen" else "fallback_template",
        "matched_template_code": req.template_code,
        "force_handoff": False,
        "rate_limited": False,
        "intercepted": intercepted,
        "reply": safe_text,
    }


@app.post("/v1/chat/reply/stream")
async def chat_reply_stream(req: ChatReplyReq) -> StreamingResponse:
    """
    SSE 流式回复网关：
    - 高风险关键词在进 LLM 前立即拦截（event: handoff -> done）
    - 并发满载/排队超时立即降级提示（event: rate_limited -> done）
    - 实时检测流式缓冲区，若命中违禁诊断/处方表述立即停止推送并发送 event: replace 替换为合规文案
    """
    hit_kw = detect_high_risk(req.user_message)
    if hit_kw:
        async def _handoff_gen() -> AsyncIterator[str]:
            msg = "检测到您描述的情况可能存在风险，已为您立即转接人工健管师；如有紧急不适请直接前往线下医院就诊或拨打急救电话。"
            yield _sse_event("handoff", {"handoff_reason": f"HIGH_RISK_KEYWORD:{hit_kw}", "force_handoff": True})
            yield _sse_event("done", {
                "source_type": "SYSTEM",
                "force_handoff": True,
                "rate_limited": False,
                "intercepted": False,
                "matched_template_code": None,
                "reply": msg,
            })
        return StreamingResponse(_handoff_gen(), media_type="text/event-stream")

    if req.context_prompt or req.output_template:
        try:
            validate_prompt_template_content(req.context_prompt or "", req.output_template or "")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def _stream_gen() -> AsyncIterator[str]:
        global _llm_in_flight, _llm_queued
        llm_mode = os.environ.get("LLM_MODE", "local_qwen")
        sem, _, queue_timeout_s = _get_llm_semaphore()

        acquired = False
        _llm_queued += 1
        try:
            await asyncio.wait_for(sem.acquire(), timeout=queue_timeout_s)
            acquired = True
        except asyncio.TimeoutError:
            yield _sse_event("rate_limited", {"rate_limited": True, "reply": RATE_LIMIT_REPLY})
            yield _sse_event("done", {
                "source_type": "SYSTEM",
                "force_handoff": False,
                "rate_limited": True,
                "intercepted": False,
                "matched_template_code": req.template_code,
                "reply": RATE_LIMIT_REPLY,
            })
            return
        finally:
            _llm_queued = max(0, _llm_queued - 1)

        yield _sse_event("meta", {
            "source_type": "AI",
            "matched_template_code": req.template_code,
            "llm_model": qwen_client.model if llm_mode == "local_qwen" else "fallback_template",
        })

        _llm_in_flight += 1
        buffer = ""
        aborted_unsafe = False
        try:
            if llm_mode == "local_qwen":
                async for piece in qwen_client.achat_stream(
                    req.user_message,
                    req.rag_context,
                    context_prompt=req.context_prompt,
                    output_template=req.output_template,
                ):
                    buffer += piece
                    if any(pat.search(buffer) for pat in FORBIDDEN_MEDICAL_PATTERNS):
                        aborted_unsafe = True
                        break
                    yield _sse_event("delta", {"text": piece})
            else:
                tpl_note = f"【已匹配模版：{req.template_code}】\n" if req.template_code else ""
                full_fb = (
                    f"{tpl_note}已收到您的问题：{req.user_message[:60]}。"
                    "\n您可以持续记录饮食、运动与自测指标，或点击「向健管师咨询」转接人工。"
                )
                for i in range(0, len(full_fb), 12):
                    piece = full_fb[i : i + 12]
                    buffer += piece
                    yield _sse_event("delta", {"text": piece})
                    await asyncio.sleep(0.01)
        except Exception as exc:
            err_msg = f"本地 Qwen 流式服务暂不可用（{exc}），请稍后重试或转接人工健管师。"
            yield _sse_event("replace", {"reply": err_msg})
            yield _sse_event("done", {
                "source_type": "SYSTEM",
                "force_handoff": False,
                "rate_limited": False,
                "intercepted": False,
                "matched_template_code": req.template_code,
                "reply": err_msg,
            })
            return
        finally:
            _llm_in_flight = max(0, _llm_in_flight - 1)
            if acquired:
                sem.release()

        safe_text, intercepted, _ = sanitize_ai_output(buffer)
        if intercepted or aborted_unsafe:
            yield _sse_event("replace", {"reply": safe_text, "intercepted": True})
        elif "AI 生成" not in buffer and "AI生成" not in buffer:
            yield _sse_event("delta", {"text": f"\n{OFFLINE_REFERRAL_SUFFIX}"})

        yield _sse_event("done", {
            "source_type": "AI",
            "force_handoff": False,
            "rate_limited": False,
            "intercepted": bool(intercepted or aborted_unsafe),
            "matched_template_code": req.template_code,
            "reply": safe_text,
        })

    return StreamingResponse(_stream_gen(), media_type="text/event-stream")


@app.post("/v1/plan/draft")
def generate_plan_draft(req: PlanDraftReq) -> Dict[str, Any]:
    try:
        validated = validate_plan_draft(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return validated

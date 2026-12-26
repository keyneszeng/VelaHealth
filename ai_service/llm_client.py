"""
本地部署 Qwen LLM 异步客户端（OpenAI-Compatible 协议，零公网出域）
兼容 vLLM / Ollama / SGLang，默认对接局域网/容器内地址：
  - vLLM:   LLM_BASE_URL=http://qwen:8002/v1,  LLM_MODEL=Qwen/Qwen2.5-7B-Instruct
  - Ollama: LLM_BASE_URL=http://ollama:11434/v1, LLM_MODEL=qwen2.5:7b

并发与安全原则：
1. 全程使用 httpx.AsyncClient + 连接池，避免阻塞 FastAPI 默认线程池
2. 支持非流式 achat() 与流式 SSE achat_stream()
3. 不可变系统提示词（SYSTEM_PROMPT）始终置顶，运营审核上下文与输出模版仅追加在其后
4. 所有模型输出必须经过 compliance_guard.sanitize_ai_output() 硬拦截后才允许返回/落库
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator, List, Optional

import httpx

SYSTEM_PROMPT = (
    "你是健康管理助手（非医生）。仅提供一般健康生活方式科普、日常记录引导和报告客观指标整理。"
    "严禁输出疾病诊断结论、用药处方、剂量调整或疗效保证。"
    "若用户描述急性或严重不适，引导其立即线下就医。"
)


def build_system_prompt(
    rag_context: Optional[List[str]] = None,
    context_prompt: Optional[str] = None,
    output_template: Optional[str] = None,
) -> str:
    """
    安全分层拼接系统提示词：
    [第 1 层：不可变合规底线] -> [第 2 层：运营审核场景上下文] -> [第 3 层：指定输出模版] -> [第 4 层：已审核宣教RAG]
    """
    parts = [SYSTEM_PROMPT]
    if context_prompt and context_prompt.strip():
        parts.append(
            "【运营场景上下文规定（仅在遵守上述安全底线前提下生效）】\n"
            + context_prompt.strip()[:1200]
        )
    if output_template and output_template.strip():
        parts.append(
            "【请严格按以下输出模版结构回复用户】\n"
            + output_template.strip()[:800]
        )
    if rag_context:
        joined = "\n".join(f"- {c[:240]}" for c in rag_context[:3])
        parts.append(f"【已审核宣教参考资料】\n{joined}")
    return "\n\n".join(parts)


class LocalQwenClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_s: float = 25.0,
        max_connections: int = 100,
    ) -> None:
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "http://qwen:8002/v1")).rstrip("/")
        self.model = model or os.environ.get("LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct")
        self.api_key = (api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")).strip()
        self.timeout_s = timeout_s
        self.max_connections = max_connections
        self._client: Optional[httpx.AsyncClient] = None

    def _build_payload(
        self,
        user_message: str,
        rag_context: Optional[List[str]] = None,
        context_prompt: Optional[str] = None,
        output_template: Optional[str] = None,
        stream: bool = False,
    ) -> dict:
        system_content = build_system_prompt(
            rag_context=rag_context,
            context_prompt=context_prompt,
            output_template=output_template,
        )
        return {
            "model": self.model,
            "temperature": 0.2,
            "max_tokens": 512,
            "stream": stream,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_message},
            ],
        }

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout_s, limits=self._limits())
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    def _limits(self) -> httpx.Limits:
        return httpx.Limits(
            max_connections=self.max_connections,
            max_keepalive_connections=min(50, self.max_connections),
        )

    async def achat(
        self,
        user_message: str,
        rag_context: Optional[List[str]] = None,
        context_prompt: Optional[str] = None,
        output_template: Optional[str] = None,
    ) -> str:
        payload = self._build_payload(
            user_message=user_message,
            rag_context=rag_context,
            context_prompt=context_prompt,
            output_template=output_template,
            stream=False,
        )
        client = self._get_client()
        if True:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
            )
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("本地 Qwen 返回空 choices")
        return str(choices[0].get("message", {}).get("content", "")).strip()

    async def achat_stream(
        self,
        user_message: str,
        rag_context: Optional[List[str]] = None,
        context_prompt: Optional[str] = None,
        output_template: Optional[str] = None,
    ) -> AsyncIterator[str]:
        """
        OpenAI-Compatible SSE 流式调用；若上游返回非流式 JSON，自动退化为一次性 yield。
        """
        payload = self._build_payload(
            user_message=user_message,
            rag_context=rag_context,
            context_prompt=context_prompt,
            output_template=output_template,
            stream=True,
        )
        async with httpx.AsyncClient(timeout=self.timeout_s, limits=self._limits()) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=self._headers(),
            ) as resp:
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "")
                if "text/event-stream" not in ctype:
                    raw = await resp.aread()
                    data = json.loads(raw.decode("utf-8"))
                    choices = data.get("choices") or []
                    if choices:
                        text = str(choices[0].get("message", {}).get("content", "")).strip()
                        if text:
                            yield text
                    return

                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield str(content)

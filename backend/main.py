"""
C端健康管理小程序：主业务后端 API 服务（FastAPI）
严格固化全部合规红线与硬约束，零假数据、PIA 单独同意 403 拦截、C1 两段流、C4 转人工 AI 硬禁言。
"""
from __future__ import annotations

import datetime as dt
import hmac
import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ai_service.compliance_guard import (
    detect_high_risk,
    sanitize_ai_output,
    validate_plan_draft,
    validate_prompt_template_content,
)
from ai_service.ingestion import StructIngestionService
from .database import DEFAULT_DB_PATH, get_conn, init_db
from .security import (
    InMemoryGuardStore,
    decrypt_werun_data,
    generate_token,
    hash_phone,
    hash_prompt_text,
    hash_token,
    mask_phone,
    sign_order_price,
)

app = FastAPI(title="VelaHealth Main Backend", version="1.0.0")
guard_store = InMemoryGuardStore()

# BACKEND_SECURITY_HARDENED
_MAX_BODY_BYTES = 10 * 1024 * 1024
_cors_origins = [o.strip() for o in os.environ.get("CORS_ALLOW_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip() and o.strip() != "*"]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > _MAX_BODY_BYTES:
        return JSONResponse(status_code=413, content={"detail": "请求体超过安全上限"})
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-XSS-Protection"] = "0"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.exception_handler(Exception)
async def _unhandled_exc(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": "内部服务异常，请稍后重试"})


def _ai_internal_headers() -> Dict[str, str]:
    key = os.environ.get("INTERNAL_AI_API_KEY", "").strip()
    return {"X-Internal-API-Key": key} if key else {}

ingestion_svc = StructIngestionService()

# 生产环境应通过独立容器 HTTP 调用 ai_service；此处保持无 DB 直写权的分层调用契约
init_db(DEFAULT_DB_PATH)

SLA_HOURS_BY_TEMPLATE = {
    "HTN_STD_V1": 72,
    "DM_STD_V1": 72,
    "LIPID_STD_V1": 120,
    "OBESITY_STD_V1": 120,
    "GENERAL_WELLNESS_V1": 120,
}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def get_current_user(authorization: Optional[str] = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少有效登录凭证")
    token = authorization.split(" ", 1)[1].strip()
    t_hash = hash_token(token)
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.user_id, s.expires_at, u.status
            FROM auth_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (t_hash,),
        ).fetchone()
    if not row or time.time() > row["expires_at"] or row["status"] != "ACTIVE":
        raise HTTPException(status_code=401, detail="登录状态已失效，请重新登录")
    return row["user_id"]


def has_active_consent(user_id: str, consent_type: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT action FROM user_consent_log
            WHERE user_id = ? AND consent_type = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (user_id, consent_type),
        ).fetchone()
    return bool(row and row["action"] == "GRANT")


def require_consent(user_id: str, consent_type: str) -> None:
    if not has_active_consent(user_id, consent_type):
        raise HTTPException(
            status_code=403,
            detail=f"未获得敏感信息单独授权: {consent_type}",
        )


def calc_abnormal_flag(value: float, ref_min: Optional[float], ref_max: Optional[float]) -> str:
    if ref_min is not None and value < ref_min:
        return "LOW"
    if ref_max is not None and value > ref_max:
        return "HIGH"
    return "NORMAL"


def grade_adherence(rate: float) -> str:
    if rate >= 0.8:
        return "良好"
    if rate >= 0.6:
        return "一般"
    return "差"


# ===================== 1. 认证与登录（无 empId / 无 web-view） =====================
class OtpSendReq(BaseModel):
    phone: str = Field(min_length=6, max_length=20)


class OtpVerifyReq(BaseModel):
    phone: str
    code: str


@app.post("/api/auth/otp/send")
def send_otp(req: OtpSendReq) -> Dict[str, Any]:
    p_hash = hash_phone(req.phone)
    locked, wait_s = guard_store.is_locked(p_hash)
    if locked:
        raise HTTPException(status_code=429, detail=f"账号已锁定，请在 {wait_s} 秒后重试")
    ok, cooldown = guard_store.can_send_otp(p_hash)
    if not ok:
        raise HTTPException(status_code=429, detail=f"验证码发送过于频繁，请 {cooldown} 秒后再试")
    import secrets as _secrets
    app_env = os.environ.get("APP_ENV", "dev").strip().lower()
    if app_env in ("prod", "production"):
        # 生产环境生成密码学随机验证码，交由短信网关下发，严禁在响应中回显
        code = f"{_secrets.randbelow(1000000):06d}"
        guard_store.set_otp(p_hash, code, ttl_seconds=300, cooldown_seconds=60)
        return {"sent": True, "cooldown_seconds": 60}
    code = "123456"
    guard_store.set_otp(p_hash, code, ttl_seconds=300, cooldown_seconds=60)
    return {"sent": True, "cooldown_seconds": 60, "dev_code": code}


@app.post("/api/auth/otp/verify")
def verify_otp(req: OtpVerifyReq) -> Dict[str, Any]:
    p_hash = hash_phone(req.phone)
    ok, reason = guard_store.verify_otp(p_hash, req.code)
    if not ok:
        if reason in ("LOCKED", "LOCKED_30M"):
            raise HTTPException(status_code=429, detail="连续验证失败 5 次，账号已锁定 30 分钟")
        raise HTTPException(status_code=400, detail=f"验证码错误 ({reason})")

    token = generate_token()
    t_hash = hash_token(token)
    expires_at = time.time() + 30 * 86400  # Token 30 天

    with get_conn() as conn:
        user = conn.execute("SELECT id, status FROM users WHERE phone_hash = ?", (p_hash,)).fetchone()
        if user:
            if user["status"] != "ACTIVE":
                raise HTTPException(status_code=403, detail="该账号已注销或被停用，无法重新登录")
            user_id = user["id"]
        else:
            user_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO users (id, phone_hash, phone_masked, status, created_at) VALUES (?, ?, ?, 'ACTIVE', ?)",
                (user_id, p_hash, mask_phone(req.phone), now_iso()),
            )
            conn.execute(
                "INSERT INTO user_profiles (id, user_id, display_name, relation_type, enrolled_type, created_at) VALUES (?, ?, '本人档案', 'SELF', 'FREE', ?)",
                (str(uuid.uuid4()), user_id, now_iso()),
            )
        conn.execute(
            "INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (t_hash, user_id, expires_at, now_iso()),
        )

    return {"token": token, "expires_in_days": 30, "user_id": user_id}


# ===================== 2. 单独同意与 PIA 留痕（覆盖率 100%） =====================
class ConsentReq(BaseModel):
    consent_type: str
    doc_version: str = "v1.2"
    prompt_text: str
    action: str = Field(pattern="^(GRANT|REVOKE)$")
    device_info: str = "miniapp"


@app.post("/api/consents")
def record_consent(
    req: ConsentReq,
    request: Request,
    user_id: str = Depends(get_current_user),
) -> Dict[str, Any]:
    allowed_types = {
        "HEALTH_PROFILE", "REPORT_UPLOAD", "WERUN",
        "MEDICATION_DATA", "AI_CHAT", "SUBSCRIBE_PUSH",
    }
    if req.consent_type not in allowed_types:
        raise HTTPException(status_code=400, detail="非法的授权类型")
    cid = str(uuid.uuid4())
    p_hash = hash_prompt_text(req.prompt_text)
    ip = request.client.host if request.client else "unknown"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO user_consent_log
            (id, user_id, consent_type, doc_version, prompt_hash, action, ip_addr, device_info, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cid, user_id, req.consent_type, req.doc_version, p_hash, req.action, ip, req.device_info, now_iso()),
        )
    return {"id": cid, "consent_type": req.consent_type, "action": req.action, "prompt_hash": p_hash}


# ===================== 3. C1 报告指标两段流 & C6c 空档案引导 =====================
class ReportIngestReq(BaseModel):
    object_key: str = Field(min_length=1, max_length=256)
    raw_ocr_text: str = Field(min_length=1, max_length=50000)


class ReportConfirmReq(BaseModel):
    draft_ids: List[str] = Field(min_length=1, max_length=100)


@app.post("/api/reports/ingest")
def ingest_report(req: ReportIngestReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    if ".." in req.object_key or req.object_key.startswith(("/", "\\")):
        raise HTTPException(status_code=400, detail="非法的对象存储路径 object_key")
    require_consent(user_id, "REPORT_UPLOAD")
    report_id = str(uuid.uuid4())
    extracted = ingestion_svc.extract_indicators(req.raw_ocr_text)
    drafts = []

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO report_files (id, user_id, object_key, ingest_status, created_at) VALUES (?, ?, ?, 'EXTRACTED', ?)",
            (report_id, user_id, req.object_key, now_iso()),
        )
        for item in extracted:
            did = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO extracted_draft
                (id, report_id, user_id, indicator_code, value, unit, evidence_bbox, source_type, confirm_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'AI', 'PENDING', ?)
                """,
                (
                    did, report_id, user_id, item["indicator_code"],
                    item["value"], item["unit"], json.dumps(item["evidence_bbox"], ensure_ascii=False), now_iso(),
                ),
            )
            drafts.append({
                "draft_id": did,
                "indicator_code": item["indicator_code"],
                "value": item["value"],
                "unit": item["unit"],
                "evidence_bbox": item["evidence_bbox"],
                "source_type": "AI",
                "confirm_status": "PENDING",
            })

    return {
        "report_id": report_id,
        "source_type": "AI",
        "drafts": drafts,
        "free_notice": "免费提取客观指标建档，不存诊断结论；请逐条确认后入库。",
    }


@app.post("/api/reports/confirm")
def confirm_report_drafts(req: ReportConfirmReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "HEALTH_PROFILE")
    confirmed_items = []
    with get_conn() as conn:
        for did in req.draft_ids:
            draft = conn.execute(
                "SELECT * FROM extracted_draft WHERE id = ? AND user_id = ? AND confirm_status = 'PENDING'",
                (did, user_id),
            ).fetchone()
            if not draft:
                continue
            d_row = conn.execute(
                "SELECT ref_min, ref_max FROM indicator_dict WHERE indicator_code = ?",
                (draft["indicator_code"],),
            ).fetchone()
            # 异常高低标记严格由服务端指标字典重算，禁止采信 LLM
            flag = calc_abnormal_flag(draft["value"], d_row["ref_min"], d_row["ref_max"]) if d_row else "NORMAL"
            rid = str(uuid.uuid4())
            conn.execute(
                "UPDATE extracted_draft SET confirm_status = 'CONFIRMED' WHERE id = ?", (did,)
            )
            conn.execute(
                """
                INSERT INTO health_indicator_record
                (id, user_id, source_draft_id, indicator_code, value, unit, abnormal_flag, source_channel, measured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'REPORT_CONFIRMED', ?)
                """,
                (rid, user_id, did, draft["indicator_code"], draft["value"], draft["unit"], flag, now_iso()),
            )
            confirmed_items.append({
                "record_id": rid,
                "indicator_code": draft["indicator_code"],
                "value": draft["value"],
                "unit": draft["unit"],
                "abnormal_flag": flag,
            })
    return {"confirmed_count": len(confirmed_items), "items": confirmed_items}


@app.get("/api/archive/indicators")
def list_indicators(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM health_indicator_record WHERE user_id = ? ORDER BY measured_at DESC",
            (user_id,),
        ).fetchall()
    # 无数据不渲染假数据：空档案直接返回空数组
    return {"items": [dict(r) for r in rows]}


@app.get("/api/archive/empty-guide")
def get_empty_archive_guide(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        dismissed = conn.execute(
            "SELECT 1 FROM empty_archive_dismissals WHERE user_id = ?", (user_id,)
        ).fetchone()
        cnt = conn.execute(
            "SELECT COUNT(1) AS c FROM health_indicator_record WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
    if dismissed or cnt > 0:
        return {"show": False}
    return {
        "show": True,
        "text": "上传你的检查报告，自动提取指标建立健康档案",
        "action_route": "/pages/report/index",
    }


@app.post("/api/archive/empty-guide/dismiss")
def dismiss_empty_archive_guide(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO empty_archive_dismissals (user_id, dismissed_at) VALUES (?, ?)",
            (user_id, now_iso()),
        )
    return {"dismissed": True}


# ===================== 4. 评估量表（非临床评分 & 2次/月上限） =====================
class AssessmentReq(BaseModel):
    scale_code: str
    answers: List[int]


@app.post("/api/assessments/submit")
def submit_assessment(req: AssessmentReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    if req.scale_code not in {"PHQ-9", "GAD-7", "ADL", "MMSE"}:
        raise HTTPException(status_code=400, detail="不支持的量表编码")
    if len(req.answers) == 0 or len(req.answers) > 30 or any(a < 0 or a > 5 for a in req.answers):
        raise HTTPException(status_code=400, detail="量表答案数量（1-30）或单项分值（0-5）超出合法范围")
    score = sum(req.answers)
    if score >= 15:
        level = "RED"
    elif score >= 10:
        level = "ORANGE"
    elif score >= 5:
        level = "YELLOW"
    else:
        level = "GREEN"
    aid = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO assessment_records (id, user_id, scale_code, total_score, non_clinical_level, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (aid, user_id, req.scale_code, score, level, now_iso()),
        )
    return {
        "id": aid,
        "scale_code": req.scale_code,
        "total_score": score,
        "non_clinical_level": level,
        "notice": "非临床风险参考评分，不构成医疗诊断。",
    }


# ===================== 5. 计划（确认生效）与 S8 健康旅程 =====================
class PlanDraftReq(BaseModel):
    template_code: str
    scale_codes: List[str] = ["PHQ-9"]


@app.post("/api/plans/draft")
def create_plan_draft(req: PlanDraftReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        validated = validate_plan_draft(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pid = str(uuid.uuid4())
    sla = SLA_HOURS_BY_TEMPLATE[validated["template_code"]]
    modules = {
        "1_goal": validated["template_code"],
        "2_monitoring": ["SBP", "DBP"],
        "3_medication": [],
        "4_diet": "LOW_SALT_BALANCED",
        "5_exercise": "AEROBIC_150MIN_WEEK",
        "6_scales": validated["scale_codes"],
        "7_education": ["edu_pub_video", "edu_pub_article"],
        "8_followup": {"sla_hours": sla, "missed_alert_threshold": 3},
    }
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO care_plan_instances
            (id, user_id, template_code, followup_sla_h, status, source_type, modules_json, created_at)
            VALUES (?, ?, ?, ?, 'DRAFT', 'AI', ?, ?)
            """,
            (pid, user_id, validated["template_code"], sla, json.dumps(modules, ensure_ascii=False), now_iso()),
        )
    return {"plan_id": pid, "status": "DRAFT", "source_type": "AI", "modules": modules}


@app.post("/api/plans/{plan_id}/confirm")
def confirm_plan(plan_id: str, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        plan = conn.execute(
            "SELECT * FROM care_plan_instances WHERE id = ? AND user_id = ?", (plan_id, user_id)
        ).fetchone()
        if not plan:
            raise HTTPException(status_code=404, detail="方案不存在")
        if plan["status"] != "DRAFT":
            return {"plan_id": plan_id, "status": plan["status"], "journey_nodes_created": 0, "idempotent": True}
        conn.execute(
            "UPDATE care_plan_instances SET status = 'ACTIVE', confirmed_at = ? WHERE id = ?",
            (now_iso(), plan_id),
        )
        # 生成 S8 旅程时间轴节点
        nodes = [
            ("FOLLOWUP", "首次健管随访", plan_id),
            ("ASSESSMENT", "完成健康评估量表", "PHQ-9"),
            ("EDUCATION", "观看控压科普视频", "edu_pub_video"),
            ("CHECKIN", "记录今日饮水与自测", "daily"),
            ("MEDICATION", "今日服药提醒打卡", "med_default"),
        ]
        for n_type, title, ref in nodes:
            conn.execute(
                """
                INSERT INTO care_plan_journey
                (id, plan_id, user_id, node_type, title, target_ref, scheduled_at, status, missed_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 0)
                """,
                (str(uuid.uuid4()), plan_id, user_id, n_type, title, ref, now_iso()),
            )
    return {"plan_id": plan_id, "status": "ACTIVE", "journey_nodes_created": 5}


@app.get("/api/journey")
def get_journey(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM care_plan_journey WHERE user_id = ? ORDER BY scheduled_at ASC", (user_id,)
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.post("/api/journey/{node_id}/miss")
def mark_journey_missed(node_id: str, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        node = conn.execute(
            "SELECT * FROM care_plan_journey WHERE id = ? AND user_id = ?", (node_id, user_id)
        ).fetchone()
        if not node:
            raise HTTPException(status_code=404, detail="旅程节点不存在")
        new_missed = node["missed_count"] + 1
        conn.execute(
            "UPDATE care_plan_journey SET status = 'MISSED', missed_count = ? WHERE id = ?",
            (new_missed, node_id),
        )
    return {
        "node_id": node_id,
        "missed_count": new_missed,
        "trigger_alert": new_missed >= 3,
    }


# ===================== 6. 服药打卡（幂等且不可撤销）与日常记录 =====================
class MedCheckinReq(BaseModel):
    med_id: str
    checkin_date: str  # YYYY-MM-DD
    time_slot: str     # MORNING / NOON / EVENING / BEDTIME


@app.post("/api/medications/checkin")
def medication_checkin(req: MedCheckinReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "MEDICATION_DATA")
    with get_conn() as conn:
        try:
            cid = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO medication_checkin (id, user_id, med_id, checkin_date, time_slot, checked_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, user_id, req.med_id, req.checkin_date, req.time_slot, now_iso()),
            )
            return {"idempotent_reused": False, "id": cid}
        except sqlite3.IntegrityError:
            existing = conn.execute(
                """
                SELECT id FROM medication_checkin
                WHERE user_id = ? AND med_id = ? AND checkin_date = ? AND time_slot = ?
                """,
                (user_id, req.med_id, req.checkin_date, req.time_slot),
            ).fetchone()
            return {"idempotent_reused": True, "id": existing["id"]}


@app.get("/api/medications/adherence")
def get_adherence(expected_7d: int = 7, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    since_date = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    with get_conn() as conn:
        done = conn.execute(
            "SELECT COUNT(1) AS c FROM medication_checkin WHERE user_id = ? AND checkin_date >= ?",
            (user_id, since_date),
        ).fetchone()["c"]
    rate = round(min(1.0, done / max(1, expected_7d)), 4)
    return {"done_7d": done, "expected_7d": expected_7d, "rate": rate, "grade": grade_adherence(rate)}


class DailyLogReq(BaseModel):
    log_type: str = Field(pattern="^(WATER|SLEEP|EXERCISE|SYMPTOM|DIET)$")
    value_num: Optional[float] = None
    unit: Optional[str] = None
    note: Optional[str] = None


@app.post("/api/logs")
def add_daily_log(req: DailyLogReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    lid = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO daily_logs (id, user_id, log_type, value_num, unit, note, source_channel, created_at) VALUES (?, ?, ?, ?, ?, ?, 'APP', ?)",
            (lid, user_id, req.log_type, req.value_num, req.unit, req.note, now_iso()),
        )
    return {"id": lid, "log_type": req.log_type}


# ===================== 7. C2 服务商城（价格服务端签名、免费入口常驻） =====================
class OrderReq(BaseModel):
    package_id: str
    client_price_cents: Optional[int] = None  # 故意接收以验证服务端完全忽略篡改值
    auto_renew: bool = False                  # 默认不勾选


ALLOWED_DEVICE_TYPES = {
    "BP_MONITOR", "GLUCOMETER", "BODY_SCALE", "ECG_PATCH", "SPO2_OXIMETER", "SMART_WATCH"
}


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return default


def _deserialize_package(row: Any) -> Dict[str, Any]:
    d = dict(row)
    d["items"] = _safe_json_loads(d.get("items_json"), [])
    d["device_types"] = _safe_json_loads(d.pop("device_types_json", "[]"), [])
    d["human_services"] = _safe_json_loads(d.pop("human_services_json", "[]"), [])
    d["ai_task_rules"] = _safe_json_loads(d.pop("ai_task_rules_json", "[]"), [])
    return d


def _validate_package_ai_rules(ai_task_rules: List[Dict[str, Any]]) -> None:
    for rule in ai_task_rules:
        instruction = str(rule.get("instruction", "")).strip()
        title = str(rule.get("title", "")).strip()
        if not rule.get("task_code") or not title or not instruction:
            raise ValueError("每条 AI 事务规则必须包含 task_code、title 和 instruction")
        validate_prompt_template_content(instruction, title)


def _evaluate_device_metrics(conn: sqlite3.Connection, metrics: Dict[str, float]) -> Tuple[str, Dict[str, str]]:
    overall = "NORMAL"
    flags: Dict[str, str] = {}
    for code, val in metrics.items():
        row = conn.execute(
            "SELECT ref_min, ref_max FROM indicator_dict WHERE indicator_code = ?",
            (code,),
        ).fetchone()
        if not row:
            continue
        rmin, rmax = row["ref_min"], row["ref_max"]
        if rmax is not None and val > rmax:
            flags[code] = "HIGH"
            overall = "HIGH"
        elif rmin is not None and val < rmin:
            flags[code] = "LOW"
            if overall == "NORMAL":
                overall = "LOW"
        else:
            flags[code] = "NORMAL"
    return overall, flags


@app.get("/api/mall/packages")
def list_packages() -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, title, category, description, price_cents, valid_days, items_json,
                   device_types_json, coach_team_id, human_services_json, ai_task_rules_json
            FROM service_packages
            WHERE review_status = 'PUBLISHED'
            ORDER BY updated_at DESC, id ASC
            """
        ).fetchall()
    return {
        "free_enrollment_always_visible": True,
        "free_enrollment_route": "/pages/journey/index",
        "packages": [_deserialize_package(r) for r in rows],
    }


@app.post("/api/mall/orders")
def create_order(req: OrderReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    created_tasks = 0
    with get_conn() as conn:
        pkg = conn.execute(
            "SELECT * FROM service_packages WHERE id = ? AND review_status = 'PUBLISHED'",
            (req.package_id,),
        ).fetchone()
        if not pkg:
            raise HTTPException(status_code=404, detail="商品不存在或未审核上架")
        # 严禁采信前端价格，强制服务端重算并 HMAC-SHA256 签名
        amount_cents = pkg["price_cents"]
        sig = sign_order_price(user_id, req.package_id, amount_cents)
        oid = str(uuid.uuid4())
        now = now_iso()
        conn.execute(
            """
            INSERT INTO service_orders
            (id, user_id, package_id, amount_cents, price_signature, auto_renew, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'CREATED', ?)
            """,
            (oid, user_id, req.package_id, amount_cents, sig, 1 if req.auto_renew else 0, now),
        )
        # 自动派发服务包关联的健管师人工服务工单
        pkg_info = _deserialize_package(pkg)
        team_id = pkg_info.get("coach_team_id") or "team_bp_01"
        for hs in pkg_info.get("human_services", []):
            hs_code = str(hs.get("code") or f"HS_{created_tasks + 1}")
            hs_title = str(hs.get("title") or "健管师人工服务")
            conn.execute(
                """
                INSERT INTO service_tasks
                (id, order_id, package_id, user_id, team_id, task_type, task_code, title,
                 trigger_source, status, input_payload_json, source_type, created_at)
                VALUES (?, ?, ?, ?, ?, 'HUMAN', ?, ?, 'ORDER_PAID', 'PENDING', ?, 'HUMAN', ?)
                """,
                (
                    str(uuid.uuid4()), oid, req.package_id, user_id, team_id, hs_code, hs_title,
                    json.dumps({"freq": hs.get("freq", ""), "package_title": pkg_info["title"]}, ensure_ascii=False),
                    now,
                ),
            )
            created_tasks += 1
    return {
        "order_id": oid,
        "amount_cents": amount_cents,
        "price_signature": sig,
        "auto_renew": bool(req.auto_renew),
        "coach_team_id": team_id,
        "created_human_tasks_count": created_tasks,
    }


@app.get("/api/mall/orders")
def list_my_orders(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        orders = conn.execute(
            """
            SELECT o.id AS order_id, o.package_id, o.amount_cents, o.auto_renew, o.status, o.created_at,
                   p.title, p.category, p.description, p.valid_days, p.items_json,
                   p.device_types_json, p.coach_team_id, p.human_services_json, p.ai_task_rules_json
            FROM service_orders o
            JOIN service_packages p ON p.id = o.package_id
            WHERE o.user_id = ?
            ORDER BY o.created_at DESC
            """,
            (user_id,),
        ).fetchall()
        items = []
        for o in orders:
            d = _deserialize_package(o)
            d["auto_renew"] = bool(d["auto_renew"])
            tasks = conn.execute(
                """
                SELECT id, task_type, task_code, title, trigger_source, status,
                       result_text, source_type, completed_at, created_at
                FROM service_tasks
                WHERE order_id = ? AND user_id = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (d["order_id"], user_id),
            ).fetchall()
            d["tasks"] = [dict(t) for t in tasks]
            items.append(d)
    return {"orders": items}


# ===================== 8. C3 宣教中心（视频先审后发 + 进度回写旅程） =====================
@app.get("/api/education")
def list_education() -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, media_type, category FROM education_contents WHERE review_status = 'PUBLISHED'"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/api/education/{content_id}/media-url")
def get_edu_media_url(content_id: str, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM education_contents WHERE id = ?", (content_id,)
        ).fetchone()
    if not row or row["review_status"] != "PUBLISHED":
        raise HTTPException(status_code=403, detail="内容尚未通过审核发布")
    return {
        "content_id": content_id,
        "signed_url": f"https://cdn.example.invalid/{row['media_key']}?exp={int(time.time()) + 300}",
    }


class EduProgressReq(BaseModel):
    progress_pct: int = Field(ge=0, le=100)


@app.post("/api/education/{content_id}/progress")
def update_edu_progress(content_id: str, req: EduProgressReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        edu = conn.execute(
            "SELECT review_status FROM education_contents WHERE id = ?", (content_id,)
        ).fetchone()
        if not edu or edu["review_status"] != "PUBLISHED":
            raise HTTPException(status_code=403, detail="内容尚未通过审核发布，无法记录进度")
        conn.execute(
            """
            INSERT INTO education_progress (user_id, content_id, progress_pct, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, content_id) DO UPDATE SET progress_pct = excluded.progress_pct, updated_at = excluded.updated_at
            """,
            (user_id, content_id, req.progress_pct, now_iso()),
        )
        if req.progress_pct >= 80:
            conn.execute(
                """
                UPDATE care_plan_journey SET status = 'DONE', completed_at = ?
                WHERE user_id = ? AND node_type = 'EDUCATION' AND target_ref = ?
                """,
                (now_iso(), user_id, content_id),
            )
    return {"content_id": content_id, "progress_pct": req.progress_pct}


# ===================== 9. C4 统一会话（转人工后 AI 硬禁言） =====================
def _match_published_prompt_template(user_message: str) -> Optional[Dict[str, Any]]:
    """
    仅从已审核发布的 ai_prompt_templates 中按关键词匹配最高优先级模版；
    未命中关键词时回落到 GENERAL_CHAT（若已发布）。
    """
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, template_code, title, scene_keywords_json, context_prompt, output_template, priority
            FROM ai_prompt_templates
            WHERE review_status = 'PUBLISHED'
            ORDER BY priority DESC, updated_at DESC
            """
        ).fetchall()
    general_fallback: Optional[Dict[str, Any]] = None
    for r in rows:
        d = dict(r)
        try:
            kws = json.loads(d.get("scene_keywords_json") or "[]")
        except Exception:
            kws = []
        if any(kw and str(kw) in user_message for kw in kws):
            return d
        if d["template_code"] == "GENERAL_CHAT" and general_fallback is None:
            general_fallback = d
    return general_fallback



class ChatMessageReq(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


@app.post("/api/chat/sessions")
def create_chat_session(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "AI_CHAT")
    sid = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO chat_sessions (id, user_id, state, updated_at) VALUES (?, ?, 'AI_ACTIVE', ?)",
            (sid, user_id, now_iso()),
        )
    return {"session_id": sid, "state": "AI_ACTIVE"}


@app.post("/api/chat/sessions/{session_id}/handoff")
def handoff_to_human(session_id: str, reason: str = "USER_REQUEST", user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    lock = guard_store.get_session_lock(session_id)
    with lock:
        with get_conn() as conn:
            sess = conn.execute(
                "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
            ).fetchone()
            if not sess:
                raise HTTPException(status_code=404, detail="会话不存在")
            conn.execute(
                "UPDATE chat_sessions SET state = 'QUEUING', handoff_reason = ?, updated_at = ? WHERE id = ?",
                (reason, now_iso(), session_id),
            )
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'SYSTEM', 'SYSTEM', '已为您转接人工健管师，排队中请稍候。', ?)",
                (str(uuid.uuid4()), session_id, now_iso()),
            )
    return {"session_id": session_id, "state": "QUEUING", "ai_muted": True}


@app.post("/api/chat/sessions/{session_id}/message")
async def send_chat_message(session_id: str, req: ChatMessageReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    import os
    import httpx

    lock = guard_store.get_session_lock(session_id)
    with lock:
        with get_conn() as conn:
            sess = conn.execute(
                "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
            ).fetchone()
            if not sess:
                raise HTTPException(status_code=404, detail="会话不存在")
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'USER', 'HUMAN', ?, ?)",
                (str(uuid.uuid4()), session_id, req.content, now_iso()),
            )
            if sess["state"] != "AI_ACTIVE":
                return {
                    "session_id": session_id,
                    "state": sess["state"],
                    "ai_replied": False,
                    "message": "当前由人工健管师接待或排队中，AI 已静默。",
                }
            hit_kw = detect_high_risk(req.content)
            if hit_kw:
                conn.execute(
                    "UPDATE chat_sessions SET state = 'QUEUING', handoff_reason = ?, updated_at = ? WHERE id = ?",
                    (f"HIGH_RISK:{hit_kw}", now_iso(), session_id),
                )
                sys_msg = "检测到潜在高风险描述，已强制为您转接人工健管师；如有紧急不适请及时线下就医。"
                conn.execute(
                    "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'SYSTEM', 'SYSTEM', ?, ?)",
                    (str(uuid.uuid4()), session_id, sys_msg, now_iso()),
                )
                return {
                    "session_id": session_id,
                    "state": "QUEUING",
                    "ai_replied": False,
                    "force_handoff": True,
                    "reply": sys_msg,
                    "source_type": "SYSTEM",
                }

    require_consent(user_id, "AI_CHAT")
    # 在锁外执行异步 HTTP 调用，避免网络 IO 阻塞事件循环或线程池
    matched_tpl = _match_published_prompt_template(req.content)
    ai_url = os.environ.get("AI_SERVICE_URL", "").strip().rstrip("/")
    rate_limited = False
    intercepted = False
    safe_reply = ""

    if ai_url:
        try:
            ai_payload = {
                "user_message": req.content,
                "rag_context": [],
                "template_code": matched_tpl["template_code"] if matched_tpl else None,
                "context_prompt": matched_tpl["context_prompt"] if matched_tpl else None,
                "output_template": matched_tpl["output_template"] if matched_tpl else None,
            }
            async with httpx.AsyncClient(timeout=30.0, limits=httpx.Limits(max_connections=100, max_keepalive_connections=50)) as client:
                resp = await client.post(f"{ai_url}/v1/chat/reply", json=ai_payload, headers=_ai_internal_headers())
                resp.raise_for_status()
                ai_res = resp.json()
            if ai_res.get("force_handoff"):
                with lock:
                    with get_conn() as conn:
                        conn.execute(
                            "UPDATE chat_sessions SET state = 'QUEUING', handoff_reason = ?, updated_at = ? WHERE id = ?",
                            (ai_res.get("handoff_reason", "AI_FORCE_HANDOFF"), now_iso(), session_id),
                        )
                return {
                    "session_id": session_id,
                    "state": "QUEUING",
                    "ai_replied": False,
                    "force_handoff": True,
                    "reply": ai_res["reply"],
                    "source_type": "SYSTEM",
                }
            rate_limited = bool(ai_res.get("rate_limited", False))
            safe_reply = ai_res["reply"]
            intercepted = bool(ai_res.get("intercepted", False))
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"本地 Qwen 网关不可用: {exc}") from exc
    else:
        if matched_tpl:
            raw_reply = (
                f"已按「{matched_tpl['title']}」为您整理回复参考：\n"
                f"{matched_tpl['output_template']}\n"
                f"针对您提到的「{req.content[:40]}」，建议结合日常记录持续观察；如需个性化沟通可点击「向健管师咨询」。"
            )
        else:
            raw_reply = f"关于您提到的「{req.content[:40]}」，建议结合日常记录持续观察；如需个性化沟通可点击「向健管师咨询」。"
        safe_reply, intercepted, _ = sanitize_ai_output(raw_reply)

    # 落库前二次检查会话状态，防止 AI 返回途中已被人工接管导致并发抢答
    with lock:
        with get_conn() as conn:
            cur_sess = conn.execute("SELECT state FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if not cur_sess or cur_sess["state"] != "AI_ACTIVE":
                return {
                    "session_id": session_id,
                    "state": cur_sess["state"] if cur_sess else "CLOSED",
                    "ai_replied": False,
                    "message": "回复期间会话已转人工，AI 回复已丢弃并静默。",
                }
            if rate_limited:
                conn.execute(
                    "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'SYSTEM', 'SYSTEM', ?, ?)",
                    (str(uuid.uuid4()), session_id, safe_reply, now_iso()),
                )
                return {
                    "session_id": session_id,
                    "state": "AI_ACTIVE",
                    "ai_replied": False,
                    "rate_limited": True,
                    "reply": safe_reply,
                    "source_type": "SYSTEM",
                }
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'AI', 'AI', ?, ?)",
                (str(uuid.uuid4()), session_id, safe_reply, now_iso()),
            )
    return {
        "session_id": session_id,
        "state": "AI_ACTIVE",
        "ai_replied": True,
        "rate_limited": False,
        "intercepted": intercepted,
        "matched_template_code": matched_tpl["template_code"] if matched_tpl else None,
        "matched_template_title": matched_tpl["title"] if matched_tpl else None,
        "reply": safe_reply,
        "source_type": "AI",
        "label": "AI生成",
    }


@app.post("/api/chat/sessions/{session_id}/message/stream")
async def send_chat_message_stream(session_id: str, req: ChatMessageReq, user_id: str = Depends(get_current_user)) -> StreamingResponse:
    """
    C4 流式 SSE 对话接口：
    - 保持转人工硬禁言与高风险关键词前置拦截
    - 代理 ai_service/v1/chat/reply/stream，降低首字等待延迟
    - 流结束后仅在 state == 'AI_ACTIVE' 时落库最终合规文本
    """
    import os
    import httpx

    def _fmt(event: str, data: Dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    lock = guard_store.get_session_lock(session_id)
    with lock:
        with get_conn() as conn:
            sess = conn.execute(
                "SELECT * FROM chat_sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
            ).fetchone()
            if not sess:
                raise HTTPException(status_code=404, detail="会话不存在")
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'USER', 'HUMAN', ?, ?)",
                (str(uuid.uuid4()), session_id, req.content, now_iso()),
            )
            if sess["state"] != "AI_ACTIVE":
                cur_state = sess["state"]
                async def _muted_gen():
                    yield _fmt("done", {
                        "session_id": session_id,
                        "state": cur_state,
                        "ai_replied": False,
                        "message": "当前由人工健管师接待或排队中，AI 已静默。",
                    })
                return StreamingResponse(_muted_gen(), media_type="text/event-stream")

            hit_kw = detect_high_risk(req.content)
            if hit_kw:
                conn.execute(
                    "UPDATE chat_sessions SET state = 'QUEUING', handoff_reason = ?, updated_at = ? WHERE id = ?",
                    (f"HIGH_RISK:{hit_kw}", now_iso(), session_id),
                )
                sys_msg = "检测到潜在高风险描述，已强制为您转接人工健管师；如有紧急不适请及时线下就医。"
                conn.execute(
                    "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'SYSTEM', 'SYSTEM', ?, ?)",
                    (str(uuid.uuid4()), session_id, sys_msg, now_iso()),
                )
                async def _hr_gen():
                    yield _fmt("handoff", {"force_handoff": True, "handoff_reason": f"HIGH_RISK:{hit_kw}"})
                    yield _fmt("done", {
                        "session_id": session_id,
                        "state": "QUEUING",
                        "ai_replied": False,
                        "force_handoff": True,
                        "reply": sys_msg,
                        "source_type": "SYSTEM",
                    })
                return StreamingResponse(_hr_gen(), media_type="text/event-stream")

    require_consent(user_id, "AI_CHAT")
    matched_tpl = _match_published_prompt_template(req.content)
    ai_url = os.environ.get("AI_SERVICE_URL", "").strip().rstrip("/")

    async def _proxy_stream():
        if not ai_url:
            if matched_tpl:
                raw = (
                    f"已按「{matched_tpl['title']}」为您整理回复参考：\n"
                    f"{matched_tpl['output_template']}\n"
                    f"针对您提到的「{req.content[:40]}」，建议结合日常记录持续观察。"
                )
            else:
                raw = f"关于您提到的「{req.content[:40]}」，建议结合日常记录持续观察。"
            safe_text, intercepted, _ = sanitize_ai_output(raw)
            yield _fmt("meta", {
                "source_type": "AI",
                "matched_template_code": matched_tpl["template_code"] if matched_tpl else None,
                "matched_template_title": matched_tpl["title"] if matched_tpl else None,
            })
            yield _fmt("delta", {"text": safe_text})
            with lock:
                with get_conn() as conn:
                    cs = conn.execute("SELECT state FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
                    if cs and cs["state"] == "AI_ACTIVE":
                        conn.execute(
                            "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'AI', 'AI', ?, ?)",
                            (str(uuid.uuid4()), session_id, safe_text, now_iso()),
                        )
            yield _fmt("done", {
                "session_id": session_id,
                "state": "AI_ACTIVE",
                "ai_replied": True,
                "intercepted": intercepted,
                "matched_template_code": matched_tpl["template_code"] if matched_tpl else None,
                "reply": safe_text,
                "source_type": "AI",
                "label": "AI生成",
            })
            return

        ai_payload = {
            "user_message": req.content,
            "rag_context": [],
            "template_code": matched_tpl["template_code"] if matched_tpl else None,
            "context_prompt": matched_tpl["context_prompt"] if matched_tpl else None,
            "output_template": matched_tpl["output_template"] if matched_tpl else None,
        }
        final_done = None
        cur_event = "message"
        try:
            async with httpx.AsyncClient(timeout=35.0, limits=httpx.Limits(max_connections=100, max_keepalive_connections=50)) as client:
                async with client.stream("POST", f"{ai_url}/v1/chat/reply/stream", json=ai_payload, headers=_ai_internal_headers()) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if line.startswith("event:"):
                            cur_event = line[6:].strip()
                        elif line.startswith("data:"):
                            data_str = line[5:].strip()
                            try:
                                parsed = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if cur_event == "done":
                                final_done = parsed
                                continue
                            yield _fmt(cur_event, parsed)
        except Exception as exc:
            err_msg = f"本地 Qwen 流式网关暂不可用（{exc}）"
            yield _fmt("replace", {"reply": err_msg})
            yield _fmt("done", {
                "session_id": session_id,
                "state": "AI_ACTIVE",
                "ai_replied": False,
                "source_type": "SYSTEM",
                "reply": err_msg,
            })
            return

        if final_done:
            with lock:
                with get_conn() as conn:
                    cs = conn.execute("SELECT state FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
                    if not cs or cs["state"] != "AI_ACTIVE":
                        yield _fmt("done", {
                            "session_id": session_id,
                            "state": cs["state"] if cs else "CLOSED",
                            "ai_replied": False,
                            "message": "流式输出期间会话已转人工，已丢弃并静默。",
                        })
                        return
                    role = "SYSTEM" if (final_done.get("rate_limited") or final_done.get("force_handoff")) else "AI"
                    src_type = "SYSTEM" if role == "SYSTEM" else "AI"
                    if final_done.get("force_handoff"):
                        conn.execute(
                            "UPDATE chat_sessions SET state = 'QUEUING', handoff_reason = ?, updated_at = ? WHERE id = ?",
                            ("AI_FORCE_HANDOFF", now_iso(), session_id),
                        )
                    conn.execute(
                        "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (str(uuid.uuid4()), session_id, role, src_type, final_done.get("reply", ""), now_iso()),
                    )
            final_done["session_id"] = session_id
            final_done["state"] = "QUEUING" if final_done.get("force_handoff") else "AI_ACTIVE"
            final_done["ai_replied"] = not bool(final_done.get("rate_limited") or final_done.get("force_handoff"))
            if src_type == "AI":
                final_done["label"] = "AI生成"
            yield _fmt("done", final_done)

    return StreamingResponse(_proxy_stream(), media_type="text/event-stream")


# ===================== 10. C5 单层分享归因（禁多级返利） =====================
class ShareAttrReq(BaseModel):
    referrer_id: str
    service_team_id: str
    content_ref: Optional[str] = None


@app.post("/api/share/attribute")
def attribute_share(req: ShareAttrReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    if req.referrer_id == user_id:
        raise HTTPException(status_code=400, detail="禁止自归因绑定")
    with get_conn() as conn:
        try:
            conn.execute(
                """
                INSERT INTO share_attributions (id, invitee_user_id, referrer_id, service_team_id, content_ref, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), user_id, req.referrer_id, req.service_team_id, req.content_ref, now_iso()),
            )
        except sqlite3.IntegrityError:
            pass
    return {"attributed": True, "single_layer_only": True, "rebate_enabled": False}


# ===================== 11. C6a 主动触达频控 & 快捷打卡 =====================
class PushCardReq(BaseModel):
    push_type: str = Field(pattern="^(WATER|BP|GLU)$")


@app.post("/api/push/send-checkin-card")
def send_checkin_card(req: PushCardReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "SUBSCRIBE_PUSH")
    today = dt.date.today().isoformat()
    with get_conn() as conn:
        try:
            conn.execute(
                "INSERT INTO push_quota_logs (id, user_id, push_type, push_date, sent_at) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), user_id, req.push_type, today, now_iso()),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=429, detail=f"今日 {req.push_type} 触达已达上限（1次/天）")
    return {
        "sent": True,
        "push_type": req.push_type,
        "quick_actions": [{"label": "已喝 200ml", "log_type": "WATER", "value_num": 200, "unit": "ml"}],
    }


# ===================== 12. C6b 微信运动步数（AES-128-CBC 解密） =====================
class WeRunSyncReq(BaseModel):
    session_key_b64: str
    encrypted_data_b64: str
    iv_b64: str


@app.post("/api/werun/sync")
def sync_werun(req: WeRunSyncReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    app_env = os.environ.get("APP_ENV", "dev").strip().lower()
    if app_env in ("prod", "production"):
        raise HTTPException(status_code=400, detail="生产环境禁止前端透传 session_key，请改用 js_code 服务端换取")
    require_consent(user_id, "WERUN")
    try:
        decrypted = decrypt_werun_data(req.session_key_b64, req.encrypted_data_b64, req.iv_b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="微信运动数据解密失败，请重新授权后重试") from exc

    step_list = decrypted.get("stepInfoList", [])[-31:]
    synced = 0
    with get_conn() as conn:
        for entry in step_list:
            ts = int(entry["timestamp"])
            step_date = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date().isoformat()
            steps = max(0, int(entry["step"]))
            conn.execute(
                """
                INSERT INTO werun_steps (user_id, step_date, step_count, synced_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, step_date) DO UPDATE SET step_count = excluded.step_count, synced_at = excluded.synced_at
                """,
                (user_id, step_date, steps, now_iso()),
            )
            synced += 1
    return {"synced_days": synced}


# ===================== 13. 5.2 隐私授权查询、导出注销、健康指数与步数查询 =====================
@app.get("/api/consents")
def list_consents(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT consent_type, action, doc_version, created_at
            FROM user_consent_log
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    latest: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        ctype = r["consent_type"]
        if ctype not in latest:
            latest[ctype] = dict(r)
    return {"items": list(latest.values())}


@app.post("/api/account/export")
def export_account_data(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        indicators = [
            dict(r) for r in conn.execute("SELECT * FROM health_indicator_record WHERE user_id = ?", (user_id,)).fetchall()
        ]
        consents = [
            dict(r) for r in conn.execute("SELECT * FROM user_consent_log WHERE user_id = ?", (user_id,)).fetchall()
        ]
        logs = [
            dict(r) for r in conn.execute("SELECT * FROM daily_logs WHERE user_id = ?", (user_id,)).fetchall()
        ]
        devices = [
            dict(r) for r in conn.execute("SELECT * FROM hardware_devices WHERE user_id = ?", (user_id,)).fetchall()
        ]
        readings = [
            dict(r) for r in conn.execute("SELECT * FROM device_readings WHERE user_id = ?", (user_id,)).fetchall()
        ]
        orders = [
            dict(r) for r in conn.execute("SELECT id, package_id, amount_cents, auto_renew, status, created_at FROM service_orders WHERE user_id = ?", (user_id,)).fetchall()
        ]
    return {
        "user_id": user_id,
        "indicator_count": len(indicators),
        "consent_count": len(consents),
        "log_count": len(logs),
        "device_count": len(devices),
        "reading_count": len(readings),
        "order_count": len(orders),
        "indicators": indicators,
        "consents": consents,
        "daily_logs": logs,
        "hardware_devices": devices,
        "device_readings": readings,
        "service_orders": orders,
    }


@app.post("/api/account/delete")
def delete_account(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        conn.execute("UPDATE users SET status = 'DELETED' WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM auth_sessions WHERE user_id = ?", (user_id,))
        conn.execute("UPDATE hardware_devices SET bind_status = 'UNBOUND' WHERE user_id = ?", (user_id,))
    return {"deleted": True}


@app.get("/api/health-index")
def get_health_index(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    0-100：优秀>=80 / 良好>=60 / 一般>=40 / 需改善<40。
    无数据绝不返回假分数。
    """
    with get_conn() as conn:
        ind_cnt = conn.execute("SELECT COUNT(1) AS c FROM health_indicator_record WHERE user_id = ?", (user_id,)).fetchone()["c"]
        log_cnt = conn.execute("SELECT COUNT(1) AS c FROM daily_logs WHERE user_id = ?", (user_id,)).fetchone()["c"]
        step_row = conn.execute("SELECT AVG(step_count) AS avg_s FROM werun_steps WHERE user_id = ?", (user_id,)).fetchone()
    if ind_cnt == 0 and log_cnt == 0 and (not step_row or step_row["avg_s"] is None):
        return {"has_data": False, "score": None, "grade": None}
    score = min(100, 50 + min(20, ind_cnt * 10) + min(15, log_cnt * 5) + (15 if (step_row and step_row["avg_s"] and step_row["avg_s"] >= 6000) else 0))
    if score >= 80:
        grade = "优秀"
    elif score >= 60:
        grade = "良好"
    elif score >= 40:
        grade = "一般"
    else:
        grade = "需改善"
    return {"has_data": True, "score": int(score), "grade": grade}


@app.get("/api/logs")
def list_daily_logs(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM daily_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT 50", (user_id,)
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/api/werun/steps")
def list_werun_steps(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT step_date, step_count FROM werun_steps WHERE user_id = ? ORDER BY step_date DESC LIMIT 31",
            (user_id,),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


# ===================== 14. 文档对齐补齐接口 =====================
@app.post("/api/assessments/push")
def push_assessment(max_per_month: int = 2, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    """5.1 评估推送上限默认 2 次/月（可配置）。"""
    month = dt.date.today().strftime("%Y-%m")
    with get_conn() as conn:
        cnt = conn.execute(
            "SELECT COUNT(1) AS c FROM assessment_push_logs WHERE user_id = ? AND push_month = ?",
            (user_id, month),
        ).fetchone()["c"]
        if cnt >= max_per_month:
            raise HTTPException(status_code=429, detail=f"本月评估推送已达上限（{max_per_month}次/月）")
        pid = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO assessment_push_logs (id, user_id, push_month, sent_at) VALUES (?, ?, ?, ?)",
            (pid, user_id, month, now_iso()),
        )
    return {"id": pid, "push_month": month, "sent_count_this_month": cnt + 1, "limit": max_per_month}


class FamilyBindReq(BaseModel):
    delegate_user_id: str
    scope_profile: bool = False
    scope_indicator: bool = False
    scope_journey: bool = False


@app.post("/api/family/bind")
def bind_family(req: FamilyBindReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    """5.2 亲情账户：档案/指标/计划随访可单独勾选授权（禁自绑、校验受托方存在）。"""
    if req.delegate_user_id == user_id:
        raise HTTPException(status_code=400, detail="不能将亲情授权绑定给自己")
    with get_conn() as conn:
        target = conn.execute(
            "SELECT id, status FROM users WHERE id = ?", (req.delegate_user_id,)
        ).fetchone()
        if not target or target["status"] != "ACTIVE":
            raise HTTPException(status_code=404, detail="目标亲情账户不存在或已注销")
        conn.execute(
            """
            INSERT INTO family_authorizations
            (id, owner_user_id, delegate_user_id, scope_profile, scope_indicator, scope_journey, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_user_id, delegate_user_id) DO UPDATE SET
                scope_profile = excluded.scope_profile,
                scope_indicator = excluded.scope_indicator,
                scope_journey = excluded.scope_journey
            """,
            (
                str(uuid.uuid4()), user_id, req.delegate_user_id,
                1 if req.scope_profile else 0,
                1 if req.scope_indicator else 0,
                1 if req.scope_journey else 0,
                now_iso(),
            ),
        )
    return {"bound": True, "delegate_user_id": req.delegate_user_id}


@app.get("/api/family/list")
def list_family(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT delegate_user_id, scope_profile, scope_indicator, scope_journey
            FROM family_authorizations WHERE owner_user_id = ?
            """,
            (user_id,),
        ).fetchall()
    return {
        "items": [
            {
                "delegate_user_id": r["delegate_user_id"],
                "scope_profile": bool(r["scope_profile"]),
                "scope_indicator": bool(r["scope_indicator"]),
                "scope_journey": bool(r["scope_journey"]),
            }
            for r in rows
        ]
    }


class AgentReplyReq(BaseModel):
    agent_id: Optional[str] = None
    content: str = Field(min_length=1, max_length=2000)


@app.post("/api/chat/sessions/{session_id}/agent-reply")
def agent_reply(
    session_id: str,
    req: AgentReplyReq,
    request: Request,
    admin: Dict[str, Any] = Depends(lambda x_admin_auth=Header(default=None, alias="Authorization"): _verify_admin_token(x_admin_auth, {"HEALTH_COACH"})),
) -> Dict[str, Any]:
    """C4 人工健管师接入：切换 QUEUING -> HUMAN_ACTIVE 并发送 source_type=HUMAN 消息。"""
    lock = guard_store.get_session_lock(session_id)
    with lock:
        with get_conn() as conn:
            sess = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if not sess:
                raise HTTPException(status_code=404, detail="会话不存在")
            conn.execute(
                "UPDATE chat_sessions SET state = 'HUMAN_ACTIVE', agent_id = ?, updated_at = ? WHERE id = ?",
                (admin["admin_id"], now_iso(), session_id),
            )
            mid = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO chat_messages (id, session_id, sender_role, source_type, content, created_at) VALUES (?, ?, 'HUMAN', 'HUMAN', ?, ?)",
                (mid, session_id, req.content, now_iso()),
            )
    _write_audit(admin, "CHAT_AGENT_REPLY", "CHAT_SESSION", session_id, {"state": sess["state"]}, {"state": "HUMAN_ACTIVE", "message_id": mid}, request)
    return {"message_id": mid, "state": "HUMAN_ACTIVE", "source_type": "HUMAN", "label": "健管师"}


class QuickCheckinReq(BaseModel):
    log_type: str = Field(pattern="^(WATER|SLEEP|EXERCISE|SYMPTOM|DIET)$")
    value_num: Optional[float] = None
    unit: Optional[str] = None


@app.post("/api/push/quick-checkin")
def push_quick_checkin(req: QuickCheckinReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    """C6a 主动触达卡片按钮直写打卡服务，免填表。"""
    lid = str(uuid.uuid4())
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO daily_logs (id, user_id, log_type, value_num, unit, note, source_channel, created_at) VALUES (?, ?, ?, ?, ?, '快捷卡片打卡', 'PUSH_CARD', ?)",
            (lid, user_id, req.log_type, req.value_num, req.unit, now_iso()),
        )
    return {"id": lid, "source_channel": "PUSH_CARD", "log_type": req.log_type}


# ===================== 15. C1 图片直传 → 本地 PaddleOCR 网关 =====================
class ReportImageIngestReq(BaseModel):
    object_key: str
    image_base64: str


@app.post("/api/reports/ingest-image")
async def ingest_report_image(req: ReportImageIngestReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    """
    真实链路：主业务后端校验 REPORT_UPLOAD 单独同意后，通过内网 HTTP 调用独立 ai_service
    （本地 PaddleOCR -> StructIngestionService），结果仅写入 extracted_draft 待逐条确认。
    """
    import os
    import httpx

    require_consent(user_id, "REPORT_UPLOAD")
    ai_url = os.environ.get("AI_SERVICE_URL", "").strip().rstrip("/")
    if not ai_url:
        raise HTTPException(status_code=503, detail="未配置 AI_SERVICE_URL，无法调用本地 PaddleOCR 网关")

    try:
        async with httpx.AsyncClient(timeout=30.0, limits=httpx.Limits(max_connections=50, max_keepalive_connections=25)) as client:
            resp = await client.post(f"{ai_url}/v1/ingest/report-image", json={"image_base64": req.image_base64}, headers=_ai_internal_headers())
            resp.raise_for_status()
            ai_data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"调用本地 OCR 网关失败: {exc}") from exc

    report_id = str(uuid.uuid4())
    drafts = []
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO report_files (id, user_id, object_key, ingest_status, created_at) VALUES (?, ?, ?, 'EXTRACTED', ?)",
            (report_id, user_id, req.object_key, now_iso()),
        )
        for item in ai_data.get("items", []):
            did = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO extracted_draft
                (id, report_id, user_id, indicator_code, value, unit, evidence_bbox, source_type, confirm_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'AI', 'PENDING', ?)
                """,
                (
                    did, report_id, user_id, item["indicator_code"],
                    item["value"], item["unit"], json.dumps(item.get("evidence_bbox", {}), ensure_ascii=False), now_iso(),
                ),
            )
            drafts.append({
                "draft_id": did,
                "indicator_code": item["indicator_code"],
                "value": item["value"],
                "unit": item["unit"],
                "evidence_bbox": item.get("evidence_bbox", {}),
                "source_type": "AI",
                "confirm_status": "PENDING",
            })

    return {
        "report_id": report_id,
        "ocr_engine": ai_data.get("ocr_engine", "local_paddleocr"),
        "source_type": "AI",
        "drafts": drafts,
        "free_notice": "免费提取客观指标建档，不存诊断结论；请逐条确认后入库。",
    }


# ===================== 16. 后台 4 角色 RBAC + 不可篡改审计日志 =====================
import hashlib


def _hash_admin_pw(pw: str) -> str:
    import secrets as _secrets
    salt = _secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 100000).hex()
    return f"pbkdf2_sha256${salt.hex()}${digest}"


def _verify_admin_pw(pw: str, stored_hash: str) -> bool:
    if stored_hash.startswith("pbkdf2_sha256$"):
        parts = stored_hash.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt_hex, expected_hex = parts
        try:
            salt = bytes.fromhex(salt_hex)
        except ValueError:
            return False
        computed = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 100000).hex()
        return hmac.compare_digest(expected_hex, computed)
    # 兼容迁移前旧库固定盐格式
    legacy = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), b"health-c-admin-salt-v1", 100000).hex()
    return hmac.compare_digest(stored_hash, legacy)


def _verify_admin_token(authorization: Optional[str], allowed_roles: set[str]) -> Dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少后台管理员登录凭证")
    token = authorization.split(" ", 1)[1].strip()
    t_hash = hash_token(token)
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.admin_id, s.role, s.expires_at, u.team_id
            FROM admin_sessions s
            LEFT JOIN admin_users u ON u.id = s.admin_id
            WHERE s.token_hash = ?
            """,
            (t_hash,),
        ).fetchone()
    if not row or time.time() > row["expires_at"]:
        raise HTTPException(status_code=401, detail="后台登录态已过期，请重新登录")
    if row["role"] not in allowed_roles:
        raise HTTPException(status_code=403, detail=f"当前角色 {row['role']} 无权执行该操作")
    return {"admin_id": row["admin_id"], "role": row["role"], "team_id": row["team_id"]}


def _write_audit(
    admin: Dict[str, Any],
    action: str,
    target_type: str,
    target_id: str,
    before_obj: Any,
    after_obj: Any,
    request: Request,
) -> None:
    ip = request.client.host if request.client else "unknown"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO admin_audit_log
            (id, admin_id, role, action, target_type, target_id, before_json, after_json, ip_addr, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()), admin["admin_id"], admin["role"], action, target_type, target_id,
                json.dumps(before_obj, ensure_ascii=False) if before_obj is not None else None,
                json.dumps(after_obj, ensure_ascii=False) if after_obj is not None else None,
                ip, now_iso(),
            ),
        )


def require_roles(*roles: str):
    allowed = set(roles)
    def _dep(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
        return _verify_admin_token(authorization, allowed)
    return _dep


_admin_fail_lock = threading.Lock()
_admin_fails: Dict[str, int] = {}
_admin_locked_until: Dict[str, float] = {}


class AdminLoginReq(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@app.post("/api/admin/auth/login")
def admin_login(req: AdminLoginReq, request: Request) -> Dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    fail_key = f"{req.username}:{client_ip}"
    now_ts = time.time()
    with _admin_fail_lock:
        until = _admin_locked_until.get(fail_key, 0.0)
        if now_ts < until:
            raise HTTPException(status_code=429, detail="后台登录失败次数过多，请 15 分钟后再试")
        if until and now_ts >= until:
            _admin_locked_until.pop(fail_key, None)
            _admin_fails.pop(fail_key, None)

    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, password_hash, role, team_id, status FROM admin_users WHERE username = ?",
            (req.username,),
        ).fetchone()
        pw_ok = bool(user and user["status"] == "ACTIVE" and _verify_admin_pw(req.password, user["password_hash"]))
        if not pw_ok:
            with _admin_fail_lock:
                cnt = _admin_fails.get(fail_key, 0) + 1
                _admin_fails[fail_key] = cnt
                if cnt >= 5:
                    _admin_locked_until[fail_key] = now_ts + 900
                    raise HTTPException(status_code=429, detail="后台登录失败已达 5 次，账号已锁定 15 分钟")
            raise HTTPException(status_code=401, detail="后台账号或密码错误")
        with _admin_fail_lock:
            _admin_fails.pop(fail_key, None)
            _admin_locked_until.pop(fail_key, None)
        token = generate_token()
        expires_at = time.time() + 4 * 3600  # 后台短有效期 4 小时
        conn.execute(
            "INSERT INTO admin_sessions (token_hash, admin_id, role, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
            (hash_token(token), user["id"], user["role"], expires_at, now_iso()),
        )
    _write_audit(
        {"admin_id": user["id"], "role": user["role"]},
        "ADMIN_LOGIN_SUCCESS",
        "ADMIN_USER",
        user["id"],
        None,
        {"username": user["username"]},
        request,
    )
    return {
        "token": token,
        "admin_id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "team_id": user["team_id"],
        "expires_in_hours": 4,
    }


ALL_ADMIN_ROLES = ("SUPER_ADMIN", "OPS_EDITOR", "COMPLIANCE_REVIEWER", "HEALTH_COACH")


@app.get("/api/admin/overview")
def admin_overview(admin: Dict[str, Any] = Depends(require_roles(*ALL_ADMIN_ROLES))) -> Dict[str, Any]:
    with get_conn() as conn:
        users = conn.execute("SELECT COUNT(1) AS c FROM users").fetchone()["c"]
        draft_pkg = conn.execute("SELECT COUNT(1) AS c FROM service_packages WHERE review_status != 'PUBLISHED'").fetchone()["c"]
        pending_edu = conn.execute("SELECT COUNT(1) AS c FROM education_contents WHERE review_status != 'PUBLISHED'").fetchone()["c"]
        queuing = conn.execute("SELECT COUNT(1) AS c FROM chat_sessions WHERE state = 'QUEUING'").fetchone()["c"]
        alerts = conn.execute("SELECT COUNT(1) AS c FROM care_plan_journey WHERE missed_count >= 3").fetchone()["c"]
        pending_prompts = conn.execute("SELECT COUNT(1) AS c FROM ai_prompt_templates WHERE review_status != 'PUBLISHED'").fetchone()["c"]
        pending_tasks = conn.execute("SELECT COUNT(1) AS c FROM service_tasks WHERE status = 'PENDING'").fetchone()["c"]
        bound_devices = conn.execute("SELECT COUNT(1) AS c FROM hardware_devices WHERE bind_status = 'BOUND'").fetchone()["c"]
    return {
        "users": users,
        "draft_packages": draft_pkg,
        "pending_education": pending_edu,
        "queuing_sessions": queuing,
        "missed_alerts": alerts,
        "pending_prompt_templates": pending_prompts,
        "pending_service_tasks": pending_tasks,
        "bound_devices": bound_devices,
    }


class HumanServiceRule(BaseModel):
    code: str = Field(min_length=2, max_length=48)
    title: str = Field(min_length=2, max_length=128)
    freq: str = Field(default="按需", max_length=64)


class AiTaskRule(BaseModel):
    task_code: str = Field(min_length=2, max_length=48)
    title: str = Field(min_length=2, max_length=128)
    trigger: str = Field(default="MANUAL", pattern="^(ON_DEVICE_SYNC|MANUAL|SCHEDULED)$")
    template_code: str = Field(default="GENERAL_CHAT", max_length=48)
    instruction: str = Field(min_length=4, max_length=1000)


class ServicePackageConfigReq(BaseModel):
    title: str = Field(min_length=2, max_length=128)
    category: str = Field(default="慢病管理", max_length=32)
    description: str = Field(default="", max_length=500)
    price_cents: int = Field(ge=0, le=10000000)
    valid_days: int = Field(ge=1, le=3650)
    items: List[str] = Field(default_factory=list)
    device_types: List[str] = Field(default_factory=list)
    coach_team_id: str = Field(default="team_bp_01", min_length=2, max_length=64)
    human_services: List[HumanServiceRule] = Field(default_factory=list)
    ai_task_rules: List[AiTaskRule] = Field(default_factory=list)
    submit_for_review: bool = False


@app.get("/api/admin/packages")
def admin_list_packages(admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR", "COMPLIANCE_REVIEWER", "SUPER_ADMIN"))) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, title, category, description, price_cents, valid_days, items_json,
                   device_types_json, coach_team_id, human_services_json, ai_task_rules_json,
                   review_status, created_by, reviewed_by, updated_at
            FROM service_packages
            ORDER BY updated_at DESC, id ASC
            """
        ).fetchall()
    return {"items": [_deserialize_package(r) for r in rows]}


@app.post("/api/admin/packages")
def admin_create_package(
    req: ServicePackageConfigReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR")),
) -> Dict[str, Any]:
    invalid_devices = [d for d in req.device_types if d not in ALLOWED_DEVICE_TYPES]
    if invalid_devices:
        raise HTTPException(status_code=400, detail=f"不支持的硬件设备类型: {', '.join(invalid_devices)}")
    ai_rules = [r.model_dump() for r in req.ai_task_rules]
    try:
        _validate_package_ai_rules(ai_rules)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pkg_id = f"pkg_{uuid.uuid4().hex[:12]}"
    status = "PENDING_REVIEW" if req.submit_for_review else "DRAFT"
    human_svcs = [h.model_dump() for h in req.human_services]
    items = req.items or [h["title"] for h in human_svcs] + [a["title"] for a in ai_rules]
    now = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO service_packages
            (id, title, category, description, price_cents, valid_days, items_json,
             device_types_json, coach_team_id, human_services_json, ai_task_rules_json,
             review_status, created_by, reviewed_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                pkg_id, req.title, req.category, req.description, req.price_cents, req.valid_days,
                json.dumps(items, ensure_ascii=False),
                json.dumps(list(dict.fromkeys(req.device_types)), ensure_ascii=False),
                req.coach_team_id,
                json.dumps(human_svcs, ensure_ascii=False),
                json.dumps(ai_rules, ensure_ascii=False),
                status, admin["admin_id"], now,
            ),
        )
    _write_audit(
        admin, "CREATE_PACKAGE", "SERVICE_PACKAGE", pkg_id, None,
        {"title": req.title, "review_status": status, "device_types": req.device_types, "coach_team_id": req.coach_team_id},
        request,
    )
    return {"id": pkg_id, "review_status": status}


@app.put("/api/admin/packages/{pkg_id}")
def admin_update_package(
    pkg_id: str,
    req: ServicePackageConfigReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR")),
) -> Dict[str, Any]:
    invalid_devices = [d for d in req.device_types if d not in ALLOWED_DEVICE_TYPES]
    if invalid_devices:
        raise HTTPException(status_code=400, detail=f"不支持的硬件设备类型: {', '.join(invalid_devices)}")
    ai_rules = [r.model_dump() for r in req.ai_task_rules]
    try:
        _validate_package_ai_rules(ai_rules)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    status = "PENDING_REVIEW" if req.submit_for_review else "DRAFT"
    human_svcs = [h.model_dump() for h in req.human_services]
    items = req.items or [h["title"] for h in human_svcs] + [a["title"] for a in ai_rules]
    with get_conn() as conn:
        before = conn.execute("SELECT title, review_status FROM service_packages WHERE id = ?", (pkg_id,)).fetchone()
        if not before:
            raise HTTPException(status_code=404, detail="服务包不存在")
        conn.execute(
            """
            UPDATE service_packages
            SET title = ?, category = ?, description = ?, price_cents = ?, valid_days = ?,
                items_json = ?, device_types_json = ?, coach_team_id = ?,
                human_services_json = ?, ai_task_rules_json = ?,
                review_status = ?, reviewed_by = NULL, updated_at = ?
            WHERE id = ?
            """,
            (
                req.title, req.category, req.description, req.price_cents, req.valid_days,
                json.dumps(items, ensure_ascii=False),
                json.dumps(list(dict.fromkeys(req.device_types)), ensure_ascii=False),
                req.coach_team_id,
                json.dumps(human_svcs, ensure_ascii=False),
                json.dumps(ai_rules, ensure_ascii=False),
                status, now_iso(), pkg_id,
            ),
        )
    _write_audit(
        admin, "UPDATE_PACKAGE", "SERVICE_PACKAGE", pkg_id, dict(before),
        {"title": req.title, "review_status": status, "device_types": req.device_types, "coach_team_id": req.coach_team_id},
        request,
    )
    return {"id": pkg_id, "review_status": status}


class ReviewStatusReq(BaseModel):
    review_status: str = Field(pattern="^(DRAFT|PENDING_REVIEW|PUBLISHED|OFFLINE)$")


@app.post("/api/admin/packages/{pkg_id}/review")
def admin_review_package(
    pkg_id: str,
    req: ReviewStatusReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("COMPLIANCE_REVIEWER")),  # 权限分离：运营不可自审自发
) -> Dict[str, Any]:
    with get_conn() as conn:
        before = conn.execute(
            "SELECT review_status, ai_task_rules_json FROM service_packages WHERE id = ?",
            (pkg_id,),
        ).fetchone()
        if not before:
            raise HTTPException(status_code=404, detail="服务包不存在")
        if req.review_status == "PUBLISHED":
            try:
                _validate_package_ai_rules(_safe_json_loads(before["ai_task_rules_json"], []))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        conn.execute(
            "UPDATE service_packages SET review_status = ?, reviewed_by = ?, updated_at = ? WHERE id = ?",
            (req.review_status, admin["admin_id"], now_iso(), pkg_id),
        )
    _write_audit(
        admin, "REVIEW_PACKAGE", "SERVICE_PACKAGE", pkg_id,
        {"review_status": before["review_status"]},
        {"review_status": req.review_status},
        request,
    )
    return {"id": pkg_id, "review_status": req.review_status}


@app.get("/api/admin/education")
def admin_list_education(admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR", "COMPLIANCE_REVIEWER", "SUPER_ADMIN"))) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id, title, media_type, category, review_status FROM education_contents").fetchall()
    return {"items": [dict(r) for r in rows]}


@app.post("/api/admin/education/{content_id}/review")
def admin_review_education(
    content_id: str,
    req: ReviewStatusReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("COMPLIANCE_REVIEWER")),  # 权限分离：仅合规审核员可发布
) -> Dict[str, Any]:
    with get_conn() as conn:
        before = conn.execute("SELECT review_status FROM education_contents WHERE id = ?", (content_id,)).fetchone()
        if not before:
            raise HTTPException(status_code=404, detail="宣教内容不存在")
        conn.execute("UPDATE education_contents SET review_status = ? WHERE id = ?", (req.review_status, content_id))
    _write_audit(admin, "REVIEW_EDUCATION", "EDUCATION_CONTENT", content_id, dict(before), {"review_status": req.review_status}, request)
    return {"id": content_id, "review_status": req.review_status}


@app.get("/api/admin/chat/sessions")
def admin_list_chat_sessions(admin: Dict[str, Any] = Depends(require_roles("HEALTH_COACH"))) -> Dict[str, Any]:
    """仅健管师角色可访问会话内容；超管/运营均无权窥探用户健康咨询。"""
    with get_conn() as conn:
        sess_rows = conn.execute(
            "SELECT id, user_id, state, handoff_reason, agent_id, updated_at FROM chat_sessions ORDER BY updated_at DESC LIMIT 50"
        ).fetchall()
        items = []
        for s in sess_rows:
            msgs = conn.execute(
                "SELECT id, sender_role, source_type, content, created_at FROM chat_messages WHERE session_id = ? ORDER BY created_at ASC",
                (s["id"],),
            ).fetchall()
            d = dict(s)
            d["messages"] = [dict(m) for m in msgs]
            items.append(d)
    return {"items": items}


@app.get("/api/admin/alerts")
def admin_list_alerts(admin: Dict[str, Any] = Depends(require_roles("HEALTH_COACH", "SUPER_ADMIN"))) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, user_id, title, node_type, missed_count FROM care_plan_journey WHERE missed_count >= 3 ORDER BY missed_count DESC"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/api/admin/audit-logs")
def admin_list_audit_logs(admin: Dict[str, Any] = Depends(require_roles("SUPER_ADMIN", "COMPLIANCE_REVIEWER"))) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, admin_id, role, action, target_type, target_id, before_json, after_json, ip_addr, created_at FROM admin_audit_log ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}

# ===================== 17. 运营 AI 对话上下文与模版管理（双人复核，先审后发） =====================
class PromptTemplateReq(BaseModel):
    template_code: str = Field(min_length=2, max_length=48, pattern="^[A-Z0-9_]+$")
    title: str = Field(min_length=2, max_length=128)
    scene_keywords: List[str] = []
    context_prompt: str = Field(min_length=4, max_length=1200)
    output_template: str = Field(min_length=4, max_length=800)
    priority: int = Field(default=10, ge=0, le=999)
    submit_for_review: bool = True


class PromptTemplateUpdateReq(BaseModel):
    title: str = Field(min_length=2, max_length=128)
    scene_keywords: List[str] = []
    context_prompt: str = Field(min_length=4, max_length=1200)
    output_template: str = Field(min_length=4, max_length=800)
    priority: int = Field(default=10, ge=0, le=999)
    submit_for_review: bool = True


@app.get("/api/admin/prompt-templates")
def admin_list_prompt_templates(
    admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR", "COMPLIANCE_REVIEWER", "SUPER_ADMIN"))
) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, template_code, title, scene_keywords_json, context_prompt,
                   output_template, priority, review_status, created_by, reviewed_by, updated_at
            FROM ai_prompt_templates
            ORDER BY priority DESC, updated_at DESC
            """
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        try:
            d["scene_keywords"] = json.loads(d.pop("scene_keywords_json") or "[]")
        except Exception:
            d["scene_keywords"] = []
        items.append(d)
    return {"items": items}


@app.post("/api/admin/prompt-templates")
def admin_create_prompt_template(
    req: PromptTemplateReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR")),
) -> Dict[str, Any]:
    try:
        validate_prompt_template_content(req.context_prompt, req.output_template)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    tid = str(uuid.uuid4())
    status = "PENDING_REVIEW" if req.submit_for_review else "DRAFT"
    kws = [k.strip() for k in req.scene_keywords if k.strip()]
    now = now_iso()
    with get_conn() as conn:
        try:
            conn.execute(
                """
                INSERT INTO ai_prompt_templates
                (id, template_code, title, scene_keywords_json, context_prompt, output_template,
                 priority, review_status, created_by, reviewed_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    tid, req.template_code, req.title, json.dumps(kws, ensure_ascii=False),
                    req.context_prompt, req.output_template, req.priority, status,
                    admin["admin_id"], now, now,
                ),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail=f"模版编码 {req.template_code} 已存在")
    _write_audit(
        admin, "CREATE_PROMPT_TEMPLATE", "AI_PROMPT_TEMPLATE", tid, None,
        {"template_code": req.template_code, "review_status": status, "priority": req.priority}, request,
    )
    return {"id": tid, "template_code": req.template_code, "review_status": status}


@app.put("/api/admin/prompt-templates/{template_id}")
def admin_update_prompt_template(
    template_id: str,
    req: PromptTemplateUpdateReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("OPS_EDITOR")),
) -> Dict[str, Any]:
    try:
        validate_prompt_template_content(req.context_prompt, req.output_template)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    status = "PENDING_REVIEW" if req.submit_for_review else "DRAFT"
    kws = [k.strip() for k in req.scene_keywords if k.strip()]
    with get_conn() as conn:
        before = conn.execute(
            "SELECT title, review_status, priority FROM ai_prompt_templates WHERE id = ?",
            (template_id,),
        ).fetchone()
        if not before:
            raise HTTPException(status_code=404, detail="AI 对话模版不存在")
        conn.execute(
            """
            UPDATE ai_prompt_templates
            SET title = ?, scene_keywords_json = ?, context_prompt = ?, output_template = ?,
                priority = ?, review_status = ?, reviewed_by = NULL, updated_at = ?
            WHERE id = ?
            """,
            (
                req.title, json.dumps(kws, ensure_ascii=False), req.context_prompt,
                req.output_template, req.priority, status, now_iso(), template_id,
            ),
        )
    _write_audit(
        admin, "UPDATE_PROMPT_TEMPLATE", "AI_PROMPT_TEMPLATE", template_id,
        dict(before), {"title": req.title, "review_status": status, "priority": req.priority}, request,
    )
    return {"id": template_id, "review_status": status}


@app.post("/api/admin/prompt-templates/{template_id}/review")
def admin_review_prompt_template(
    template_id: str,
    req: ReviewStatusReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("COMPLIANCE_REVIEWER")),  # 权限分离：运营不可自审自发
) -> Dict[str, Any]:
    with get_conn() as conn:
        before = conn.execute(
            "SELECT template_code, context_prompt, output_template, review_status FROM ai_prompt_templates WHERE id = ?",
            (template_id,),
        ).fetchone()
        if not before:
            raise HTTPException(status_code=404, detail="AI 对话模版不存在")
        if req.review_status == "PUBLISHED":
            try:
                validate_prompt_template_content(before["context_prompt"], before["output_template"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        conn.execute(
            "UPDATE ai_prompt_templates SET review_status = ?, reviewed_by = ?, updated_at = ? WHERE id = ?",
            (req.review_status, admin["admin_id"], now_iso(), template_id),
        )
    _write_audit(
        admin, "REVIEW_PROMPT_TEMPLATE", "AI_PROMPT_TEMPLATE", template_id,
        {"review_status": before["review_status"]},
        {"review_status": req.review_status, "template_code": before["template_code"]},
        request,
    )
    return {"id": template_id, "review_status": req.review_status}


# ===================== 15. 可编排服务包：外部硬件设备、健管师工单与 AI 事务调用 =====================
class DeviceBindReq(BaseModel):
    device_type: str = Field(pattern="^(BP_MONITOR|GLUCOMETER|BODY_SCALE|ECG_PATCH|SPO2_OXIMETER|SMART_WATCH)$")
    vendor_code: str = Field(default="GENERIC_BLE", min_length=2, max_length=32)
    device_sn: str = Field(min_length=3, max_length=64)
    device_name: str = Field(min_length=2, max_length=128)


class DeviceSyncReq(BaseModel):
    device_id: str
    metrics: Dict[str, float]
    measured_at: Optional[str] = None


class CompleteServiceTaskReq(BaseModel):
    result_text: str = Field(min_length=2, max_length=2000)


@app.post("/api/devices/bind")
def bind_hardware_device(req: DeviceBindReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "HEALTH_PROFILE")
    now = now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM hardware_devices WHERE user_id = ? AND device_sn = ?",
            (user_id, req.device_sn),
        ).fetchone()
        if existing:
            did = existing["id"]
            conn.execute(
                """
                UPDATE hardware_devices
                SET device_type = ?, vendor_code = ?, device_name = ?, bind_status = 'BOUND'
                WHERE id = ?
                """,
                (req.device_type, req.vendor_code, req.device_name, did),
            )
        else:
            did = f"dev_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO hardware_devices
                (id, user_id, device_type, vendor_code, device_sn, device_name, bind_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'BOUND', ?)
                """,
                (did, user_id, req.device_type, req.vendor_code, req.device_sn, req.device_name, now),
            )
    return {"device_id": did, "device_type": req.device_type, "bind_status": "BOUND"}


@app.get("/api/devices")
def list_hardware_devices(user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, device_type, vendor_code, device_sn, device_name, bind_status, last_sync_at, created_at
            FROM hardware_devices
            WHERE user_id = ? AND bind_status = 'BOUND'
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return {"devices": [dict(r) for r in rows]}


_DEVICE_METRIC_BOUNDS: Dict[str, Tuple[float, float]] = {
    "SBP": (30.0, 300.0),
    "DBP": (20.0, 200.0),
    "HR": (20.0, 250.0),
    "FPG": (0.5, 45.0),
    "SPO2": (50.0, 100.0),
    "BMI": (8.0, 80.0),
    "WEIGHT": (2.0, 350.0),
}
_device_sync_lock = threading.Lock()
_device_sync_history: Dict[str, List[float]] = {}


@app.post("/api/devices/sync")
def sync_hardware_device_reading(req: DeviceSyncReq, user_id: str = Depends(get_current_user)) -> Dict[str, Any]:
    require_consent(user_id, "HEALTH_PROFILE")
    if not req.metrics:
        raise HTTPException(status_code=400, detail="设备读数 metrics 不能为空")
    if len(req.metrics) > 20:
        raise HTTPException(status_code=400, detail="单次设备读数指标数量超过上限（最多 20 项）")
    for k, v in req.metrics.items():
        if k in _DEVICE_METRIC_BOUNDS:
            lo, hi = _DEVICE_METRIC_BOUNDS[k]
            if v < lo or v > hi:
                raise HTTPException(status_code=400, detail=f"指标 {k} 数值 {v} 超出合理生理范围 [{lo}, {hi}]")
    now_ts = time.time()
    rl_key = f"{user_id}:{req.device_id}"
    with _device_sync_lock:
        recent = [t for t in _device_sync_history.get(rl_key, []) if now_ts - t < 60.0]
        if len(recent) >= 6:
            raise HTTPException(status_code=429, detail="设备数据同步过于频繁，请 1 分钟后再试")
        recent.append(now_ts)
        _device_sync_history[rl_key] = recent
    now = now_iso()
    measured_at = req.measured_at or now
    escalation_tasks: List[Dict[str, Any]] = []
    triggered_ai_tasks: List[Dict[str, Any]] = []

    with get_conn() as conn:
        dev = conn.execute(
            "SELECT * FROM hardware_devices WHERE id = ? AND user_id = ? AND bind_status = 'BOUND'",
            (req.device_id, user_id),
        ).fetchone()
        if not dev:
            raise HTTPException(status_code=404, detail="未找到已绑定的硬件设备")

        overall_flag, metric_flags = _evaluate_device_metrics(conn, req.metrics)
        rid = f"dr_{uuid.uuid4().hex[:12]}"

        # 查找用户已购买且关联了此设备类型的服务包
        active_orders = conn.execute(
            """
            SELECT o.id AS order_id, p.id AS package_id, p.title, p.device_types_json,
                   p.coach_team_id, p.ai_task_rules_json
            FROM service_orders o
            JOIN service_packages p ON p.id = o.package_id
            WHERE o.user_id = ?
            ORDER BY o.created_at DESC
            """,
            (user_id,),
        ).fetchall()

        matched_pkg_id = None
        for ord_row in active_orders:
            dtypes = _safe_json_loads(ord_row["device_types_json"], [])
            if dev["device_type"] not in dtypes:
                continue
            if matched_pkg_id is None:
                matched_pkg_id = ord_row["package_id"]
            team_id = ord_row["coach_team_id"] or "team_bp_01"

            # 1) 指标超出参考区间时，自动派发健管师人工复核升级工单
            if overall_flag != "NORMAL":
                tid = str(uuid.uuid4())
                title = f"硬件异常读数复核（{dev['device_name']}）"
                conn.execute(
                    """
                    INSERT INTO service_tasks
                    (id, order_id, package_id, user_id, team_id, task_type, task_code, title,
                     trigger_source, status, input_payload_json, source_type, created_at)
                    VALUES (?, ?, ?, ?, ?, 'HUMAN', 'ABNORMAL_DEVICE_REVIEW', ?, 'ON_ABNORMAL_METRIC', 'PENDING', ?, 'HUMAN', ?)
                    """,
                    (
                        tid, ord_row["order_id"], ord_row["package_id"], user_id, team_id, title,
                        json.dumps({"metrics": req.metrics, "flags": metric_flags, "device_type": dev["device_type"]}, ensure_ascii=False),
                        now,
                    ),
                )
                escalation_tasks.append({"task_id": tid, "team_id": team_id, "title": title})

            # 2) 为配置了 ON_DEVICE_SYNC 的 AI 事务规则登记待执行任务
            ai_rules = _safe_json_loads(ord_row["ai_task_rules_json"], [])
            for rule in ai_rules:
                if rule.get("trigger") == "ON_DEVICE_SYNC":
                    aid = str(uuid.uuid4())
                    conn.execute(
                        """
                        INSERT INTO service_tasks
                        (id, order_id, package_id, user_id, team_id, task_type, task_code, title,
                         trigger_source, status, input_payload_json, source_type, created_at)
                        VALUES (?, ?, ?, ?, ?, 'AI', ?, ?, 'ON_DEVICE_SYNC', 'PENDING', ?, 'AI', ?)
                        """,
                        (
                            aid, ord_row["order_id"], ord_row["package_id"], user_id, team_id,
                            rule["task_code"], rule["title"],
                            json.dumps({"metrics": req.metrics, "flags": metric_flags, "reading_id": rid}, ensure_ascii=False),
                            now,
                        ),
                    )
                    triggered_ai_tasks.append({
                        "task_id": aid,
                        "order_id": ord_row["order_id"],
                        "task_code": rule["task_code"],
                        "title": rule["title"],
                    })

        conn.execute(
            """
            INSERT INTO device_readings
            (id, user_id, device_id, device_type, package_id, metrics_json, source_type, abnormal_flag, measured_at, synced_at)
            VALUES (?, ?, ?, ?, ?, ?, 'HARDWARE_DEVICE', ?, ?, ?)
            """,
            (rid, user_id, req.device_id, dev["device_type"], matched_pkg_id,
             json.dumps(req.metrics, ensure_ascii=False), overall_flag, measured_at, now),
        )
        conn.execute("UPDATE hardware_devices SET last_sync_at = ? WHERE id = ?", (now, req.device_id))

    return {
        "reading_id": rid,
        "abnormal_flag": overall_flag,
        "metric_flags": metric_flags,
        "escalation_human_tasks": escalation_tasks,
        "triggered_ai_tasks": triggered_ai_tasks,
    }


@app.get("/api/devices/readings")
def list_device_readings(user_id: str = Depends(get_current_user), limit: int = 20) -> Dict[str, Any]:
    safe_limit = max(1, min(limit, 100))
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT r.id, r.device_id, d.device_name, r.device_type, r.package_id,
                   r.metrics_json, r.abnormal_flag, r.measured_at, r.synced_at
            FROM device_readings r
            LEFT JOIN hardware_devices d ON d.id = r.device_id
            WHERE r.user_id = ?
            ORDER BY r.synced_at DESC
            LIMIT ?
            """,
            (user_id, safe_limit),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["metrics"] = _safe_json_loads(item.pop("metrics_json", "{}"), {})
        out.append(item)
    return {"readings": out}


@app.post("/api/packages/{order_id}/ai-tasks/{task_code}/run")
async def run_package_ai_task(
    order_id: str,
    task_code: str,
    user_id: str = Depends(get_current_user),
) -> Dict[str, Any]:
    import httpx

    require_consent(user_id, "AI_CHAT")
    with get_conn() as conn:
        ord_row = conn.execute(
            """
            SELECT o.id AS order_id, o.package_id, p.title, p.device_types_json,
                   p.coach_team_id, p.ai_task_rules_json
            FROM service_orders o
            JOIN service_packages p ON p.id = o.package_id
            WHERE o.id = ? AND o.user_id = ?
            """,
            (order_id, user_id),
        ).fetchone()
        if not ord_row:
            raise HTTPException(status_code=404, detail="未找到对应的服务包订单")

        ai_rules = _safe_json_loads(ord_row["ai_task_rules_json"], [])
        rule = next((r for r in ai_rules if r.get("task_code") == task_code), None)
        if not rule:
            raise HTTPException(status_code=404, detail=f"服务包未配置 AI 事务: {task_code}")

        dtypes = _safe_json_loads(ord_row["device_types_json"], [])
        readings_rows = []
        if dtypes:
            ph = ",".join("?" for _ in dtypes)
            readings_rows = conn.execute(
                f"""
                SELECT device_type, metrics_json, abnormal_flag, measured_at
                FROM device_readings
                WHERE user_id = ? AND device_type IN ({ph})
                ORDER BY synced_at DESC
                LIMIT 5
                """,
                (user_id, *dtypes),
            ).fetchall()

        tpl_code = rule.get("template_code") or "GENERAL_CHAT"
        tpl = conn.execute(
            """
            SELECT template_code, context_prompt, output_template
            FROM ai_prompt_templates
            WHERE template_code = ? AND review_status = 'PUBLISHED'
            """,
            (tpl_code,),
        ).fetchone()

    readings_summary = [
        {
            "device_type": r["device_type"],
            "metrics": _safe_json_loads(r["metrics_json"], {}),
            "abnormal_flag": r["abnormal_flag"],
            "measured_at": r["measured_at"],
        }
        for r in readings_rows
    ]
    user_prompt = (
        f"请执行服务包事务「{rule['title']}」。\n"
        f"运营规则指令：{rule['instruction']}\n"
        f"最近硬件设备读数：{json.dumps(readings_summary, ensure_ascii=False)}"
    )

    ai_url = os.environ.get("AI_SERVICE_URL", "").strip().rstrip("/")
    result_text = ""
    used_mode = "offline_fallback"
    if ai_url:
        try:
            headers = {}
            internal_key = os.environ.get("INTERNAL_AI_API_KEY", "").strip()
            if internal_key:
                headers["X-Internal-Api-Key"] = internal_key
            payload = {
                "user_message": user_prompt,
                "rag_context": [json.dumps(r, ensure_ascii=False) for r in readings_summary],
                "template_code": tpl["template_code"] if tpl else None,
                "context_prompt": tpl["context_prompt"] if tpl else None,
                "output_template": tpl["output_template"] if tpl else None,
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{ai_url}/v1/chat/reply", json=payload, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                result_text = str(data.get("reply") or "").strip()
                used_mode = "ai_service"
        except Exception:
            used_mode = "offline_fallback"

    if not result_text:
        if readings_summary:
            latest = readings_summary[0]
            metrics_desc = "、".join(f"{k}={v}" for k, v in latest["metrics"].items())
            flag_note = "存在超出参考区间的数值，已同步提醒关联健管师复核。" if latest["abnormal_flag"] != "NORMAL" else "当前各项数值在常规参考范围内。"
            result_text = (
                f"【AI生成 · {rule['title']}】\n"
                f"最新采集（{latest['device_type']}）：{metrics_desc}。{flag_note}\n"
                f"生活方式提醒：保持规律作息、清淡饮食并按计划继续自测记录；本提示仅供参考，不构成疾病诊断或处方建议。"
            )
        else:
            result_text = (
                f"【AI生成 · {rule['title']}】\n"
                f"暂未读取到关联硬件设备的同步数据。请先绑定设备并完成一次同步，系统将自动结合最新读数生成解读；本提示不构成疾病诊断或处方建议。"
            )

    tid = str(uuid.uuid4())
    now = now_iso()
    with get_conn() as conn:
        # 如有同事务待执行记录则更新为 DONE，否则新增
        pending = conn.execute(
            """
            SELECT id FROM service_tasks
            WHERE order_id = ? AND task_code = ? AND task_type = 'AI' AND status = 'PENDING'
            ORDER BY created_at DESC LIMIT 1
            """,
            (order_id, task_code),
        ).fetchone()
        if pending:
            tid = pending["id"]
            conn.execute(
                """
                UPDATE service_tasks
                SET status = 'DONE', result_text = ?, completed_at = ?, input_payload_json = ?
                WHERE id = ?
                """,
                (result_text, now, json.dumps({"readings": readings_summary, "mode": used_mode}, ensure_ascii=False), tid),
            )
        else:
            conn.execute(
                """
                INSERT INTO service_tasks
                (id, order_id, package_id, user_id, team_id, task_type, task_code, title,
                 trigger_source, status, input_payload_json, result_text, source_type, completed_at, created_at)
                VALUES (?, ?, ?, ?, ?, 'AI', ?, ?, 'MANUAL', 'DONE', ?, ?, 'AI', ?, ?)
                """,
                (
                    tid, order_id, ord_row["package_id"], user_id, ord_row["coach_team_id"] or "team_bp_01",
                    task_code, rule["title"],
                    json.dumps({"readings": readings_summary, "mode": used_mode}, ensure_ascii=False),
                    result_text, now, now,
                ),
            )

    return {
        "task_id": tid,
        "task_code": task_code,
        "source_type": "AI",
        "template_code": tpl["template_code"] if tpl else None,
        "mode": used_mode,
        "result_text": result_text,
        "readings_used": len(readings_summary),
    }


@app.get("/api/admin/service-tasks")
def admin_list_service_tasks(
    admin: Dict[str, Any] = Depends(require_roles("HEALTH_COACH", "OPS_EDITOR", "COMPLIANCE_REVIEWER", "SUPER_ADMIN")),
) -> Dict[str, Any]:
    with get_conn() as conn:
        if admin["role"] == "HEALTH_COACH":
            rows = conn.execute(
                """
                SELECT id, order_id, package_id, user_id, team_id, assigned_coach_id,
                       task_type, task_code, title, trigger_source, status,
                       input_payload_json, result_text, source_type, completed_at, created_at
                FROM service_tasks
                WHERE team_id = ?
                ORDER BY CASE WHEN status = 'PENDING' THEN 0 ELSE 1 END, created_at DESC
                LIMIT 100
                """,
                (admin.get("team_id") or "",),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, order_id, package_id, user_id, team_id, assigned_coach_id,
                       task_type, task_code, title, trigger_source, status,
                       input_payload_json, result_text, source_type, completed_at, created_at
                FROM service_tasks
                ORDER BY CASE WHEN status = 'PENDING' THEN 0 ELSE 1 END, created_at DESC
                LIMIT 100
                """
            ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["input_payload"] = _safe_json_loads(d.pop("input_payload_json", "{}"), {})
        items.append(d)
    return {"items": items}


@app.post("/api/admin/service-tasks/{task_id}/complete")
def admin_complete_service_task(
    task_id: str,
    req: CompleteServiceTaskReq,
    request: Request,
    admin: Dict[str, Any] = Depends(require_roles("HEALTH_COACH")),
) -> Dict[str, Any]:
    now = now_iso()
    with get_conn() as conn:
        task = conn.execute("SELECT * FROM service_tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="服务工单不存在")
        if task["team_id"] != admin.get("team_id"):
            raise HTTPException(status_code=403, detail="越权拦截：仅可处理所属健管师团队的工单")
        if task["task_type"] != "HUMAN":
            raise HTTPException(status_code=400, detail="AI 自动事务工单无需健管师人工结单")
        conn.execute(
            """
            UPDATE service_tasks
            SET status = 'DONE', assigned_coach_id = ?, result_text = ?,
                source_type = 'HUMAN', completed_at = ?
            WHERE id = ?
            """,
            (admin["admin_id"], req.result_text, now, task_id),
        )
    _write_audit(
        admin, "COMPLETE_SERVICE_TASK", "SERVICE_TASK", task_id,
        {"status": task["status"]},
        {"status": "DONE", "team_id": task["team_id"], "task_code": task["task_code"]},
        request,
    )
    return {"id": task_id, "status": "DONE", "source_type": "HUMAN", "completed_at": now}

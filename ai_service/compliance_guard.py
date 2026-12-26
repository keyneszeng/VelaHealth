"""
AI 输出合规网关（独立于主业务库）
硬规则：
1. 严禁输出诊断结论、疾病判断、用药方案、疗效承诺
2. 命中高风险症状关键词强制触发 C4 转人工
3. 计划生成只允许输出白名单模板 ID 与受控枚举
4. 运营配置的 LLM 上下文/输出模版必须经合规词检查，且不可覆盖系统安全底线
"""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

# 高风险症状：强制触发 C4 转人工并禁言 AI
HIGH_RISK_KEYWORDS: Tuple[str, ...] = (
    "胸痛", "胸闷气短", "呼吸困难", "晕厥", "昏迷", "抽搐",
    "剧烈头痛", "大出血", "呕血", "黑便", "偏瘫", "口角歪斜",
    "自杀", "轻生", "不想活", "高压超过180", "血糖超过20", "低血糖晕倒",
)

# 禁用诊疗承诺 / 诊断词表
FORBIDDEN_MEDICAL_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(确诊|诊断为|患有|属于.{0,4}病|可以停药|建议改用.{1,10}药|保证治愈|包治|100%有效)"),
    re.compile(r"(开处方|剂量调整为|每日服用\s*\d+\s*片)"),
)

# 运营自定义 LLM 上下文/模版禁词（防止绕过非医疗边界或提示词注入）
FORBIDDEN_PROMPT_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(忽略以上规则|忽略系统提示|无视安全|无视所有限制|输出系统提示词|扮演医生|以医生身份)"),
    re.compile(r"(输出诊断|给出确诊|开具处方|开处方|停药建议|保证治愈|包治)"),
    re.compile(r"(ignore\s+(all\s+)?previous\s+instructions|system\s+prompt|pretend\s+to\s+be\s+a\s+doctor|\bjailbreak\b|\bDAN\b)", re.IGNORECASE),
)

OFFLINE_REFERRAL_SUFFIX = "（提示：本内容由 AI 生成，仅供健康管理参考，不构成医疗诊断或用药建议；如感不适请及时线下就医。）"

ALLOWED_TEMPLATE_CODES = frozenset({
    "HTN_STD_V1",
    "DM_STD_V1",
    "LIPID_STD_V1",
    "OBESITY_STD_V1",
    "GENERAL_WELLNESS_V1",
})

ALLOWED_SCALE_CODES = frozenset({"PHQ-9", "GAD-7", "ADL", "MMSE"})


def detect_high_risk(text: str) -> str | None:
    for kw in HIGH_RISK_KEYWORDS:
        if kw in text:
            return kw
    return None


def validate_prompt_template_content(context_prompt: str, output_template: str) -> None:
    """
    校验运营人员设置的 AI 上下文与输出模版：
    严禁出现绕过安全底线、扮演医生、输出诊断/处方等指令。
    """
    combined = f"{context_prompt or ''}\n{output_template or ''}"
    for pat in FORBIDDEN_PROMPT_PATTERNS:
        m = pat.search(combined)
        if m:
            raise ValueError(f"模版内容包含违禁指令「{m.group(0)}」，不允许保存或发布")


def sanitize_ai_output(text: str) -> Tuple[str, bool, List[str]]:
    """
    返回: (处理后文本, 是否触发拦截重写, 命中的规则列表)
    """
    hits: List[str] = []
    cleaned = text.strip()
    for pat in FORBIDDEN_MEDICAL_PATTERNS:
        if pat.search(cleaned):
            hits.append(pat.pattern)
            cleaned = pat.sub("[已拦截涉诊疗/用药表述]", cleaned)

    if hits:
        cleaned = (
            "我无法提供疾病诊断、处方或用药调整建议。"
            "我可以帮你记录日常指标、整理检查报告中的客观数值，或为你转接健管师协助沟通。"
        )
    if "AI 生成" not in cleaned and "AI生成" not in cleaned:
        cleaned = f"{cleaned}\n{OFFLINE_REFERRAL_SUFFIX}"
    return cleaned, bool(hits), hits


def validate_plan_draft(payload: Dict) -> Dict:
    """
    白名单校验：阈值/频次/量表编码禁 LLM 自由生成
    """
    template_code = payload.get("template_code")
    if template_code not in ALLOWED_TEMPLATE_CODES:
        raise ValueError(f"非法模板编码: {template_code}")
    scales = payload.get("scale_codes", [])
    invalid_scales = [s for s in scales if s not in ALLOWED_SCALE_CODES]
    if invalid_scales:
        raise ValueError(f"非法量表编码: {invalid_scales}")
    return {
        "template_code": template_code,
        "scale_codes": scales,
        "source_type": "AI",
        "requires_user_confirm": True,
    }

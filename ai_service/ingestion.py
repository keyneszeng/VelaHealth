"""
C1 StructIngestionService（独立 AI/OCR 引擎，无直写业务库权限）
仅提取客观指标 (indicator_code / value / unit / evidence_bbox)，严格剥离诊断结论字段。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

# 受控指标词表正则（示例覆盖常用体检/慢病客观指标）
INDICATOR_PATTERNS = [
    ("SBP", re.compile(r"(?:收缩压|高压|SBP)\s*[:：]?\s*(\d{2,3}(?:\.\d+)?)\s*(mmHg)?", re.I), "mmHg"),
    ("DBP", re.compile(r"(?:舒张压|低压|DBP)\s*[:：]?\s*(\d{2,3}(?:\.\d+)?)\s*(mmHg)?", re.I), "mmHg"),
    ("FPG", re.compile(r"(?:空腹血糖|FPG|GLU)\s*[:：]?\s*(\d{1,2}(?:\.\d+)?)\s*(mmol/L)?", re.I), "mmol/L"),
    ("HBA1C", re.compile(r"(?:糖化血红蛋白|HbA1c)\s*[:：]?\s*(\d{1,2}(?:\.\d+)?)\s*(%)?", re.I), "%"),
    ("LDL_C", re.compile(r"(?:低密度脂蛋白|LDL-?C)\s*[:：]?\s*(\d{1,2}(?:\.\d+)?)\s*(mmol/L)?", re.I), "mmol/L"),
    ("TC", re.compile(r"(?:总胆固醇|TC)\s*[:：]?\s*(\d{1,2}(?:\.\d+)?)\s*(mmol/L)?", re.I), "mmol/L"),
    ("BMI", re.compile(r"(?:体重指数|BMI)\s*[:：]?\s*(\d{2}(?:\.\d+)?)", re.I), "kg/m2"),
]


class StructIngestionService:
    """只提取客观数值指标与证据位置，不产出任何诊断或疾病判断字段。"""

    def extract_indicators(self, raw_ocr_text: str) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen_codes = set()

        for line_idx, line in enumerate(raw_ocr_text[:50000].splitlines()):
            line = line.strip()
            if not line:
                continue
            for code, pattern, default_unit in INDICATOR_PATTERNS:
                if code in seen_codes:
                    continue
                match = pattern.search(line)
                if match:
                    val = float(match.group(1))
                    unit = default_unit
                    results.append({
                        "indicator_code": code,
                        "value": val,
                        "unit": unit,
                        "evidence_bbox": {
                            "line": line_idx + 1,
                            "span": [match.start(), match.end()],
                            "snippet": line[:80],
                        },
                        "source_type": "AI",
                    })
                    seen_codes.add(code)
        return results

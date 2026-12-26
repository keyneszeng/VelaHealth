"""
本地 OCR 适配器（默认 RapidOCR + ONNX Runtime CPU，隐私不出域，GPU 显存全留给本地 Qwen）
支持双模式切换：
  - OCR_MODE=local_rapidocr  （默认）：内嵌 rapidocr + onnxruntime，无需独立 OCR 容器
  - OCR_MODE=local_paddleocr （可选）：调用独立 PaddleOCR HTTP 服务

包含化验单多列行聚合 helper（group_lines_by_row）：
  按文本框中心 Y 坐标聚合成同行，再按 X 坐标从左到右拼接，改善多列指标错行问题。
"""
from __future__ import annotations

import base64
import os
from typing import Any, Dict, List, Optional

import httpx



MAX_IMAGE_BYTES = 6 * 1024 * 1024  # 6 MB 上限，防 decompression bomb / OOM


def _validate_image_bytes(img_bytes: bytes) -> None:
    if not img_bytes:
        raise ValueError("图片内容为空")
    if len(img_bytes) > MAX_IMAGE_BYTES:
        raise ValueError(f"图片体积超过上限（{MAX_IMAGE_BYTES // (1024 * 1024)}MB）")
    # 仅允许常见图片魔数：JPEG / PNG / GIF / WEBP
    valid = (
        img_bytes.startswith(b"\xff\xd8\xff")
        or img_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        or img_bytes.startswith(b"GIF87a")
        or img_bytes.startswith(b"GIF89a")
        or (len(img_bytes) >= 12 and img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP")
    )
    if not valid:
        raise ValueError("不支持的图片格式（仅接受 JPEG/PNG/GIF/WEBP）")


def group_lines_by_row(lines: List[Dict[str, Any]], y_tol: float = 14.0) -> List[Dict[str, Any]]:
    """
    将 OCR 检出的零散文本框按视觉行聚合（解决体检单“指标名 | 数值 | 单位”分列错行）。
    """
    if not lines:
        return []

    def _box_center(entry: Dict[str, Any]) -> tuple[float, float]:
        reg = entry.get("text_region")
        if isinstance(reg, list) and len(reg) >= 4:
            xs = [float(p[0]) for p in reg if isinstance(p, (list, tuple)) and len(p) >= 2]
            ys = [float(p[1]) for p in reg if isinstance(p, (list, tuple)) and len(p) >= 2]
            if xs and ys:
                return (min(xs), sum(ys) / len(ys))
        return (0.0, 0.0)

    has_coords = any(entry.get("text_region") for entry in lines)
    if not has_coords:
        return lines

    enriched = sorted(((e, *_box_center(e)) for e in lines), key=lambda t: (t[2], t[1]))
    rows: List[List[tuple[Dict[str, Any], float, float]]] = []
    for item in enriched:
        if not rows or abs(item[2] - rows[-1][0][2]) > y_tol:
            rows.append([item])
        else:
            rows[-1].append(item)

    merged: List[Dict[str, Any]] = []
    for row in rows:
        row_sorted = sorted(row, key=lambda t: t[1])
        merged_text = " ".join(str(t[0].get("text", "")).strip() for t in row_sorted if t[0].get("text"))
        confs = [float(t[0].get("confidence", 0.0)) for t in row_sorted]
        min_conf = min(confs) if confs else 0.0
        merged.append({
            "text": merged_text,
            "confidence": round(min_conf, 4),
            "text_region": row_sorted[0][0].get("text_region"),
            "segments": len(row_sorted),
        })
    return merged


class LocalRapidOCRClient:
    """内嵌 RapidOCR（ONNX Runtime CPU），零外部 HTTP 依赖。"""

    def __init__(self) -> None:
        self._engine: Any = None

    def _ensure_engine(self) -> Any:
        if self._engine is None:
            from rapidocr import RapidOCR  # type: ignore
            self._engine = RapidOCR()
        return self._engine

    def recognize_base64(self, image_base64: str) -> List[Dict[str, Any]]:
        img_bytes = base64.b64decode(image_base64, validate=True)
        _validate_image_bytes(img_bytes)
        engine = self._ensure_engine()
        output = engine(img_bytes)

        # 兼容 RapidOCR 新版 RapidOCROutput 对象与旧版 (list, elapse) 元组返回
        lines: List[Dict[str, Any]] = []
        if hasattr(output, "txts") and output.txts:
            boxes = getattr(output, "boxes", None)
            scores = getattr(output, "scores", None)
            for idx, txt in enumerate(output.txts):
                text = str(txt).strip()
                if not text:
                    continue
                box = boxes[idx].tolist() if boxes is not None and idx < len(boxes) and hasattr(boxes[idx], "tolist") else (boxes[idx] if boxes is not None and idx < len(boxes) else None)
                conf = float(scores[idx]) if scores is not None and idx < len(scores) else 0.0
                lines.append({"text": text, "confidence": conf, "text_region": box})
        elif isinstance(output, tuple) and output[0]:
            for entry in output[0]:
                if len(entry) >= 3:
                    box, text, conf = entry[0], str(entry[1]).strip(), float(entry[2])
                    if text:
                        lines.append({"text": text, "confidence": conf, "text_region": box})
        return group_lines_by_row(lines)

    @staticmethod
    def lines_to_raw_text(lines: List[Dict[str, Any]]) -> str:
        return "\n".join(line["text"] for line in lines if line.get("text"))


class LocalPaddleOCRClient:
    """可选：调用独立部署的 PaddleOCR HTTP 服务。"""

    def __init__(self, endpoint_url: Optional[str] = None, timeout_s: float = 25.0) -> None:
        self.endpoint_url = endpoint_url or os.environ.get(
            "OCR_SERVICE_URL", "http://paddleocr:8866/predict/ocr_system"
        )
        self.timeout_s = timeout_s

    def recognize_base64(self, image_base64: str) -> List[Dict[str, Any]]:
        _validate_image_bytes(base64.b64decode(image_base64, validate=True))
        payload = {"images": [image_base64]}
        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.post(self.endpoint_url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        results = data.get("results") or []
        if not results:
            return []

        lines: List[Dict[str, Any]] = []
        first_img_lines = results[0] if isinstance(results[0], list) else []
        for entry in first_img_lines:
            if not isinstance(entry, dict):
                continue
            text = str(entry.get("text", "")).strip()
            if not text:
                continue
            lines.append({
                "text": text,
                "confidence": float(entry.get("confidence", 0.0)),
                "text_region": entry.get("text_region"),
            })
        return group_lines_by_row(lines)

    @staticmethod
    def lines_to_raw_text(lines: List[Dict[str, Any]]) -> str:
        return "\n".join(line["text"] for line in lines if line.get("text"))

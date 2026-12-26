"""
安全与加密核心工具：
1. HMAC-SHA256 订单价格签名（防前端篡改）
2. 微信运动 wx.getWeRunData AES-128-CBC 解密（使用 session_key）
3. OTP 60s 冷却 / 连续失败 5 次锁 30 分钟 / 原子状态锁
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from typing import Any, Dict, Tuple

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_APP_ENV = os.environ.get("APP_ENV", "dev").strip().lower()
_RAW_ORDER_SECRET = os.environ.get("ORDER_SIGN_SECRET", "").strip()
if _APP_ENV in ("prod", "production") and (not _RAW_ORDER_SECRET or "change-in-prod" in _RAW_ORDER_SECRET):
    raise RuntimeError("生产环境必须显式配置安全的 ORDER_SIGN_SECRET")
ORDER_SIGN_SECRET = (_RAW_ORDER_SECRET or "health-c-dev-hmac-secret-change-in-prod").encode("utf-8")

_PHONE_PEPPER = os.environ.get("PHONE_HASH_PEPPER", "").strip().encode("utf-8") or ORDER_SIGN_SECRET


def hash_phone(phone: str) -> str:
    return hmac.new(_PHONE_PEPPER, f"phone:{phone}".encode("utf-8"), hashlib.sha256).hexdigest()


def mask_phone(phone: str) -> str:
    if len(phone) >= 7:
        return f"{phone[:3]}****{phone[-4:]}"
    return "****"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_prompt_text(prompt_text: str) -> str:
    return hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()


def sign_order_price(user_id: str, package_id: str, amount_cents: int) -> str:
    msg = f"{user_id}|{package_id}|{amount_cents}".encode("utf-8")
    return hmac.new(ORDER_SIGN_SECRET, msg, hashlib.sha256).hexdigest()


def verify_order_price_signature(user_id: str, package_id: str, amount_cents: int, sig: str) -> bool:
    expected = sign_order_price(user_id, package_id, amount_cents)
    return hmac.compare_digest(expected, sig)


def decrypt_werun_data(session_key_b64: str, encrypted_data_b64: str, iv_b64: str) -> Dict[str, Any]:
    """
    严格按照微信官方规范使用 session_key + AES-128-CBC + PKCS7 解密近 31 天微信运动步数密文。
    """
    session_key = base64.b64decode(session_key_b64)
    encrypted_data = base64.b64decode(encrypted_data_b64)
    iv = base64.b64decode(iv_b64)

    if len(session_key) != 16 or len(iv) != 16:
        raise ValueError("session_key 与 iv 解码后必须为 16 字节")

    cipher = Cipher(algorithms.AES(session_key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded_plain = decryptor.update(encrypted_data) + decryptor.finalize()

    unpadder = padding.PKCS7(128).unpadder()
    plain = unpadder.update(padded_plain) + unpadder.finalize()
    return json.loads(plain.decode("utf-8"))


def encrypt_werun_data_for_test(session_key_b64: str, payload: Dict[str, Any], iv_b64: str) -> str:
    """辅助测试构造合法 WeRun AES-128-CBC 密文。"""
    session_key = base64.b64decode(session_key_b64)
    iv = base64.b64decode(iv_b64)
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    padder = padding.PKCS7(128).padder()
    padded = padder.update(raw) + padder.finalize()
    cipher = Cipher(algorithms.AES(session_key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    enc = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(enc).decode("ascii")


class InMemoryGuardStore:
    """
    生产环境替换为 Redis：
    - OTP 60s 冷却
    - 连续失败 5 次锁定 30 分钟
    - C4 会话原子锁
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._otp_codes: Dict[str, Tuple[str, float]] = {}       # phone_hash -> (code, expires_at)
        self._otp_cooldown: Dict[str, float] = {}                # phone_hash -> next_allowed_ts
        self._fail_counts: Dict[str, int] = {}                   # phone_hash -> count
        self._lock_until: Dict[str, float] = {}                  # phone_hash -> unlock_ts
        self._session_locks: Dict[str, threading.Lock] = {}      # session_id -> Lock

    def get_session_lock(self, session_id: str) -> threading.Lock:
        with self._lock:
            if session_id not in self._session_locks:
                self._session_locks[session_id] = threading.Lock()
            return self._session_locks[session_id]

    def can_send_otp(self, phone_hash: str) -> Tuple[bool, int]:
        now = time.time()
        with self._lock:
            next_ts = self._otp_cooldown.get(phone_hash, 0)
            if now < next_ts:
                return False, int(next_ts - now) + 1
            return True, 0

    def set_otp(self, phone_hash: str, code: str, ttl_seconds: int = 300, cooldown_seconds: int = 60) -> None:
        now = time.time()
        with self._lock:
            self._otp_codes[phone_hash] = (code, now + ttl_seconds)
            self._otp_cooldown[phone_hash] = now + cooldown_seconds

    def is_locked(self, phone_hash: str) -> Tuple[bool, int]:
        now = time.time()
        with self._lock:
            unlock_ts = self._lock_until.get(phone_hash, 0)
            if now < unlock_ts:
                return True, int(unlock_ts - now) + 1
            if unlock_ts and now >= unlock_ts:
                self._lock_until.pop(phone_hash, None)
                self._fail_counts.pop(phone_hash, None)
            return False, 0

    def verify_otp(self, phone_hash: str, code: str) -> Tuple[bool, str]:
        now = time.time()
        with self._lock:
            unlock_ts = self._lock_until.get(phone_hash, 0)
            if now < unlock_ts:
                return False, "LOCKED"
            record = self._otp_codes.get(phone_hash)
            if not record or now > record[1] or not hmac.compare_digest(record[0], code):
                count = self._fail_counts.get(phone_hash, 0) + 1
                self._fail_counts[phone_hash] = count
                if count >= 5:
                    self._lock_until[phone_hash] = now + 1800  # 30 分钟锁定
                    return False, "LOCKED_30M"
                return False, f"INVALID_CODE_{count}"
            self._otp_codes.pop(phone_hash, None)
            self._fail_counts.pop(phone_hash, None)
            return True, "OK"

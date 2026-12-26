"""
微信小程序开放接口客户端封装：
1. jscode2session 换取 openid 与 session_key（仅供后端 WeRun AES-128-CBC 解密使用）
2. 订阅消息推送（C6a 快捷打卡卡片前置调用）
未配置 WECHAT_APP_ID / WECHAT_APP_SECRET 时抛出明确配置提示，严禁伪造响应。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

import httpx

WECHAT_API_BASE = "https://api.weixin.qq.com"
_shared_client: Optional[httpx.AsyncClient] = None


def _get_client() -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=8.0,
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
        )
    return _shared_client


async def aclose() -> None:
    if _shared_client is not None and not _shared_client.is_closed:
        await _shared_client.aclose()


class WeChatConfigError(RuntimeError):
    pass


def _get_creds() -> tuple[str, str]:
    app_id = os.environ.get("WECHAT_APP_ID", "").strip()
    app_secret = os.environ.get("WECHAT_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        raise WeChatConfigError("缺少 WECHAT_APP_ID 或 WECHAT_APP_SECRET 环境变量")
    return app_id, app_secret


async def code_to_session(js_code: str) -> Dict[str, Any]:
    app_id, app_secret = _get_creds()
    client = _get_client()
    resp = await client.get(
        f"{WECHAT_API_BASE}/sns/jscode2session",
        params={
            "appid": app_id,
            "secret": app_secret,
            "js_code": js_code,
            "grant_type": "authorization_code",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"jscode2session 失败: errcode={data.get('errcode')}")
    return data

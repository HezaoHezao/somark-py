"""官网档浏览器授权。device_code 只留在本次进程里，不写入配置。"""
from __future__ import annotations

import os
import time
from typing import Callable, Optional
from urllib.parse import urlparse

import httpx

from somark._config import get_active_profile, is_official_api_host

CLIENT_ID_CLI = "somark-cli"
CLIENT_ID_WORKBUDDY = "somark-workbuddy-cli"
ORIGIN_CN = "https://somark.cn"
ORIGIN_AI = "https://somark.ai"
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class BrowserAuthError(Exception):
    pass


def resolve_auth_origin(default: str) -> str:
    """本机联调可设 SOMARK_AUTH_ORIGIN=http://127.0.0.1:4869。明文只允许回环地址。"""
    override = (os.environ.get("SOMARK_AUTH_ORIGIN") or "").strip().rstrip("/")
    if not override:
        return default.rstrip("/")
    parsed = urlparse(override)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return override
    if parsed.scheme == "http" and host in _LOOPBACK_HOSTS:
        return override
    raise BrowserAuthError("SOMARK_AUTH_ORIGIN must be https, or http on a loopback host")


def _require_verification_uri(uri: str, origin: str) -> None:
    """授权页必须回到本次授权域。https 以外只接受回环联调。"""
    target = urlparse(uri)
    source = urlparse(origin)
    target_host = (target.hostname or "").lower()
    source_host = (source.hostname or "").lower()
    if not target_host or target_host != source_host:
        raise BrowserAuthError("授权服务返回异常")
    if target.scheme == "https":
        return
    if target.scheme == "http" and source.scheme == "http" and target_host in _LOOPBACK_HOSTS:
        return
    raise BrowserAuthError("授权服务返回异常")


def client_id_for_current_profile() -> str:
    if get_active_profile() == "workbuddy":
        return CLIENT_ID_WORKBUDDY
    return CLIENT_ID_CLI


def origin_for_official_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host in {"somark.ai", "www.somark.ai"}:
        return ORIGIN_AI
    return ORIGIN_CN


def _data(payload: object) -> dict:
    if not isinstance(payload, dict) or payload.get("code") not in (0, None):
        message = payload.get("message") if isinstance(payload, dict) else ""
        raise BrowserAuthError(message or "授权服务返回异常")
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise BrowserAuthError("授权服务返回异常")
    return data


def run_browser_login(
    *,
    origin: str,
    client_id: str,
    open_browser: bool,
    post: Optional[Callable] = None,
    sleep: Optional[Callable[[float], None]] = None,
    open_url: Optional[Callable[[str], None]] = None,
) -> dict:
    """发起并轮询，成功时返回 api_key 与 base_url。"""
    root = origin.rstrip("/")
    sender = post or _http_post
    pause = sleep or time.sleep
    try:
        created_payload = sender("POST", f"{root}/api/v2/integration_auth/requests", {"client_id": client_id})
    except httpx.HTTPError as exc:
        raise BrowserAuthError("授权服务返回异常") from exc
    created = _data(created_payload)
    request_id = str(created.get("request_id") or "")
    verification_uri = str(created.get("verification_uri") or "")
    verification_code = str(created.get("verification_code") or "")
    device_code = str(created.get("device_code") or "")
    try:
        expires_in = int(created.get("expires_in") or 600)
        interval = max(1, int(created.get("interval") or 5))
    except (TypeError, ValueError):
        raise BrowserAuthError("授权服务返回异常")
    if not request_id or not verification_uri or not verification_code or not device_code:
        raise BrowserAuthError("授权服务返回异常")
    _require_verification_uri(verification_uri, root)

    print(f"verification_code={verification_code}", flush=True)
    print(f"verification_uri={verification_uri}", flush=True)
    print("waiting for browser approval", flush=True)
    if open_browser and open_url is not None:
        open_url(verification_uri)
    elif open_browser:
        import webbrowser

        webbrowser.open(verification_uri)

    deadline = time.monotonic() + max(1, expires_in)
    body = {"client_id": client_id, "device_code": device_code}
    while time.monotonic() < deadline:
        try:
            status, payload, retry_after = sender("POLL", f"{root}/api/v2/integration_auth/token", body)
        except httpx.TransportError:
            pause(interval)
            continue
        if status == 429:
            pause(max(1, retry_after or interval))
            continue
        if status in {404, 409, 410}:
            raise BrowserAuthError("授权未完成，没有保存密钥")
        if 500 <= status <= 599:
            pause(interval)
            continue
        if status != 200:
            raise BrowserAuthError("授权服务返回异常")
        data = _data(payload)
        if data.get("status") == "pending":
            pause(interval)
            continue
        if data.get("status") == "approved" and data.get("api_key") and data.get("base_url"):
            base_url = str(data["base_url"]).rstrip("/")
            if not is_official_api_host(base_url):
                raise BrowserAuthError("授权服务返回异常")
            return {"api_key": str(data["api_key"]), "base_url": base_url}
        raise BrowserAuthError("授权服务返回异常")
    raise BrowserAuthError("授权已过期，没有保存密钥")


def _http_post(method: str, url: str, body: dict):
    with httpx.Client(timeout=30.0) as client:
        if method == "POST":
            try:
                response = client.post(url, json=body)
            except httpx.HTTPError as exc:
                raise BrowserAuthError("授权服务返回异常") from exc
            if response.status_code != 200:
                raise BrowserAuthError("授权服务返回异常")
            try:
                return response.json()
            except ValueError as exc:
                raise BrowserAuthError("授权服务返回异常") from exc
        response = client.post(url, json=body)
        retry_after = 0
        try:
            retry_after = int(response.headers.get("Retry-After") or 0)
        except ValueError:
            retry_after = 0
        payload = {}
        if response.content:
            try:
                payload = response.json()
            except ValueError:
                payload = {}
        return response.status_code, payload, retry_after

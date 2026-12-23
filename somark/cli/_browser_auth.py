"""SoMark API 的浏览器授权。device_code 只留在本次进程里，不写入配置。"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

import httpx

from somark._config import get_active_profile, is_official_api_host
from somark.cli._device import build_request_body
from somark.cli._locale import tr

# 后端 integration_clients 里登记的 id。2026-12-14 之前的版本用 somark-cli，
# 它们保存的会话在配置 session_client_id 里仍记着旧 id。
CLIENT_ID_CLI = "somark-cli-py"
CLIENT_ID_WORKBUDDY = "somark-workbuddy-cli"
ORIGIN_CN = "https://somark.cn"
ORIGIN_GLOBAL = "https://somark.ai"
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class BrowserAuthError(Exception):
    pass


class RequestRejected(BrowserAuthError):
    """发起授权请求时后端返回了非 200。"""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def _abnormal(detail: str = "") -> str:
    base = tr("授权服务返回异常", "The authorization service returned an unexpected response")
    return f"{base} ({detail})" if detail else base


@dataclass(frozen=True)
class SessionDraft:
    access_token: str
    refresh_token: str
    expires_in: int
    session_expires_at: str
    session_id: int
    account_label: str
    project_id: str
    project_name: str
    base_url: str


def _reason(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if isinstance(data, dict) and data.get("reason"):
        return str(data["reason"])
    return ""


def _poll_stop_message(status: int, payload: object) -> Optional[str]:
    reason = _reason(payload)
    if status == 403 or reason == "access_denied":
        return tr("授权已取消，请重新运行 somark login", "Authorization was cancelled. Run somark login again.")
    if status == 410 or reason == "expired_token":
        return tr("授权已过期，请重新运行 somark login", "Authorization expired. Run somark login again.")
    if status == 409:
        return tr("授权已失效，请重新运行 somark login", "Authorization is no longer valid. Run somark login again.")
    if status == 404:
        return tr("授权请求无效，请重新运行 somark login", "The authorization request is invalid. Run somark login again.")
    return None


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


def _is_loopback_url(url: str) -> bool:
    """本机联调：授权域和返回的 API 地址都在回环地址时，才接受 http。"""
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _same_origin(left: str, right: str) -> bool:
    """协议、主机、端口都相同。路径可以不同。"""
    a, b = urlparse(left), urlparse(right)
    try:
        return bool(a.scheme and a.hostname) and (a.scheme, a.hostname.lower(), a.port) == (
            b.scheme,
            (b.hostname or "").lower(),
            b.port,
        )
    except ValueError:
        return False


def _require_verification_uri(uri: str, origin: str) -> None:
    """授权页必须回到本次授权域。https 以外只接受回环联调。"""
    target = urlparse(uri)
    source = urlparse(origin)
    target_host = (target.hostname or "").lower()
    source_host = (source.hostname or "").lower()
    if not target_host or target_host != source_host:
        raise BrowserAuthError(_abnormal())
    if target.scheme == "https":
        return
    if target.scheme == "http" and source.scheme == "http" and target_host in _LOOPBACK_HOSTS:
        return
    raise BrowserAuthError(_abnormal())


def client_id_for_current_profile() -> str:
    if get_active_profile() == "workbuddy":
        return CLIENT_ID_WORKBUDDY
    return CLIENT_ID_CLI


def origin_for_official_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host in {"somark.ai", "www.somark.ai"}:
        return ORIGIN_GLOBAL
    return ORIGIN_CN


def _data(payload: object) -> dict:
    if not isinstance(payload, dict) or payload.get("code") not in (0, None):
        message = payload.get("message") if isinstance(payload, dict) else ""
        raise BrowserAuthError(message or _abnormal())
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise BrowserAuthError(_abnormal())
    return data


def run_browser_login(
    *,
    origin: str,
    client_id: str,
    open_browser: bool,
    device_label: Optional[str] = None,
    device_id: Optional[str] = None,
    post: Optional[Callable] = None,
    sleep: Optional[Callable[[float], None]] = None,
    open_url: Optional[Callable[[str], None]] = None,
) -> SessionDraft:
    """发起并轮询。成功时返回这次项目会话的令牌，不返回 API Key。"""
    root = origin.rstrip("/")
    sender = post or _http_post
    pause = sleep or time.sleep
    request_body = build_request_body(client_id, device_label, device_id)
    requests_url = f"{root}/api/v2/integration_auth/requests"
    try:
        try:
            created_payload = sender("POST", requests_url, request_body)
        except RequestRejected as exc:
            # 还没升级的后端只认 client_id、authorization_mode、device_label，多一个字段就返回 400。
            # 去掉 device_id 再发一次：照样能登录，只是同一台设备重新登录时不会覆盖原有授权。
            if exc.status_code != 400 or "device_id" not in request_body:
                raise
            request_body = build_request_body(client_id, device_label, None)
            created_payload = sender("POST", requests_url, request_body)
    except httpx.HTTPError as exc:
        raise BrowserAuthError(_abnormal()) from exc
    created = _data(created_payload)
    request_id = str(created.get("request_id") or "")
    verification_uri = str(created.get("verification_uri") or "")
    verification_code = str(created.get("verification_code") or "")
    device_code = str(created.get("device_code") or "")
    try:
        expires_in = int(created.get("expires_in") or 600)
        interval = max(1, int(created.get("interval") or 5))
    except (TypeError, ValueError):
        raise BrowserAuthError(_abnormal())
    if not request_id or not verification_uri or not verification_code or not device_code:
        raise BrowserAuthError(_abnormal())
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
        stop = _poll_stop_message(status, payload)
        if stop:
            raise BrowserAuthError(stop)
        if 500 <= status <= 599:
            pause(interval)
            continue
        if status != 200:
            raise BrowserAuthError(_abnormal())
        data = _data(payload)
        if data.get("status") == "pending":
            pause(interval)
            continue
        if data.get("api_key") and not data.get("access_token"):
            raise BrowserAuthError(
                tr(
                    "当前站点尚未开通项目授权，请使用 somark login --api-key",
                    "Project authorization is not available on this site yet. Use somark login --api-key.",
                )
            )
        if _is_approved(data, lenient=_is_loopback_url(root)) and data.get("access_token") and data.get("refresh_token") and data.get("base_url"):
            base_url = str(data["base_url"]).rstrip("/")
            # 授权域是官方站点，或 SOMARK_AUTH_ORIGIN 指定的测试环境（如 https://sit.somark.ai）：API 地址只能在官方站点或同一个源上
            if not (
                is_official_api_host(base_url)
                or _same_origin(base_url, root)
                or _is_loopback_url(root) and _is_loopback_url(base_url)
            ):
                raise BrowserAuthError(_abnormal())
            project = _project_of(data)
            try:
                session_id = int(data.get("session_id"))
                token_ttl = int(data.get("expires_in") or 900)
            except (TypeError, ValueError):
                raise BrowserAuthError(_abnormal(_shape(data)))
            return SessionDraft(
                access_token=str(data["access_token"]),
                refresh_token=str(data["refresh_token"]),
                expires_in=token_ttl,
                session_expires_at=str(data.get("session_expires_at") or ""),
                session_id=session_id,
                account_label=str(data.get("account_label") or ""),
                project_id=str(project.get("id") or ""),
                project_name=str(project.get("name") or ""),
                base_url=base_url,
            )
        raise BrowserAuthError(_abnormal(_shape(data)))
    raise BrowserAuthError(tr("授权已过期，请重新运行 somark login", "Authorization expired. Run somark login again."))


def _is_approved(data: dict, *, lenient: bool) -> bool:
    """交接文档约定 status=approved。官方站点必须带；只有本机回环联调时，才容忍后端省略 status。"""
    if "status" in data:
        return data.get("status") == "approved"
    return lenient and bool(data.get("access_token"))


def _project_of(data: dict) -> dict:
    """文档形状是嵌套的 project {id, name}；现有实现返回扁平的 project_id / project_name。两种都认。"""
    nested = data.get("project")
    if isinstance(nested, dict):
        return nested
    return {"id": data.get("project_id"), "name": data.get("project_name")}


def _shape(data: object) -> str:
    """只列出返回了哪些字段，不带值，用于排查格式不一致。"""
    if not isinstance(data, dict):
        return "non-object"
    return "fields: " + ",".join(sorted(str(key) for key in data))


def _http_post(method: str, url: str, body: dict):
    with httpx.Client(timeout=30.0) as client:
        if method == "POST":
            try:
                response = client.post(url, json=body)
            except httpx.HTTPError as exc:
                raise BrowserAuthError(_abnormal(f"{type(exc).__name__}, {url}")) from exc
            if response.status_code != 200:
                raise RequestRejected(_abnormal(f"HTTP {response.status_code}, {url}"), response.status_code)
            try:
                return response.json()
            except ValueError as exc:
                raise BrowserAuthError(_abnormal()) from exc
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

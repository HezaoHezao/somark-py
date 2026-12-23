from __future__ import annotations
import time
from typing import Optional, Any, Dict

import httpx

from somark._exceptions import (
    CredentialRejected,
    SessionExpired,
    raise_for_code,
    AuthenticationError,
    ConnectionError,
    TimeoutError,
    RateLimitError,
    APIError,
)

# Codes that trigger automatic retry
RETRY_CODES = {1101, 1124}
RETRY_HTTP_STATUSES = {500, 502, 503, 504}


def _describe(exc: Exception) -> str:
    """部分 httpx 异常（如 RemoteProtocolError）的 str 为空，至少给出异常类型。"""
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _payload_of(response: httpx.Response) -> Dict[str, Any]:
    try:
        parsed = response.json()
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _reason_of(response: httpx.Response) -> Optional[str]:
    data = _payload_of(response).get("data")
    reason = data.get("reason") if isinstance(data, dict) else None
    return str(reason) if reason else None


def _is_expired_token(response: httpx.Response) -> bool:
    """只有服务端明确说访问令牌失效，才值得刷新后重试。其他 401 不重试。"""
    return response.status_code == 401 and _reason_of(response) == "invalid_token"


def _expired_message(client) -> str:
    supplier = getattr(client, "expired_message", None)
    if callable(supplier):
        return str(supplier())
    return "The application authorization is no longer valid. Run somark login again."


# 后端 parse_access 的拒绝原因。后端文案偏短，这里补一句用户能照做的下一步。
_REASON_HINTS = {
    "key_without_project": (
        "API Key 尚未绑定项目。请在工作台为该密钥绑定项目后重试",
        "This API key is not bound to a project. Choose a project for it in the workbench, then retry.",
    ),
    "project_unavailable": (
        "当前凭据所属项目不可用。请更换 API Key，或重新运行 somark login 并选择可用项目",
        "The credential's project is no longer available. Use another key, or run somark login and choose a project.",
    ),
    "multiple_credentials": (
        "请求包含多种凭据。请仅使用 API Key 或应用授权中的一种",
        "A request can carry only one credential (API key or application authorization).",
    ),
}


def _hint(reason: Optional[str]) -> Optional[str]:
    pair = _REASON_HINTS.get(reason or "")
    if pair is None:
        return None
    from somark.cli._locale import is_english  # 只依赖标准库，与 CLI 其余提示同一套语言判断

    return pair[1] if is_english() else pair[0]


def _raise_client_error(response: httpx.Response) -> None:
    payload = _payload_of(response)
    data = payload.get("data")
    reason = data.get("reason") if isinstance(data, dict) else None
    reason = str(reason) if reason else None
    message = _hint(reason) or payload.get("message") or payload.get("msg") or f"HTTP {response.status_code}"
    code = payload.get("code", response.status_code)
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = response.status_code
    error_class = CredentialRejected if response.status_code in (401, 403) else APIError
    raise error_class(str(message), code=code, status_code=response.status_code, reason=reason)


class HttpClient:
    def __init__(
        self,
        api_key: Optional[str],
        base_url: str,
        timeout: float,
        max_retries: int,
        http_client: Optional[httpx.Client] = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._client = http_client or httpx.Client(timeout=timeout)
        self._own_client = http_client is None
        self.bearer_supplier = None
        self.recover_auth = None
        self.expired_message = None

    def _bearer(self, explicit: Optional[str]) -> Optional[str]:
        if explicit:
            return explicit
        supplier = self.bearer_supplier
        if supplier is None:
            return None
        token = supplier()
        return str(token) if token else None

    def _form(self, data: Dict[str, Any], bearer: Optional[str]) -> Dict[str, Any]:
        result = dict(data)
        if bearer:
            return result
        if self.api_key:
            result["api_key"] = self.api_key
        return result

    def post(
        self,
        path: str,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        bearer: Optional[str] = None,
    ) -> dict:
        url = self.base_url + path
        request_headers = dict(headers or {})
        last_exc = None
        recovered = False
        attempt = -1
        while attempt < self.max_retries:
            attempt += 1
            token = self._bearer(bearer)
            if token:
                request_headers["Authorization"] = f"Bearer {token}"
            else:
                request_headers.pop("Authorization", None)
            form_data = self._form(data or {}, token)
            try:
                if files:
                    response = self._client.post(url, data=form_data, files=files, headers=request_headers)
                else:
                    response = self._client.post(url, data=form_data, headers=request_headers)
                if self.recover_auth and _is_expired_token(response):
                    if recovered:
                        raise SessionExpired(_expired_message(self))
                    recovered = True
                    self.recover_auth(token)
                    attempt -= 1  # 续期后的重发不占重试次数；Idempotency-Key 沿用同一份 headers
                    continue
                if 400 <= response.status_code <= 499:
                    _raise_client_error(response)
                if response.status_code in RETRY_HTTP_STATUSES and attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                response.raise_for_status()
                result = response.json()
                code = result.get("code", -1)
                if code != 0:
                    if code in RETRY_CODES and attempt < self.max_retries:
                        time.sleep(2 ** attempt)
                        continue
                    raise_for_code(code, result.get("message", result.get("msg", "")))
                return result
            except httpx.TimeoutException as e:
                last_exc = TimeoutError(_describe(e))
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
            except httpx.UnsupportedProtocol as e:
                raise ConnectionError(_describe(e))
            except httpx.TransportError as e:
                # 连接被重置、读写中断、协议错误、代理错误等都属于传输层故障。
                # 每次提交都带 Idempotency-Key，重发不会重复建任务或重复扣费。
                last_exc = ConnectionError(_describe(e))
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
            except (AuthenticationError, APIError):
                raise
        raise last_exc or APIError("Request failed after retries")

    def close(self) -> None:
        if self._own_client:
            self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class AsyncHttpClient:
    def __init__(
        self,
        api_key: Optional[str],
        base_url: str,
        timeout: float,
        max_retries: int,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._client = http_client or httpx.AsyncClient(timeout=timeout)
        self._own_client = http_client is None
        self.bearer_supplier = None
        self.recover_auth = None
        self.expired_message = None

    def _bearer(self, explicit: Optional[str]) -> Optional[str]:
        if explicit:
            return explicit
        supplier = self.bearer_supplier
        if supplier is None:
            return None
        token = supplier()
        return str(token) if token else None

    def _form(self, data: Dict[str, Any], bearer: Optional[str]) -> Dict[str, Any]:
        result = dict(data)
        if bearer:
            return result
        if self.api_key:
            result["api_key"] = self.api_key
        return result

    async def post(
        self,
        path: str,
        data: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        bearer: Optional[str] = None,
    ) -> dict:
        import asyncio
        url = self.base_url + path
        request_headers = dict(headers or {})
        last_exc = None
        recovered = False
        attempt = -1
        while attempt < self.max_retries:
            attempt += 1
            token = self._bearer(bearer)
            if token:
                request_headers["Authorization"] = f"Bearer {token}"
            else:
                request_headers.pop("Authorization", None)
            form_data = self._form(data or {}, token)
            try:
                if files:
                    response = await self._client.post(url, data=form_data, files=files, headers=request_headers)
                else:
                    response = await self._client.post(url, data=form_data, headers=request_headers)
                if self.recover_auth and _is_expired_token(response):
                    if recovered:
                        raise SessionExpired(_expired_message(self))
                    recovered = True
                    self.recover_auth(token)
                    attempt -= 1  # 续期后的重发不占重试次数；Idempotency-Key 沿用同一份 headers
                    continue
                if 400 <= response.status_code <= 499:
                    _raise_client_error(response)
                if response.status_code in RETRY_HTTP_STATUSES and attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)
                    continue
                response.raise_for_status()
                result = response.json()
                code = result.get("code", -1)
                if code != 0:
                    if code in RETRY_CODES and attempt < self.max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise_for_code(code, result.get("message", result.get("msg", "")))
                return result
            except httpx.TimeoutException as e:
                last_exc = TimeoutError(_describe(e))
                if attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)
            except httpx.UnsupportedProtocol as e:
                raise ConnectionError(_describe(e))
            except httpx.TransportError as e:
                last_exc = ConnectionError(_describe(e))
                if attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt)
            except (AuthenticationError, APIError):
                raise
        raise last_exc or APIError("Request failed after retries")

    async def close(self) -> None:
        if self._own_client:
            await self._client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

"""传输层故障的重试：除了连不上和超时，读写中断、连接被重置也要重发，且复用同一个幂等键。"""

import asyncio
import time

import httpx
import pytest

from somark._exceptions import ConnectionError as SoMarkConnectionError
from somark._http import AsyncHttpClient, HttpClient


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    async def instant(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", instant)


def _flaky(errors):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("idempotency-key"))
        if errors:
            raise errors.pop(0)(f"boom-{len(seen)}", request=request)
        return httpx.Response(200, json={"code": 0, "data": {"ok": True}})

    return handler, seen


@pytest.mark.parametrize("error", [httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ProxyError])
def test_transport_errors_are_retried_with_the_same_idempotency_key(error):
    handler, seen = _flaky([error])
    client = HttpClient("sk-x", "https://somark.cn/api/v1", 5, 2, httpx.Client(transport=httpx.MockTransport(handler)))
    result = client.post("/parse/sync", data={}, headers={"Idempotency-Key": "key-0123456789abcdef"})
    assert result["data"]["ok"] is True
    assert seen == ["key-0123456789abcdef", "key-0123456789abcdef"]


def test_exhausted_transport_retries_raise_a_somark_connection_error():
    handler, seen = _flaky([httpx.ReadError, httpx.ReadError, httpx.ReadError])
    client = HttpClient("sk-x", "https://somark.cn/api/v1", 5, 2, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(SoMarkConnectionError, match="ReadError"):
        client.post("/parse/sync", data={})
    assert len(seen) == 3


def test_unsupported_protocol_is_not_retried():
    handler, seen = _flaky([httpx.UnsupportedProtocol])
    client = HttpClient("sk-x", "https://somark.cn/api/v1", 5, 3, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(SoMarkConnectionError):
        client.post("/parse/sync", data={})
    assert len(seen) == 1


def test_async_client_retries_transport_errors_too():
    handler, seen = _flaky([httpx.ReadError])

    async def run():
        client = AsyncHttpClient(
            "sk-x", "https://somark.cn/api/v1", 5, 2, httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return await client.post("/parse/sync", data={}, headers={"Idempotency-Key": "key-0123456789abcdef"})

    assert asyncio.run(run())["data"]["ok"] is True
    assert seen == ["key-0123456789abcdef", "key-0123456789abcdef"]

import asyncio
import threading
import time

import httpx
import pytest

from somark._exceptions import APIError, SessionExpired
from somark._http import AsyncHttpClient, HttpClient
from somark.cli._session import SessionStore
from somark.cli._session_http import FileLock, attach_session, refresh
from tests.test_session_store import MemoryKeyring, _session

INVALID_TOKEN = {"code": 401, "message": "访问令牌无效", "data": {"reason": "invalid_token"}}


def test_refresh_is_serialized():
    store = SessionStore(MemoryKeyring())
    session = _session(refresh_token="old")
    store.save(session)
    calls = {"n": 0}

    def post(url, body):
        calls["n"] += 1
        assert body["refresh_token"] == "old"
        return 200, {"code": 0, "data": {"access_token": "a2", "refresh_token": "r2", "expires_in": 900}}

    lock = threading.Lock()
    threads = [
        threading.Thread(target=lambda: refresh("https://somark.cn", session, store, post, lock))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert calls["n"] == 1
    assert store.load("cn", "somark-cli").refresh_token == "r2"


def test_refresh_401_does_not_replace_the_stored_token():
    store = SessionStore(MemoryKeyring())
    session = _session(refresh_token="old")
    store.save(session)

    def post(url, body):
        return 401, {"code": 401, "data": {"reason": "invalid_token"}}

    with pytest.raises(SessionExpired):
        refresh("https://somark.cn", session, store, post, threading.Lock())
    assert store.load("cn", "somark-cli").refresh_token == "old"


def _attached(handler, max_retries=0, session=None):
    store = SessionStore(MemoryKeyring())
    session = session or _session(access_expires_at=time.time() + 3600)
    store.save(session)
    refreshes = []

    def post(url, body):
        refreshes.append(body["refresh_token"])
        return 200, {"code": 0, "data": {"access_token": "new", "refresh_token": "r2", "expires_in": 900}}

    client = HttpClient(
        None,
        "https://somark.cn/api/v1",
        5,
        max_retries,
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    attach_session(client, session, store, post=post, lock=threading.Lock())
    return client, store, refreshes


def test_invalid_token_refreshes_once_and_reuses_the_idempotency_key():
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("authorization"), request.headers.get("idempotency-key")))
        if len(seen) == 1:
            return httpx.Response(401, json=INVALID_TOKEN)
        return httpx.Response(200, json={"code": 0, "data": {}})

    client, store, refreshes = _attached(handler)
    client.post("/parse/sync", data={}, headers={"Idempotency-Key": "same-key-0123456789"})
    assert seen == [("Bearer a", "same-key-0123456789"), ("Bearer new", "same-key-0123456789")]
    assert refreshes == ["r"]
    assert store.load("cn", "somark-cli").refresh_token == "r2"


def test_second_invalid_token_means_login_again_and_stops():
    calls = {"n": 0}

    def handler(request: httpx.Request):
        calls["n"] += 1
        return httpx.Response(401, json=INVALID_TOKEN)

    client, _store, refreshes = _attached(handler, max_retries=3)
    with pytest.raises(SessionExpired, match="somark login"):
        client.post("/parse/sync", data={})
    assert calls["n"] == 2
    assert len(refreshes) == 1


def test_other_401_does_not_trigger_a_refresh():
    def handler(request: httpx.Request):
        return httpx.Response(401, json={"code": 401, "message": "denied", "data": {"reason": "forbidden"}})

    client, _store, refreshes = _attached(handler, max_retries=3)
    with pytest.raises(APIError) as caught:
        client.post("/parse/sync", data={})
    assert caught.value.reason == "forbidden"
    assert refreshes == []


def test_401_without_a_reason_does_not_trigger_a_refresh():
    def handler(request: httpx.Request):
        return httpx.Response(401, json={"code": 401, "message": "denied"})

    client, _store, refreshes = _attached(handler, max_retries=3)
    with pytest.raises(APIError):
        client.post("/parse/sync", data={})
    assert refreshes == []


def test_refresh_resend_works_even_with_zero_retries():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("authorization"))
        if len(seen) == 1:
            return httpx.Response(401, json=INVALID_TOKEN)
        return httpx.Response(200, json={"code": 0, "data": {}})

    client, _store, _refreshes = _attached(handler, max_retries=0)
    client.post("/parse/sync", data={})
    assert seen == ["Bearer a", "Bearer new"]


def test_async_client_refreshes_on_invalid_token_only():
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("authorization"), request.headers.get("idempotency-key")))
        if len(seen) == 1:
            return httpx.Response(401, json=INVALID_TOKEN)
        return httpx.Response(200, json={"code": 0, "data": {}})

    store = SessionStore(MemoryKeyring())
    session = _session(access_expires_at=time.time() + 3600)
    store.save(session)

    def post(url, body):
        return 200, {"code": 0, "data": {"access_token": "new", "refresh_token": "r2", "expires_in": 900}}

    async def run():
        client = AsyncHttpClient(
            None,
            "https://somark.cn/api/v1",
            5,
            0,
            httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        attach_session(client, session, store, post=post, lock=threading.Lock())
        await client.post("/parse/sync", data={}, headers={"Idempotency-Key": "same-key-0123456789"})

    asyncio.run(run())
    assert seen == [("Bearer a", "same-key-0123456789"), ("Bearer new", "same-key-0123456789")]


def test_expired_access_token_is_refreshed_before_sending():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"code": 0, "data": {}})

    client, _store, refreshes = _attached(handler, session=_session(access_expires_at=time.time() - 5))
    client.post("/parse/sync", data={})
    assert refreshes == ["r"]
    assert seen == ["Bearer new"]


def test_bearer_request_omits_api_key_and_reads_401_reason():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.content.decode()
        seen["idem"] = request.headers.get("idempotency-key")
        return httpx.Response(200, json={"code": 0, "data": {}})

    client = HttpClient("sk-secret", "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(handler)))
    client.post("/parse/sync", data={"a": "b"}, bearer="tok", headers={"Idempotency-Key": "abc"})
    assert seen["auth"] == "Bearer tok"
    assert "api_key" not in seen["body"]
    assert seen["idem"] == "abc"

    def denied(request: httpx.Request):
        return httpx.Response(401, json=INVALID_TOKEN)

    denied_client = HttpClient("sk-secret", "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(denied)))
    with pytest.raises(APIError) as caught:
        denied_client.post("/parse/sync", data={})
    assert caught.value.status_code == 401
    assert caught.value.reason == "invalid_token"


def test_file_lock_excludes_a_second_holder(tmp_path):
    path = tmp_path / "refresh-cn-somark-cli.lock"
    order = []
    first_inside = threading.Event()
    release_first = threading.Event()

    def first():
        with FileLock(path):
            order.append("first-in")
            first_inside.set()
            release_first.wait(5)
            order.append("first-out")

    def second():
        first_inside.wait(5)
        with FileLock(path):
            order.append("second-in")

    one = threading.Thread(target=first)
    two = threading.Thread(target=second)
    one.start()
    two.start()
    first_inside.wait(5)
    time.sleep(0.3)
    assert order == ["first-in"]
    release_first.set()
    one.join(5)
    two.join(5)
    assert order == ["first-in", "first-out", "second-in"]
    assert path.exists()
    assert path.read_bytes() in (b"", b"\0")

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


def test_refresh_401_forgets_the_dead_local_session():
    """后端拒绝续期：不写入新令牌，并删掉本机这条已不能用的会话，status 才不会继续报已登录。"""
    store = SessionStore(MemoryKeyring())
    session = _session(refresh_token="old")
    store.save(session)

    def post(url, body):
        return 401, {"code": 401, "data": {"reason": "invalid_token"}}

    with pytest.raises(SessionExpired, match="somark login"):
        refresh("https://somark.cn", session, store, post, threading.Lock())
    assert store.load("cn", "somark-cli") is None


def _refresh_with(*replies):
    store = SessionStore(MemoryKeyring())
    session = _session(refresh_token="old")
    store.save(session)
    sent = []
    queue = list(replies)

    def post(url, body):
        sent.append(body["refresh_token"])
        return queue.pop(0)

    return store, session, sent, post


@pytest.mark.parametrize(
    "reply",
    [
        (0, {}),
        (429, {"code": 429, "message": "slow down"}),
        (503, {"code": 503, "message": "授权服务暂不可用"}),
    ],
)
def test_transient_refresh_failures_keep_the_session_and_do_not_ask_to_login(reply):
    from somark._exceptions import ConnectionError as SoMarkConnectionError

    store, session, _sent, post = _refresh_with(reply)
    with pytest.raises(SoMarkConnectionError) as caught:
        refresh("https://somark.cn", session, store, post, threading.Lock())
    assert "somark login" not in str(caught.value)
    assert store.load("cn", "somark-cli").refresh_token == "old"


def test_refresh_conflict_is_retried_once_under_the_grace_window():
    ok = (200, {"code": 0, "data": {"access_token": "a2", "refresh_token": "r2", "expires_in": 900}})
    conflict = (409, {"code": 409, "data": {"reason": "refresh_conflict"}})
    store, session, sent, post = _refresh_with(conflict, ok)
    updated = refresh("https://somark.cn", session, store, post, threading.Lock())
    assert sent == ["old", "old"]
    assert updated.refresh_token == "r2"
    assert store.load("cn", "somark-cli").refresh_token == "r2"


def test_client_disabled_is_reported_but_the_session_is_kept():
    store, session, _sent, post = _refresh_with((401, {"code": 401, "data": {"reason": "client_disabled"}}))
    with pytest.raises(SessionExpired, match="停用"):
        refresh("https://somark.cn", session, store, post, threading.Lock())
    assert store.load("cn", "somark-cli") is not None


@pytest.mark.parametrize(
    "status,reason,expected",
    [
        (401, "refresh_token_reused", "重复使用"),
        (401, "session_revoked", "已被撤销"),
        (401, "session_expired", "30 天"),
        (409, "project_unavailable", "项目已不可用"),
        (404, None, "已失效"),
    ],
)
def test_terminal_refresh_rejections_explain_why_and_forget_the_session(status, reason, expected):
    payload = {"code": status, "data": {"reason": reason} if reason else ""}
    store, session, _sent, post = _refresh_with((status, payload))
    with pytest.raises(SessionExpired) as caught:
        refresh("https://somark.cn", session, store, post, threading.Lock())
    assert expected in str(caught.value)
    assert "somark login" in str(caught.value)
    assert store.load("cn", "somark-cli") is None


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


def test_one_file_lock_instance_is_exclusive_across_threads(tmp_path):
    """attach_session 只建一个锁实例，批量解析的所有线程共用它。"""
    lock = FileLock(tmp_path / "refresh-cn-somark-cli.lock")
    state = {"inside": 0, "max": 0}
    errors = []

    def work():
        try:
            with lock:
                state["inside"] += 1
                state["max"] = max(state["max"], state["inside"])
                time.sleep(0.05)
                state["inside"] -= 1
        except Exception as exc:  # pragma: no cover - 失败时给出原因
            errors.append(repr(exc))

    threads = [threading.Thread(target=work) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert errors == []
    assert state["max"] == 1


def test_file_lock_gives_up_with_a_clear_error_after_the_timeout(tmp_path):
    from somark._exceptions import TimeoutError as SoMarkTimeout

    path = tmp_path / "refresh-cn-somark-cli.lock"
    holder_in = threading.Event()
    release = threading.Event()

    def hold():
        with FileLock(path):
            holder_in.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    holder_in.wait(5)
    try:
        with pytest.raises(SoMarkTimeout, match="somark"):
            with FileLock(path, timeout=0.2):
                pass
    finally:
        release.set()
        thread.join(5)


def test_concurrent_batch_requests_refresh_only_once_with_the_default_lock():
    """不注入锁：走 lock_for 的真实文件锁。令牌到期时多线程同时发请求，只续期一次。"""
    store = SessionStore(MemoryKeyring())
    session = _session(access_expires_at=time.time() - 5)
    store.save(session)
    posts = []
    posts_lock = threading.Lock()

    def post(url, body):
        with posts_lock:
            posts.append(body["refresh_token"])
            n = len(posts)
        time.sleep(0.05)
        return 200, {"code": 0, "data": {"access_token": f"a{n}", "refresh_token": f"r{n}", "expires_in": 900}}

    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"code": 0, "data": {}})

    client = HttpClient(None, "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(handler)))
    attach_session(client, session, store, post=post)
    errors = []

    def send():
        try:
            client.post("/parse/sync", data={})
        except Exception as exc:  # pragma: no cover
            errors.append(repr(exc))

    threads = [threading.Thread(target=send) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert errors == []
    assert posts == ["r"]
    assert set(seen) == {"Bearer a1"}
    assert store.load("cn", "somark-cli").refresh_token == "r1"


def test_recover_skips_the_refresh_when_another_request_already_renewed():
    store = SessionStore(MemoryKeyring())
    session = _session(access_token="old-access", access_expires_at=time.time() + 3600)
    store.save(session)
    posts = []

    def post(url, body):
        posts.append(body)
        return 200, {"code": 0, "data": {"access_token": "x", "refresh_token": "y", "expires_in": 900}}

    client = HttpClient(None, "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))))
    attach_session(client, session, store, post=post, lock=threading.Lock())
    from dataclasses import replace

    store.save(replace(session, access_token="renewed", refresh_token="r-renewed"))
    client.recover_auth("old-access")
    assert posts == []
    client.recover_auth("renewed")
    assert len(posts) == 1

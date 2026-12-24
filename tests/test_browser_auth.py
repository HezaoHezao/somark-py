"""Browser authorization polling. No network."""

import httpx
import pytest

from somark.cli._browser_auth import BrowserAuthError, resolve_auth_origin, run_browser_login


def _created():
    return {
        "code": 0,
        "data": {
            "request_id": "req-1",
            "verification_uri": "https://somark.cn/authorize?request_id=req-1",
            "verification_code": "ABCD-EFGH",
            "device_code": "device-secret-value",
            "expires_in": 600,
            "interval": 5,
        },
    }


def test_pending_then_approved_returns_key_without_device_code(capsys):
    polls = {"n": 0}

    def post(method, url, body):
        if method == "POST":
            assert body["client_id"] == "somark-workbuddy-cli"
            assert body["authorization_mode"] == "project"
            assert "device_id" not in body
            assert url == "https://somark.cn/api/v2/integration_auth/requests"
            return _created()
        polls["n"] += 1
        assert body["device_code"] == "device-secret-value"
        if polls["n"] == 1:
            return 429, {}, 2
        if polls["n"] == 2:
            return 200, {"code": 0, "data": {"status": "pending"}}, 0
        return 200, {
            "code": 0,
            "data": {
                "status": "approved",
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "expires_in": 900,
                "session_id": 41,
                "account_label": "user@example.com",
                "project": {"id": "prj_123", "name": "默认项目"},
                "base_url": "https://somark.cn/api/v1/",
            },
        }, 0

    slept = []
    saved = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-workbuddy-cli",
        open_browser=False,
        post=post,
        sleep=slept.append,
    )
    assert saved.access_token == "access-1"
    assert saved.refresh_token == "refresh-1"
    assert saved.base_url == "https://somark.cn/api/v1"
    assert saved.project_id == "prj_123"
    assert "device_code" not in saved.__dict__
    out = capsys.readouterr().out
    assert "verification_code=ABCD-EFGH" in out
    assert "verification_uri=https://somark.cn/authorize?request_id=req-1" in out
    assert "device-secret-value" not in out
    assert slept == [2, 5]


def test_expired_request_stops_without_a_key():
    def post(method, url, body):
        if method == "POST":
            created = _created()
            created["data"]["verification_uri"] = "https://somark.ai/authorize?request_id=req-1"
            return created
        return 410, {"message": "expired"}, 0

    try:
        run_browser_login(
            origin="https://somark.ai",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "授权已过期" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def _approved():
    return 200, {
        "code": 0,
        "data": {
            "status": "approved",
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_in": 900,
            "session_id": 41,
            "project": {"id": "prj_123", "name": "默认项目"},
            "base_url": "https://somark.cn/api/v1",
        },
    }, 0


def test_poll_5xx_retries_on_interval_then_returns_key():
    polls = {"n": 0}

    def post(method, url, body):
        if method == "POST":
            return _created()
        polls["n"] += 1
        if polls["n"] == 1:
            return 500, {}, 0
        if polls["n"] == 2:
            return 503, {}, 1
        return _approved()

    slept = []
    saved = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-cli",
        open_browser=False,
        post=post,
        sleep=slept.append,
    )
    assert saved.access_token == "access-1"
    assert slept == [5, 5]


def test_poll_transport_errors_retry_on_interval_then_return_key():
    polls = {"n": 0}

    def post(method, url, body):
        if method == "POST":
            return _created()
        polls["n"] += 1
        if polls["n"] == 1:
            raise httpx.ConnectError("connection failed")
        if polls["n"] == 2:
            raise httpx.ReadTimeout("timed out")
        return _approved()

    slept = []
    saved = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-cli",
        open_browser=False,
        post=post,
        sleep=slept.append,
    )
    assert saved.access_token == "access-1"
    assert slept == [5, 5]


def test_poll_5xx_until_deadline_stops_without_a_key(monkeypatch):
    clock = {"t": 1_000.0}
    monkeypatch.setattr("somark.cli._browser_auth.time.monotonic", lambda: clock["t"])

    def post(method, url, body):
        if method == "POST":
            created = _created()
            created["data"]["expires_in"] = 10
            created["data"]["interval"] = 5
            return created
        return 502, {}, 0

    def sleep(seconds):
        clock["t"] += seconds

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=sleep,
        )
    except BrowserAuthError as exc:
        assert str(exc) == "授权已过期，请重新运行 somark login"
    else:
        raise AssertionError("expected BrowserAuthError")


def test_terminal_poll_statuses_stop_without_retry():
    for status in (404, 409, 410):
        calls = {"n": 0}

        def post(method, url, body, status=status):
            if method == "POST":
                return _created()
            calls["n"] += 1
            return status, {}, 0

        slept = []
        expected = {404: "授权请求无效", 409: "授权已失效", 410: "授权已过期"}[status]
        try:
            run_browser_login(
                origin="https://somark.cn",
                client_id="somark-cli",
                open_browser=False,
                post=post,
                sleep=slept.append,
            )
        except BrowserAuthError as exc:
            assert expected in str(exc)
        else:
            raise AssertionError(f"expected BrowserAuthError for {status}")
        assert calls["n"] == 1
        assert slept == []


def test_create_request_transport_error_is_browser_auth_error():
    def post(method, url, body):
        raise httpx.ConnectError("connection failed")

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "授权服务返回异常" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def test_create_request_non_json_is_browser_auth_error(monkeypatch):
    def handler(request):
        return httpx.Response(200, text="<html>nope</html>")

    real_client = httpx.Client

    class _Client:
        def __init__(self, *args, **kwargs):
            self._client = real_client(transport=httpx.MockTransport(handler))

        def __enter__(self):
            return self._client

        def __exit__(self, *args):
            self._client.close()

    monkeypatch.setattr("somark.cli._browser_auth.httpx.Client", _Client)
    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "授权服务返回异常" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def test_verification_uri_must_match_auth_host():
    opened = []

    def post(method, url, body):
        created = _created()
        created["data"]["verification_uri"] = "https://evil.example/authorize"
        return created

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=True,
            post=post,
            sleep=lambda _seconds: None,
            open_url=opened.append,
        )
    except BrowserAuthError as exc:
        assert "授权服务返回异常" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")
    assert opened == []


def test_approved_base_url_must_be_official_https():
    def post(method, url, body):
        if method == "POST":
            return _created()
        return 200, {
            "code": 0,
            "data": {
                "status": "approved",
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "session_id": 41,
                "project": {"id": "prj_1", "name": "默认项目"},
                "base_url": "http://somark.cn/api/v1",
            },
        }, 0

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "授权服务返回异常" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def test_auth_origin_http_is_loopback_only(monkeypatch):
    monkeypatch.setenv("SOMARK_AUTH_ORIGIN", "http://127.0.0.1:4869")
    assert resolve_auth_origin("https://somark.cn") == "http://127.0.0.1:4869"
    monkeypatch.setenv("SOMARK_AUTH_ORIGIN", "http://evil.example")
    try:
        resolve_auth_origin("https://somark.cn")
    except BrowserAuthError as exc:
        assert "SOMARK_AUTH_ORIGIN" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def test_legacy_api_key_response_is_rejected():
    def post(method, url, body):
        if method == "POST":
            return _created()
        return 200, {
            "code": 0,
            "data": {"status": "approved", "api_key": "sk-live", "base_url": "https://somark.cn/api/v1"},
        }, 0

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "尚未开通项目授权" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def _approved_with(base_url):
    return 200, {
        "code": 0,
        "data": {
            "status": "approved",
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "session_id": 41,
            "project": {"id": "prj_1", "name": "默认项目"},
            "base_url": base_url,
        },
    }, 0


def _loopback_created():
    created = _created()
    created["data"]["verification_uri"] = "http://127.0.0.1:5173/authorize?request_id=req-1"
    return created


def test_a_test_deployment_may_return_its_own_api_address():
    def created_on(host):
        created = _created()
        created["data"]["verification_uri"] = f"https://{host}/authorize?request_id=req-1"
        return created

    def post(method, url, body):
        return created_on("sit.somark.ai") if method == "POST" else _approved_with("https://sit.somark.ai/api/v1")

    draft = run_browser_login(
        origin="https://sit.somark.ai",
        client_id="somark-cli-py",
        open_browser=False,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert draft.base_url == "https://sit.somark.ai/api/v1"

    # 其他主机，或同一主机换了协议，都不行
    for other in ("https://evil.example/api/v1", "http://sit.somark.ai/api/v1"):
        def elsewhere(method, url, body, other=other):
            return created_on("sit.somark.ai") if method == "POST" else _approved_with(other)

        try:
            run_browser_login(
                origin="https://sit.somark.ai",
                client_id="somark-cli-py",
                open_browser=False,
                post=elsewhere,
                sleep=lambda _seconds: None,
            )
        except BrowserAuthError as exc:
            assert "授权服务返回异常" in str(exc)
        else:
            raise AssertionError(f"expected BrowserAuthError for {other}")


def test_loopback_base_url_is_accepted_only_with_loopback_origin():
    def post(method, url, body):
        return _loopback_created() if method == "POST" else _approved_with("http://127.0.0.1:4869/api/v1")

    draft = run_browser_login(
        origin="http://127.0.0.1:4869",
        client_id="somark-cli",
        open_browser=False,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert draft.base_url == "http://127.0.0.1:4869/api/v1"


def test_loopback_base_url_is_rejected_from_official_origin():
    def post(method, url, body):
        return _created() if method == "POST" else _approved_with("http://127.0.0.1:4869/api/v1")

    try:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        assert "授权服务返回异常" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def test_refresh_and_revoke_origin_follow_auth_origin_override(monkeypatch):
    from somark.cli._session_http import origin_for_site

    assert origin_for_site("cn") == "https://somark.cn"
    monkeypatch.setenv("SOMARK_AUTH_ORIGIN", "http://127.0.0.1:4869")
    assert origin_for_site("cn") == "http://127.0.0.1:4869"
    assert origin_for_site("global") == "http://127.0.0.1:4869"


def _approved_flat_without_status():
    return 200, {
        "code": 0,
        "data": {
            "token_type": "Bearer",
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_in": 900,
            "session_expires_at": "2026-12-31T00:00:00Z",
            "session_id": 41,
            "account_label": "admin@somark.local",
            "project_id": "prj_1",
            "project_name": "hello world",
            "base_url": "http://127.0.0.1:4869/api/v1",
        },
    }, 0


def test_backend_flat_project_without_status_is_accepted_on_loopback():
    def post(method, url, body):
        return _loopback_created() if method == "POST" else _approved_flat_without_status()

    draft = run_browser_login(
        origin="http://127.0.0.1:4869",
        client_id="somark-cli",
        open_browser=False,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert draft.project_id == "prj_1"
    assert draft.project_name == "hello world"
    assert draft.account_label == "admin@somark.local"


def test_unexpected_shape_error_lists_field_names_without_values():
    def post(method, url, body):
        if method == "POST":
            return _loopback_created()
        return 200, {"code": 0, "data": {"status": "weird", "access_token": "SECRET-TOKEN-VALUE"}}, 0

    try:
        run_browser_login(
            origin="http://127.0.0.1:4869",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    except BrowserAuthError as exc:
        message = str(exc)
        assert "access_token" in message and "status" in message
        assert "SECRET-TOKEN-VALUE" not in message
    else:
        raise AssertionError("expected BrowserAuthError")


def test_denied_in_browser_stops_polling_with_a_clear_message():
    polls = {"n": 0}

    def post(method, url, body):
        if method == "POST":
            return _created()
        polls["n"] += 1
        return 403, {"code": 403, "message": "授权已拒绝", "data": {"reason": "access_denied"}}, 0

    with pytest.raises(BrowserAuthError, match="授权已取消"):
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    assert polls["n"] == 1


def test_official_origin_requires_status_approved():
    def post(method, url, body):
        if method == "POST":
            return _created()
        return 200, {
            "code": 0,
            "data": {
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "session_id": 41,
                "project_id": "prj_1",
                "project_name": "默认项目",
                "base_url": "https://somark.cn/api/v1",
            },
        }, 0

    with pytest.raises(BrowserAuthError) as caught:
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            post=post,
            sleep=lambda _seconds: None,
        )
    assert "授权服务返回异常" in str(caught.value)
    assert "refresh-1" not in str(caught.value)


def test_official_origin_accepts_status_approved_with_nested_project():
    def post(method, url, body):
        if method == "POST":
            return _created()
        return _approved_with("https://somark.cn/api/v1")

    draft = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-cli",
        open_browser=False,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert draft.base_url == "https://somark.cn/api/v1"


DEVICE_ID = "0123456789abcdef0123456789abcdef"


def test_device_id_is_sent_with_the_request():
    seen = []

    def post(method, url, body):
        if method == "POST":
            seen.append(body)
            return _created()
        return _approved_with("https://somark.cn/api/v1")

    run_browser_login(
        origin="https://somark.cn",
        client_id="somark-cli",
        open_browser=False,
        device_label="LAPTOP",
        device_id=DEVICE_ID,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert seen == [
        {"client_id": "somark-cli", "authorization_mode": "project", "device_label": "LAPTOP", "device_id": DEVICE_ID}
    ]


def test_a_backend_without_device_id_gets_the_request_again_without_it():
    from somark.cli._browser_auth import RequestRejected

    seen = []

    def post(method, url, body):
        if method == "POST":
            seen.append(dict(body))
            if "device_id" in body:
                raise RequestRejected("HTTP 400", 400)
            return _created()
        return _approved_with("https://somark.cn/api/v1")

    draft = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-cli",
        open_browser=False,
        device_label="LAPTOP",
        device_id=DEVICE_ID,
        post=post,
        sleep=lambda _seconds: None,
    )
    assert draft.session_id == 41
    assert [("device_id" in body) for body in seen] == [True, False]


def test_other_request_failures_are_not_retried():
    from somark.cli._browser_auth import RequestRejected

    seen = []

    def post(method, url, body):
        seen.append(body)
        raise RequestRejected("HTTP 403", 403)

    with pytest.raises(BrowserAuthError):
        run_browser_login(
            origin="https://somark.cn",
            client_id="somark-cli",
            open_browser=False,
            device_id=DEVICE_ID,
            post=post,
            sleep=lambda _seconds: None,
        )
    assert len(seen) == 1

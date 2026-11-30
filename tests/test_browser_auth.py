"""Browser authorization polling. No network."""

import httpx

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
            assert body == {"client_id": "somark-workbuddy-cli"}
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
            "data": {"status": "approved", "api_key": "sk-live", "base_url": "https://somark.cn/api/v1/"},
        }, 0

    slept = []
    saved = run_browser_login(
        origin="https://somark.cn",
        client_id="somark-workbuddy-cli",
        open_browser=False,
        post=post,
        sleep=slept.append,
    )
    assert saved == {"api_key": "sk-live", "base_url": "https://somark.cn/api/v1"}
    assert "device_code" not in saved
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
        assert "没有保存密钥" in str(exc)
    else:
        raise AssertionError("expected BrowserAuthError")


def _approved():
    return 200, {
        "code": 0,
        "data": {"status": "approved", "api_key": "sk-live", "base_url": "https://somark.cn/api/v1"},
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
    assert saved["api_key"] == "sk-live"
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
    assert saved["api_key"] == "sk-live"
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
        assert str(exc) == "授权已过期，没有保存密钥"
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
        try:
            run_browser_login(
                origin="https://somark.cn",
                client_id="somark-cli",
                open_browser=False,
                post=post,
                sleep=slept.append,
            )
        except BrowserAuthError as exc:
            assert str(exc) == "授权未完成，没有保存密钥"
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
                "api_key": "sk-live",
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

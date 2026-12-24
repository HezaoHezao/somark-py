"""应用授权会话下的 CLI 命令：解析只带 Bearer、续期、用量、登出、登录的失败路径。无网络。"""

import json
import re
import time
from unittest.mock import patch

import httpx
import pytest
from typer.testing import CliRunner

import somark._config as cfgmod
from somark._config import save_config
from somark.cli._browser_auth import BrowserAuthError
from somark.cli._session import SessionStore
from tests.test_cli_boundaries import _draft
from tests.test_session_store import _session

runner = CliRunner()

PARSE_OK = {
    "code": 0,
    "data": {
        "task_id": "t1",
        "metadata": {"page_num": 1},
        "result": {"outputs": {"markdown": "ok"}},
    },
}
INVALID_TOKEN = {"code": 401, "message": "访问令牌无效", "data": {"reason": "invalid_token"}}


def _app():
    from somark.cli.main import app

    return app


def _pdf(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    return path


def _save_session(**overrides):
    values = dict(
        client_id="somark-cli-py",
        access_token="access-1",
        refresh_token="refresh-1",
        access_expires_at=time.time() + 3600,
        configured_at=time.time() + 1000,
    )
    values.update(overrides)
    session = _session(**values)
    SessionStore().save(session)
    save_config(session_site=session.site, session_client_id=session.client_id)
    return session


def _serve(monkeypatch, handler):
    real_client = httpx.Client

    def fake_client(*args, **kwargs):
        return real_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "Client", fake_client)


def test_parse_with_session_sends_only_bearer_and_an_idempotency_key(monkeypatch, tmp_path):
    _save_session()
    monkeypatch.setenv("SOMARK_API_KEY", "sk-older-key-0000")  # 本机另有 Key，但配置更早
    seen = []

    def handler(request: httpx.Request):
        seen.append(
            (request.headers.get("authorization"), request.content, request.headers.get("idempotency-key"))
        )
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert len(seen) == 1
    auth, body, idem = seen[0]
    assert auth == "Bearer access-1"
    assert b"api_key" not in body and b"sk-older-key-0000" not in body
    assert re.fullmatch(r"[A-Za-z0-9_-]{16,64}", idem or "")
    assert "配置时间较早，未使用" in result.stderr
    # 结果写到 stdout 时，提示不能混进去
    assert "配置时间较早，未使用" not in result.stdout
    assert "使用应用授权" not in result.stdout


def test_parse_refreshes_on_invalid_token_and_resends_with_the_same_key(monkeypatch, tmp_path):
    _save_session()
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("authorization"), request.headers.get("idempotency-key")))
        if len(seen) == 1:
            return httpx.Response(401, json=INVALID_TOKEN)
        return httpx.Response(200, json=PARSE_OK)

    refreshed = []

    def fake_post(url, body):
        refreshed.append((url, body["refresh_token"]))
        return 200, {"code": 0, "data": {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 900}}

    _serve(monkeypatch, handler)
    monkeypatch.setattr("somark.cli._session_http._default_post", fake_post)
    result = runner.invoke(_app(), ["parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert [item[0] for item in seen] == ["Bearer access-1", "Bearer access-2"]
    assert seen[0][1] == seen[1][1]
    assert refreshed == [("https://somark.cn/api/v2/integration_auth/refresh", "refresh-1")]
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-2"


def test_parse_tells_the_user_to_login_again_when_refresh_is_rejected(monkeypatch, tmp_path):
    _save_session()

    def handler(request: httpx.Request):
        return httpx.Response(401, json=INVALID_TOKEN)

    _serve(monkeypatch, handler)
    monkeypatch.setattr("somark.cli._session_http._default_post", lambda url, body: (401, {"code": 401}))
    result = runner.invoke(_app(), ["parse", str(_pdf(tmp_path))])
    assert result.exit_code == 2  # 鉴权类错误，与缺少/无效 API Key 一致
    assert "somark login" in result.output


USAGE_OK = {
    "code": 0,
    "data": {
        "remaining_paid_pages": 1234,
        "remaining_free_pages_today": 50,
        "remaining_free_pages_this_month": 800,
        "daily_free_limit": 100,
        "monthly_free_limit": 1000,
        "dashboard_url": "https://somark.cn/workbench",
    },
}


def test_usage_with_session_sends_only_bearer_and_says_it_is_account_wide(monkeypatch):
    _save_session()
    monkeypatch.setenv("SOMARK_API_KEY", "sk-older-key-0000")  # 本机另有 Key，但配置更早
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=USAGE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["usage", "--format", "text"])
    assert result.exit_code == 0, result.output
    assert len(seen) == 1
    url, auth, body = seen[0]
    assert url == "https://somark.cn/api/v1/usage"
    assert auth == "Bearer access-1"
    # 后端两种凭证同时出现会回 400 multiple_credentials，所以表单里不能再带 Key
    assert b"api_key" not in body and b"sk-older-key-0000" not in body
    assert "1,234" in result.stdout
    assert "整个账户的余额" in result.stdout


def test_usage_with_filters_lists_projects_and_keeps_the_balance_account_wide(monkeypatch):
    _save_session()
    monkeypatch.setenv("SOMARK_API_KEY", "sk-older-key-0000")
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), request.headers.get("authorization"), request.content))
        return httpx.Response(200, json={
            "code": 0,
            "data": {
                **USAGE_OK["data"],
                "usage": {
                    "range": {"start_date": None, "end_date": "2026-12-10"},
                    "consumed_total_pages": 163,
                    "projects": [
                        {"project_id": "prj_60", "project_name": "合同解析", "consumed_pages": 63},
                        {"project_id": None, "project_name": None, "consumed_pages": 100},
                    ],
                },
            },
        })

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), [
        "usage",
        "--project-id", "prj_60",
        "--start-date", "2026-11-11",
        "--end-date", "2026-12-10",
        "--format", "text",
    ])
    assert result.exit_code == 0, result.output
    url, auth, body = seen[0]
    assert url == "https://somark.cn/api/v1/usage"
    assert auth == "Bearer access-1"
    assert b"api_key" not in body
    assert b"project_id=prj_60" in body
    assert b"start_date=2026-11-11" in body
    assert "1,234" in result.stdout
    assert "整个账户的余额" in result.stdout
    assert "全部历史" in result.stdout
    assert "合同解析" in result.stdout
    assert "已删除或未归属" in result.stdout
    assert "不影响上面的剩余页数" in result.stdout


def test_usage_rejects_a_backwards_range_before_sending(monkeypatch):
    seen = []
    _serve(monkeypatch, lambda request: seen.append(request) or httpx.Response(200, json={"code": 0, "data": {}}))
    result = runner.invoke(_app(), ["usage", "--start-date", "2026-12-10", "--end-date", "2026-11-11"])
    assert result.exit_code == 3
    assert seen == []
    assert "开始日期不能晚于结束日期" in result.output


def test_usage_table_also_says_it_is_account_wide(monkeypatch):
    _save_session()
    _serve(monkeypatch, lambda request: httpx.Response(200, json=USAGE_OK))
    result = runner.invoke(_app(), ["usage"])
    assert result.exit_code == 0, result.output
    assert "整个账户的余额" in result.stdout


def test_usage_json_stays_machine_readable(monkeypatch):
    _save_session()
    _serve(monkeypatch, lambda request: httpx.Response(200, json=USAGE_OK))
    result = runner.invoke(_app(), ["usage", "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["remaining_paid_pages"] == 1234


def test_usage_option_key_wins_over_a_newer_session(monkeypatch):
    _save_session()  # 会话的配置时间比 Key 晚，但命令行显式给了 Key
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=USAGE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["--api-key", "sk-option-key-0000", "usage"])
    assert result.exit_code == 0, result.output
    assert len(seen) == 1
    auth, body = seen[0]
    assert auth is None
    assert b"api_key=sk-option-key-0000" in body


def test_usage_refreshes_on_invalid_token_once_and_resends(monkeypatch):
    _save_session()
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("authorization"))
        if len(seen) == 1:
            return httpx.Response(401, json=INVALID_TOKEN)
        return httpx.Response(200, json=USAGE_OK)

    refreshed = []

    def fake_post(url, body):
        refreshed.append((url, body["refresh_token"]))
        return 200, {"code": 0, "data": {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 900}}

    _serve(monkeypatch, handler)
    monkeypatch.setattr("somark.cli._session_http._default_post", fake_post)
    result = runner.invoke(_app(), ["usage", "--format", "text"])
    assert result.exit_code == 0, result.output
    assert seen == ["Bearer access-1", "Bearer access-2"]
    assert refreshed == [("https://somark.cn/api/v2/integration_auth/refresh", "refresh-1")]
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-2"
    assert "1,234" in result.stdout


def test_usage_without_any_credential_still_fails_before_sending(monkeypatch):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json=USAGE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["usage"])
    assert result.exit_code == 2
    assert seen == []
    assert "API" in result.output


def test_usage_reports_a_broken_credential_store_without_a_traceback(monkeypatch):
    from somark.cli._session import SessionStoreError

    _save_session(access_expires_at=time.time() + 5)  # 发请求前要先续期，续期后写回凭据库
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json=USAGE_OK)

    def broken_save(self, session):
        raise SessionStoreError("系统凭据库不可用")

    _serve(monkeypatch, handler)
    monkeypatch.setattr(
        "somark.cli._session_http._default_post",
        lambda url, body: (200, {"code": 0, "data": {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 900}}),
    )
    monkeypatch.setattr(SessionStore, "save", broken_save)
    result = runner.invoke(_app(), ["usage"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "系统凭据库不可用" in result.output
    assert seen == []


def test_logout_revokes_the_session_then_clears_local_state():
    _save_session()
    sent = []

    def fake_revoke(url, body):
        sent.append((url, body))
        return 200, {"code": 0, "data": {}}

    with patch("somark.cli.cmd_auth._revoke_post", fake_revoke):
        result = runner.invoke(_app(), ["logout"])
    assert result.exit_code == 0, result.output
    assert sent == [
        (
            "https://somark.cn/api/v2/integration_auth/revoke",
            {"client_id": "somark-cli-py", "refresh_token": "refresh-1"},
        )
    ]
    assert SessionStore().load("cn", "somark-cli-py") is None
    assert "session_site" not in cfgmod.CONFIG_FILE.read_text(encoding="utf-8")
    assert "无法确认服务端是否已撤销授权" not in result.output


def test_logout_still_clears_local_state_when_revoke_is_not_confirmed():
    _save_session()
    with patch("somark.cli.cmd_auth._revoke_post", lambda url, body: (0, {})):
        result = runner.invoke(_app(), ["logout"])
    assert result.exit_code == 0, result.output
    assert "无法确认服务端是否已撤销授权" in result.output
    assert SessionStore().load("cn", "somark-cli-py") is None


def test_login_replaces_and_revokes_the_previous_session():
    _save_session(refresh_token="old-refresh", session_id=40)
    revoked = []

    def fake_revoke(url, body):
        revoked.append(body["refresh_token"])
        return 200, {"code": 0, "data": {}}

    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()), patch(
        "somark.cli.cmd_login._revoke_post", fake_revoke
    ):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 0, result.output
    assert revoked == ["old-refresh"]
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-1"


def test_login_tells_the_user_when_the_old_session_could_not_be_revoked():
    _save_session(refresh_token="old-refresh", session_id=40)
    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()), patch(
        "somark.cli.cmd_login._revoke_post", lambda url, body: (0, {})
    ):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 0, result.output
    assert "无法确认原应用授权是否已撤销" in result.output
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-1"


def test_login_does_not_switch_when_saving_to_the_credential_store_fails():
    _save_session(refresh_token="old-refresh")
    before = cfgmod.CONFIG_FILE.read_text(encoding="utf-8")
    real_save = SessionStore.save

    def failing_save(self, session):
        if session.refresh_token == "refresh-1":
            raise OSError("keyring locked")
        return real_save(self, session)

    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()), patch.object(
        SessionStore, "save", failing_save
    ), patch("somark.cli.cmd_login._revoke_post", lambda url, body: pytest.fail("must not revoke the old one")):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 1
    assert "未能保存到系统凭据库" in result.output
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "old-refresh"
    assert cfgmod.CONFIG_FILE.read_text(encoding="utf-8") == before


def test_login_on_the_same_device_does_not_revoke_the_overwritten_session():
    # 后端认出同一台设备，原地覆盖：session_id 不变，旧令牌已经作废，不用再撤销
    _save_session(refresh_token="old-refresh", session_id=41)
    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()), patch(
        "somark.cli.cmd_login._revoke_post", lambda url, body: pytest.fail("must not revoke the same session")
    ):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 0, result.output
    assert "未能在服务端撤销" not in result.output
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-1"


def test_login_after_an_upgrade_replaces_the_session_saved_under_the_old_client_id():
    # 2026-12-14 之前的版本用 somark-cli 保存会话
    _save_session(client_id="somark-cli", refresh_token="old-refresh", session_id=40)
    revoked = []

    def fake_revoke(url, body):
        revoked.append((body["client_id"], body["refresh_token"]))
        return 200, {"code": 0, "data": {}}

    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()) as started, patch(
        "somark.cli.cmd_login._revoke_post", fake_revoke
    ):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 0, result.output
    assert started.call_args.kwargs["client_id"] == "somark-cli-py"
    assert revoked == [("somark-cli", "old-refresh")]
    assert SessionStore().load("cn", "somark-cli") is None
    assert SessionStore().load("cn", "somark-cli-py").refresh_token == "refresh-1"
    assert 'session_client_id = "somark-cli-py"' in cfgmod.CONFIG_FILE.read_text(encoding="utf-8")


def test_importing_an_api_key_revokes_the_session_first():
    _save_session()
    sent = []

    def fake_revoke(url, body):
        sent.append(body["refresh_token"])
        return 200, {"code": 0, "data": {"status": "revoked"}}

    with patch("somark.cli.cmd_auth._revoke_post", fake_revoke):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--api-key", "sk-new"])
    assert result.exit_code == 0, result.output
    assert sent == ["refresh-1"]
    assert "已撤销本机的应用授权" in result.output
    assert SessionStore().load("cn", "somark-cli-py") is None
    saved = cfgmod.CONFIG_FILE.read_text(encoding="utf-8")
    assert 'api_key = "sk-new"' in saved
    assert "session_site" not in saved


def test_an_invalid_api_key_leaves_the_session_alone():
    _save_session()
    with patch("somark.cli.cmd_auth._revoke_post", lambda url, body: pytest.fail("must not revoke")):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--api-key", "not-a-key"])
    assert result.exit_code == 1
    assert SessionStore().load("cn", "somark-cli-py") is not None


def test_login_saves_a_local_device_id_and_passes_it_on():
    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()) as started:
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 0, result.output
    device_id = started.call_args.kwargs["device_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", device_id)
    assert f'device_id = "{device_id}"' in cfgmod.CONFIG_FILE.read_text(encoding="utf-8")

    # 第二次登录沿用同一个编号
    with patch("somark.cli.cmd_login.run_browser_login", return_value=_draft()) as again:
        runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert again.call_args.kwargs["device_id"] == device_id


def test_failed_login_leaves_no_device_id_behind():
    with patch("somark.cli.cmd_login.run_browser_login", side_effect=BrowserAuthError("nope")):
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 1
    assert not cfgmod.CONFIG_FILE.exists()


def test_status_with_both_credentials_shows_which_is_used_and_when():
    _save_session()  # 会话更新（配置时间在未来）
    with patch.dict("os.environ", {"SOMARK_API_KEY": "sk-abcdefghijkl"}):
        result = runner.invoke(_app(), ["auth", "status"])
        as_json = runner.invoke(_app(), ["auth", "status", "--output", "json"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert "当前请求使用：应用授权" in lines
    assert any(line.startswith("应用授权：项目 默认项目（prj_123），配置于") and line.endswith("使用中") for line in lines)
    key_line = next(line for line in lines if line.startswith("API Key："))
    assert "sk-a...ijkl" in key_line and "来自环境变量" in key_line and key_line.endswith("未使用")
    assert "sk-abcdefghijkl" not in result.output

    payload = json.loads(as_json.stdout.strip())
    assert payload["credential"] == "session"
    assert payload["api_key_masked"] == "sk-a...ijkl"
    assert payload["api_key_source"] == "env"
    assert payload["session_configured_at"] > payload["api_key_configured_at"]
    assert "sk-abcdefghijkl" not in as_json.stdout


def test_status_flips_to_the_api_key_when_it_is_configured_later():
    _save_session(configured_at=10.0)
    with patch.dict("os.environ", {"SOMARK_API_KEY": "sk-abcdefghijkl"}):
        result = runner.invoke(_app(), ["auth", "status"])
    lines = result.output.splitlines()
    assert "当前请求使用：API Key" in lines
    assert next(line for line in lines if line.startswith("应用授权：")).endswith("未使用")
    assert next(line for line in lines if line.startswith("API Key：")).endswith("使用中")


def test_status_with_only_a_session_prints_only_that_one(monkeypatch):
    _save_session()
    result = runner.invoke(_app(), ["auth", "status"])
    assert result.exit_code == 0, result.output
    assert "API Key" not in result.output
    assert "当前请求使用" not in result.output
    assert "应用授权：项目 默认项目（prj_123）" in result.output


def test_switching_to_oxr_and_back_requires_a_new_login(monkeypatch):
    monkeypatch.delenv("SOMARK_API_KEY", raising=False)
    _save_session()
    assert runner.invoke(_app(), ["use", "oxr"]).exit_code == 0

    switched = runner.invoke(_app(), ["use", "api"])
    assert switched.exit_code == 1, switched.output
    assert "somark login" in switched.output
    assert "active_mode=api" in runner.invoke(_app(), ["use"]).output


def test_status_is_english_in_a_foreign_locale(monkeypatch):
    monkeypatch.setenv("SOMARK_LANG", "en")
    _save_session()
    monkeypatch.setenv("SOMARK_API_KEY", "sk-abcdefghijkl")
    result = runner.invoke(_app(), ["auth", "status"])
    assert "This command will use: application authorization" in result.output
    assert "Application authorization: project 默认项目 (prj_123)" in result.output
    assert "from environment, unused" in result.output


def _break_keyring(monkeypatch):
    from tests.test_session_store import BrokenKeyring

    monkeypatch.setattr("somark.cli._session._open_keyring", lambda: BrokenKeyring())


def test_parse_with_an_api_key_still_works_when_the_keyring_is_locked(monkeypatch, tmp_path):
    """登录过（config 里有 session_site），之后凭据库被锁：用 Key 的命令不能跟着崩。"""
    _save_session()
    _break_keyring(monkeypatch)
    monkeypatch.setenv("SOMARK_API_KEY", "sk-env-key-123456")
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert seen[0][0] is None
    assert b"sk-env-key-123456" in seen[0][1]


def test_login_with_a_locked_keyring_fails_cleanly(monkeypatch):
    _break_keyring(monkeypatch)
    with patch("somark.cli.cmd_login.run_browser_login") as started:
        result = runner.invoke(_app(), ["login", "--region", "cn", "--no-open"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "somark login --api-key" in result.output
    started.assert_not_called()


def test_logout_reports_a_local_delete_failure_without_crashing(monkeypatch):
    _save_session()
    from tests.test_session_store import MemoryKeyring

    class NoDelete(MemoryKeyring):
        def delete_password(self, service, user):
            from keyring.errors import KeyringLocked

            raise KeyringLocked("locked")

    backend = NoDelete()
    SessionStore(backend).save(_session(client_id="somark-cli-py", access_token="access-1", refresh_token="refresh-1"))
    monkeypatch.setattr("somark.cli._session._open_keyring", lambda: backend)
    with patch("somark.cli.cmd_auth._revoke_post", return_value=(200, {"code": 0, "data": {"status": "revoked"}})):
        result = runner.invoke(_app(), ["auth", "logout"])
    assert result.exit_code == 0, result.output
    assert "无法删除系统凭据库中的登录记录" in result.output
    assert "无法确认服务端是否已撤销授权" not in result.output
    assert cfgmod.get_config_value("session_site") in (None, "")


def test_base_url_to_another_host_never_receives_the_bearer_token(monkeypatch, tmp_path):
    _save_session()
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.headers.get("authorization")))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["--base-url", "https://evil.example/api/v1", "parse", str(_pdf(tmp_path))])
    assert all(auth is None for _host, auth in seen)
    assert "access-1" not in result.stdout
    assert "https://somark.cn/api/v1" in result.stderr


def test_base_url_to_another_host_follows_the_same_key_rules_as_without_a_session(monkeypatch, tmp_path):
    """会话被跳过后，凭证规则与没有会话时一致：没配地址的 Key 和 0.1.0 一样跟着 --base-url 走。"""
    _save_session()
    monkeypatch.setenv("SOMARK_API_KEY", "sk-older-key-0000")
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["--base-url", "https://other.example/api/v1", "parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    host, auth, body = seen[0]
    assert host == "other.example"
    assert auth is None
    assert b"sk-older-key-0000" in body


def test_a_key_configured_with_the_official_address_does_not_follow_base_url_elsewhere(monkeypatch, tmp_path):
    save_config(base_url="https://somark.cn/api/v1", api_key="sk-official-key-0000")
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["--base-url", "https://other.example/api/v1", "parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    host, auth, body = seen[0]
    assert host == "other.example"
    assert auth is None
    assert b"sk-official-key-0000" not in body


def test_base_url_on_the_same_origin_keeps_using_the_session(monkeypatch, tmp_path):
    _save_session()
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["--base-url", "https://somark.cn/api/v2", "parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert seen == [("https://somark.cn/api/v2/parse/sync", "Bearer access-1")]


def test_naive_session_expiry_from_the_backend_is_read_as_utc():
    """后端 token_pair 的 session_expires_at 是不带时区的 UTC；不能按本机时区理解。"""
    from datetime import datetime, timezone

    from somark.cli.cmd_login import _epoch

    expected = datetime(2027, 1, 6, 10, 0, 0, 123456, tzinfo=timezone.utc).timestamp()
    assert _epoch("2027-01-06T10:00:00.123456") == expected
    assert _epoch("2027-01-06T10:00:00.123456Z") == expected
    assert _epoch("2027-01-06T18:00:00.123456+08:00") == expected


def test_unreadable_session_expiry_does_not_break_a_finished_login():
    from somark.cli.cmd_login import _epoch

    now = time.time()
    value = _epoch("not-a-date")
    assert now + 29 * 24 * 3600 < value < now + 31 * 24 * 3600


def test_session_past_its_30_day_limit_counts_as_logged_out():
    _save_session(session_expires_at=time.time() - 60)
    result = runner.invoke(_app(), ["auth", "status", "--output", "json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert payload["logged_in"] is False
    assert payload["credential"] == "none"


def test_expired_session_falls_back_to_the_api_key_for_parse(monkeypatch, tmp_path):
    _save_session(session_expires_at=time.time() - 60)
    monkeypatch.setenv("SOMARK_API_KEY", "sk-env-key-123456")
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.url.path, request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=PARSE_OK)

    _serve(monkeypatch, handler)
    result = runner.invoke(_app(), ["parse", str(_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert [path for path, _a, _b in seen] == ["/api/v1/parse/sync"]  # 没有先去请求一次注定失败的刷新
    assert seen[0][1] is None and b"sk-env-key-123456" in seen[0][2]

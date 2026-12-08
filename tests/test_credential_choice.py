from somark.cli._credential_choice import choose_credential
from somark.cli._session import Session


def _session(configured_at):
    return Session(
        site="cn",
        client_id="somark-cli",
        session_id=1,
        account_label="a",
        project_id="prj_1",
        project_name="默认项目",
        base_url="https://somark.cn/api/v1",
        access_token="a",
        refresh_token="r",
        access_expires_at=100,
        session_expires_at=200,
        configured_at=configured_at,
    )


def test_command_key_wins_this_call_only():
    choice = choose_credential(_session(50), "sk-old", 50, 10, "sk-now")
    assert choice.kind == "api_key"
    assert choice.api_key == "sk-now"


def test_newer_login_beats_an_older_key():
    choice = choose_credential(_session(50), "sk-old", 50, 10, None)
    assert choice.kind == "session"


def test_newer_key_beats_an_older_login():
    choice = choose_credential(_session(10), "sk-new", 10, 50, None)
    assert choice.kind == "api_key"
    assert choice.api_key == "sk-new"


def test_equal_time_keeps_the_session():
    choice = choose_credential(_session(10), "sk-old", 10, 10, None)
    assert choice.kind == "session"


def test_only_one_credential_is_used():
    assert choose_credential(None, "sk-only", None, 1, None).kind == "api_key"
    assert choose_credential(_session(1), None, 1, None, None).kind == "session"
    assert choose_credential(None, None, None, None, None).kind == "none"

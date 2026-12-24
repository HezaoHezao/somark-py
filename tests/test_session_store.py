import json

from somark.cli._session import Session, SessionStore, SessionStoreError, note_seen_api_key


class MemoryKeyring:
    def __init__(self):
        self.data = {}

    def get_password(self, service, user):
        return self.data.get((service, user))

    def set_password(self, service, user, password):
        self.data[(service, user)] = password

    def delete_password(self, service, user):
        self.data.pop((service, user), None)


def _session(**overrides):
    values = dict(
        site="cn",
        client_id="somark-cli",
        session_id=41,
        account_label="user@example.com",
        project_id="prj_123",
        project_name="默认项目",
        base_url="https://somark.cn/api/v1",
        access_token="a",
        refresh_token="r",
        access_expires_at=1_000_000_000.0,
        session_expires_at=4_102_444_800.0,  # 2100-01-01，测试里的会话默认未到期
        configured_at=10.0,
    )
    values.update(overrides)
    return Session(**values)


def test_save_roundtrip_uses_injected_backend():
    store = SessionStore(MemoryKeyring())
    store.save(_session(access_token="a", refresh_token="r"))
    loaded = store.load("cn", "somark-cli")
    assert loaded.access_token == "a"
    assert loaded.refresh_token == "r"


def test_login_saved_as_ai_by_an_earlier_version_still_loads():
    backend = MemoryKeyring()
    store = SessionStore(backend)
    raw = json.loads(_session().dump())
    raw.update(site="ai", base_url="https://somark.ai/api/v1")
    backend.set_password("somark-cli", "ai:somark-cli", json.dumps(raw))
    loaded = store.load("global", "somark-cli")
    assert loaded is not None and loaded.site == "global"
    store.save(loaded)
    assert json.loads(backend.get_password("somark-cli", "ai:somark-cli"))["site"] == "ai"
    store.delete("global", "somark-cli")
    assert backend.data == {}


def test_missing_backend_raises():
    try:
        SessionStore(backend=None)
    except SessionStoreError as exc:
        assert "系统凭据库不可用" in str(exc)
    else:
        raise AssertionError("expected SessionStoreError")


def test_broken_record_is_deleted():
    backend = MemoryKeyring()
    backend.set_password("somark-cli", "cn:somark-cli", "{}")
    store = SessionStore(backend)
    assert store.load("cn", "somark-cli") is None
    assert backend.get_password("somark-cli", "cn:somark-cli") is None


def test_seen_api_key_time_changes_only_when_the_value_changes():
    state = {}

    def read(key):
        return state.get(key)

    def write(key, value):
        state[key] = value

    first = note_seen_api_key("env", "sk-one", 10, read, write)
    again = note_seen_api_key("env", "sk-one", 20, read, write)
    changed = note_seen_api_key("env", "sk-two", 30, read, write)
    assert first == again == 10
    assert changed == 30
    assert "sk-one" not in state.values()


class BrokenKeyring:
    """模拟凭据库被锁或没有后端：每个操作都抛 keyring 自己的异常。"""

    def get_password(self, service, user):
        from keyring.errors import KeyringLocked

        raise KeyringLocked("locked")

    def set_password(self, service, user, password):
        from keyring.errors import NoKeyringError

        raise NoKeyringError("no backend")

    def delete_password(self, service, user):
        from keyring.errors import KeyringLocked

        raise KeyringLocked("locked")


def test_fail_null_and_empty_chainer_backends_count_as_unavailable(monkeypatch):
    from keyring.backends import chainer, fail, null

    from somark.cli._session import _usable

    assert _usable(fail.Keyring()) is False
    assert _usable(null.Keyring()) is False
    monkeypatch.setattr(chainer.ChainerBackend, "backends", [])
    assert _usable(chainer.ChainerBackend()) is False
    assert _usable(MemoryKeyring()) is True


def test_keyring_errors_become_session_store_errors():
    store = SessionStore(BrokenKeyring())
    for call in (
        lambda: store.load("cn", "somark-cli"),
        lambda: store.save(_session()),
        lambda: store.delete("cn", "somark-cli"),
    ):
        try:
            call()
        except SessionStoreError as exc:
            assert "系统凭据库不可用" in str(exc)
        else:
            raise AssertionError("expected SessionStoreError")


def test_deleting_a_missing_entry_is_not_an_error():
    from keyring.errors import PasswordDeleteError

    class Missing(MemoryKeyring):
        def delete_password(self, service, user):
            raise PasswordDeleteError("not found")

    SessionStore(Missing()).delete("cn", "somark-cli")


# Windows 凭据管理器单条上限：2560 字节 UTF-16，即 1280 个字符；留出余量按 1200 算
_WINDOWS_CREDENTIAL_CHARS = 1200


def _realistic_jwt() -> str:
    """和后端 issue_access_token 同样的声明，长度接近真实访问令牌。"""
    import base64
    import json

    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()

    claims = {
        "sub": "1234567",
        "aud": "somark-integration",
        "sid": 987654,
        "project_id": "prj_abcdefghijklmnop",
        "client_id": "somark-workbuddy-cli",
        "site": "cn",
        "jti": "0123456789abcdef",
        "iat": 1765000000,
        "exp": 1765000900,
    }
    return part({"alg": "HS256", "typ": "JWT"}) + "." + part(claims) + "." + "s" * 43


def test_dump_keeps_chinese_and_fits_the_windows_credential_limit():
    session = _session(
        client_id="somark-workbuddy-cli",
        project_name="财务部" * 30,  # 90 个汉字的项目名
        account_label="a.very.long.email.address@company-example.com",
        access_token=_realistic_jwt(),
        refresh_token="r" * 43,
    )
    raw = session.dump()
    assert "财务部" in raw and "\\u" not in raw
    assert len(raw) <= _WINDOWS_CREDENTIAL_CHARS
    assert Session.load_json(raw).project_name == "财务部" * 30


def test_records_written_with_escaped_unicode_still_load():
    import json
    from dataclasses import asdict

    old_format = json.dumps(asdict(_session(project_name="默认项目")), separators=(",", ":"))
    assert "\\u" in old_format
    assert Session.load_json(old_format).project_name == "默认项目"

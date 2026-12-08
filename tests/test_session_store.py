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
        session_expires_at=1_000_000_100.0,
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

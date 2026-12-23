import pytest
from unittest.mock import MagicMock


@pytest.fixture(autouse=True)
def _pin_cli_language(monkeypatch):
    """CLI 提示语言默认跟本机走；测试固定为中文，避免随开发机环境变化。"""
    monkeypatch.setenv("SOMARK_LANG", "zh")


_USER_STATE_ENV = (
    "SOMARK_API_KEY",
    "SOMARK_BASE_URL",
    "SOMARK_API_BASE_URL",
    "SOMARK_PRIVATE_BASE_URL",
    "SOMARK_PRIVATE_API_KEY",
    "SOMARK_AUTH_ORIGIN",
    "SOMARK_DEVICE_LABEL",
)


@pytest.fixture(autouse=True)
def _isolate_user_state(monkeypatch, tmp_path):
    """不读开发机上真实的 ~/.somark 配置、环境变量和系统凭据库。

    本机登录过之后，真实会话会让依赖“未登录”的用例失败，所以默认全部隔离。
    需要自己指定配置目录的用例（如 isolated）会在这之后再覆盖。
    """
    from tests.test_session_store import MemoryKeyring

    home = tmp_path / "_user-state"
    home.mkdir()
    memory = MemoryKeyring()
    monkeypatch.setattr("somark._config.CONFIG_DIR", home)
    monkeypatch.setattr("somark._config.CONFIG_FILE", home / "config.toml")
    monkeypatch.setattr("somark._config._ACTIVE_PROFILE", None)
    monkeypatch.setattr("somark.cli._session_http.CONFIG_DIR", home)
    monkeypatch.setattr("somark.cli._session._open_keyring", lambda: memory)
    for name in _USER_STATE_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def mock_api_key():
    return "sk-test-key-1234567890"


@pytest.fixture
def base_url():
    return "https://somark.tech/api/v1"


@pytest.fixture
def mock_http(mock_api_key, base_url):
    """Create a mock HttpClient."""
    from somark._http import HttpClient
    client = MagicMock(spec=HttpClient)
    client.api_key = mock_api_key
    client.base_url = base_url
    client.bearer_supplier = None
    return client


@pytest.fixture
def parse_response_data():
    return {
        "code": 0,
        "message": "任务成功",
        "data": {
            "task_id": "abc123",
            "error": None,
            "metadata": {"page_num": 5, "file_type": ".pdf"},
            "result": {
                "file_name": "test.pdf",
                "imgs": ["http://example.com/img1.png"],
                "outputs": {
                    "markdown": "# Hello World\n\nThis is a test.",
                    "json": {"pages": []},
                    "zip": None,
                },
            },
        },
    }


@pytest.fixture
def usage_response_data():
    return {
        "code": 0,
        "message": "",
        "data": {
            "remaining_paid_pages": 104410,
            "remaining_free_pages_today": 295,
            "remaining_free_pages_this_month": 578,
            "dashboard_url": "https://somark.cn/workbench",
        },
    }

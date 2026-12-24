"""解析入口按凭证拒绝请求（401/403 + data.reason）时的异常类型和提示。"""

import httpx
import pytest

from somark._http import HttpClient


@pytest.mark.parametrize(
    "status,reason,expected",
    [
        (403, "key_without_project", "绑定项目"),
        (403, "project_unavailable", "所属项目不可用"),
        (400, "multiple_credentials", "多种凭据"),
    ],
)
def test_credential_rejections_explain_the_next_step(status, reason, expected):
    from somark._exceptions import APIError, AuthenticationError

    def handler(request: httpx.Request):
        return httpx.Response(status, json={"code": status, "message": "short", "data": {"reason": reason}})

    client = HttpClient("sk-x", "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(APIError) as caught:
        client.post("/parse/sync", data={})
    assert expected in str(caught.value)
    assert caught.value.reason == reason
    assert caught.value.status_code == status
    # 401/403 属于鉴权失败；400 不是
    assert isinstance(caught.value, AuthenticationError) is (status in (401, 403))


def test_parse_exits_2_when_the_key_has_no_project(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from somark.cli.main import app

    monkeypatch.setenv("SOMARK_API_KEY", "sk-env-key-123456")
    real_client = httpx.Client

    def handler(request: httpx.Request):
        return httpx.Response(403, json={"code": 403, "message": "API Key 未绑定项目", "data": {"reason": "key_without_project"}})

    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real_client(transport=httpx.MockTransport(handler)))
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    result = CliRunner().invoke(app, ["parse", str(pdf)])
    assert result.exit_code == 2
    assert "绑定项目" in result.output

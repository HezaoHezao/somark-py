import pytest
from unittest.mock import MagicMock
from somark.resources.usage import UsageClient
from somark._models import Usage
from somark._exceptions import AuthenticationError
from somark import SoMarkWarning


def test_missing_project_code_is_an_invalid_parameter():
    from somark._exceptions import InvalidParamError, raise_for_code

    with pytest.raises(InvalidParamError, match="项目不存在"):
        raise_for_code(1206, "项目不存在")


def test_usage_requires_api_key():
    http = MagicMock()
    http.api_key = None
    resource = UsageClient(http)
    with pytest.raises(AuthenticationError):
        resource.get()


USAGE_OK = {"code": 0, "data": {"remaining_paid_pages": 7}}


def _recorder(seen):
    import httpx

    def handler(request):
        seen.append((request.headers.get("authorization"), request.content))
        return httpx.Response(200, json=USAGE_OK)

    return httpx.MockTransport(handler)


def test_usage_posts_project_and_dates_and_keeps_balance_account_wide():
    import httpx
    from somark._http import HttpClient

    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={
            "code": 0,
            "data": {
                "remaining_paid_pages": 104410,
                "remaining_free_pages_today": 295,
                "remaining_free_pages_this_month": 578,
                "daily_free_limit": 500,
                "monthly_free_limit": 2000,
                "dashboard_url": "https://somark.cn/workbench",
                "usage": {
                    "range": {"start_date": "2026-11-11", "end_date": "2026-12-10"},
                    "consumed_total_pages": 63,
                    "projects": [
                        {"project_id": "prj_60", "project_name": "合同解析", "consumed_pages": 63},
                        {"project_id": None, "project_name": None, "consumed_pages": 4},
                    ],
                },
            },
        })

    http = HttpClient("sk-secret", "https://somark.cn/api/v1", 5.0, 0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    http.bearer_supplier = lambda: "access-1"
    usage = UsageClient(http).get(project_id="prj_60", start_date="2026-11-11", end_date="2026-12-10")
    assert seen["url"].endswith("/usage")
    assert "/usage/consumption" not in seen["url"]
    assert seen["auth"] == "Bearer access-1"
    assert "api_key" not in seen["body"]
    assert "project_id=prj_60" in seen["body"]
    assert "start_date=2026-11-11" in seen["body"]
    assert "end_date=2026-12-10" in seen["body"]
    assert usage.remaining_paid_pages == 104410
    assert usage.daily_free_limit == 500
    assert usage.usage["total_pages"] == 63
    assert usage.usage["projects"][0]["project_name"] == "合同解析"
    assert usage.usage["projects"][1]["project_id"] is None


def test_usage_accepts_application_authorization_without_api_key():
    import httpx
    from somark._http import HttpClient

    seen = []
    http = HttpClient(None, "https://somark.cn/api/v1", 5.0, 0, http_client=httpx.Client(transport=_recorder(seen)))
    http.bearer_supplier = lambda: "access-1"
    usage = UsageClient(http).get()
    assert usage.remaining_paid_pages == 7
    assert seen == [("Bearer access-1", b"")]


async def test_async_usage_accepts_application_authorization_without_api_key():
    import httpx
    from somark._http import AsyncHttpClient
    from somark.resources.usage import AsyncUsageClient

    seen = []
    http = AsyncHttpClient(None, "https://somark.cn/api/v1", 5.0, 0, http_client=httpx.AsyncClient(transport=_recorder(seen)))
    http.bearer_supplier = lambda: "access-1"
    usage = await AsyncUsageClient(http).get()
    assert usage.remaining_paid_pages == 7
    assert seen == [("Bearer access-1", b"")]


async def test_async_usage_without_any_credential_raises():
    from somark.resources.usage import AsyncUsageClient

    http = MagicMock()
    http.api_key = None
    with pytest.raises(AuthenticationError):
        await AsyncUsageClient(http).get()


def test_usage_returns_object(mock_http, usage_response_data):
    mock_http.post.return_value = usage_response_data
    resource = UsageClient(mock_http)
    usage = resource.get()
    assert isinstance(usage, Usage)
    assert usage.remaining_paid_pages == 104410
    assert usage.remaining_free_pages_today == 295
    assert usage.remaining_free_pages_this_month == 578


def test_usage_resource_emits_api_warnings(mock_http, usage_response_data):
    mock_http.post.return_value = {**usage_response_data, "warnings": ["usage warning"]}
    resource = UsageClient(mock_http)
    with pytest.warns(SoMarkWarning, match="usage warning"):
        usage = resource.get()
    assert usage.warnings == ["usage warning"]

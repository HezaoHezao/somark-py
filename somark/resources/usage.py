from __future__ import annotations
from typing import Optional

from somark._models import Usage
from somark._exceptions import AuthenticationError
from somark._warnings import emit_warnings


def _require_usage_credentials(http) -> None:
    """/usage 接受 API Key 或应用访问令牌（Bearer），两样都没有才拒绝。

    令牌由 CLI 的 attach_session 挂上 bearer_supplier；HttpClient 带令牌时不会再往表单里放 api_key，
    后端两种凭证同时出现会回 400 multiple_credentials。私有化部署允许不带 Key 解析，但查用量仍要凭证。
    """
    from somark.resources.parser import _require_parser_credentials

    _require_parser_credentials(http)
    if callable(getattr(http, "__dict__", {}).get("bearer_supplier")):
        return
    if not http.api_key:
        raise AuthenticationError("An API key or application authorization is required for usage queries.")


def _usage_form(project_id: Optional[str], start_date: Optional[str], end_date: Optional[str]) -> dict:
    form = {}
    if project_id:
        form["project_id"] = project_id
    if start_date:
        form["start_date"] = start_date
    if end_date:
        form["end_date"] = end_date
    return form


class UsageClient:
    def __init__(self, http):
        self._http = http

    def get(
        self,
        project_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Usage:
        """账户剩余页数，以及各项目已用页数。日期和 project_id 只筛选用量。"""
        _require_usage_credentials(self._http)
        result = self._http.post("/usage", data=_usage_form(project_id, start_date, end_date))
        usage = Usage.from_api(result)
        emit_warnings(usage.warnings)
        return usage


class AsyncUsageClient:
    def __init__(self, http):
        self._http = http

    async def get(
        self,
        project_id: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Usage:
        _require_usage_credentials(self._http)
        result = await self._http.post("/usage", data=_usage_form(project_id, start_date, end_date))
        usage = Usage.from_api(result)
        emit_warnings(usage.warnings)
        return usage

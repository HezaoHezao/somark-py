from __future__ import annotations
import secrets
from pathlib import Path
from typing import Optional, List, Dict, Union, overload

from somark._models import ParseResponse, Task, AsyncTask, ExtractConfig, ElementFormats
from somark._exceptions import AuthenticationError


def _enforce_oxr_for_http(http, files: list[str]) -> None:
    """Apply the OXR Free API's limits only when this request goes there."""
    from somark._config import enforce_oxr_input_limits, is_oxr_endpoint

    base = getattr(http, "base_url", None)
    if isinstance(base, str) and is_oxr_endpoint(base):
        enforce_oxr_input_limits(files)


def _require_parser_credentials(http) -> None:
    from somark._config import allows_missing_api_key

    supplier = getattr(http, "__dict__", {}).get("bearer_supplier")
    if callable(supplier):
        return
    blocked = getattr(http, "request_blocked", None)
    if isinstance(blocked, str) and blocked:
        raise AuthenticationError(blocked)
    if getattr(http, "api_key", None):
        return
    base = getattr(http, "base_url", None) or ""
    if allows_missing_api_key(base):
        return
    if not str(base).strip():
        raise AuthenticationError("No SoMark API address. Run: somark login")
    raise AuthenticationError("api_key is required for parser operations.")
from somark._warnings import collect_api_warnings, emit_warnings
from somark.resources._parse_core import (
    FileInput,
    attach_warnings,
    build_parse_data,
    ensure_files_exist,
    is_somark_api,
    resolve_file_inputs,
    run_limited_async,
    run_limited_sync,
)


# 同步解析按幂等键命中一个还没跑完的任务时，后端不会等它跑完，
# 而是返回 code=0 的任务快照（只有 task_id 和 status，没有 result）。
# 这种响应要改去 /parse/async_check 跟进，否则会当成"成功但内容为空"。
_FOLLOW_STATUSES = {"waiting", "queuing", "processing", "converting", "success"}
_FOLLOW_POLL_INTERVAL = 3.0
_FOLLOW_MIN_TIMEOUT = 120.0


def _snapshot_task_id(result: object) -> Optional[str]:
    if not isinstance(result, dict):
        return None
    data = result.get("data")
    if not isinstance(data, dict) or data.get("result") is not None:
        return None
    status = str(data.get("status") or "").strip().lower()
    task_id = data.get("task_id")
    if status in _FOLLOW_STATUSES and isinstance(task_id, str) and task_id:
        return task_id
    return None


def _follow_timeout(http) -> float:
    try:
        configured = float(getattr(http, "timeout", 0) or 0)
    except (TypeError, ValueError):
        configured = 0.0
    return max(configured, _FOLLOW_MIN_TIMEOUT)


class DocumentParser:
    def __init__(self, http):
        self._http = http

    def _check_api_key(self):
        _require_parser_credentials(self._http)

    def _poll_task(self, task_id: str) -> dict:
        self._check_api_key()
        data = self._http.post("/parse/async_check", data={"task_id": task_id})
        emit_warnings(collect_api_warnings(data))
        return data

    def task(self, task_id: str) -> Task:
        return Task(task_id, self._poll_task)

    def _parse_one(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
    ) -> ParseResponse:
        self._check_api_key()
        data = build_parse_data(formats or ["md"], element_formats, extract_config, is_somark_api(self._http))
        with open(file, "rb") as f:
            files = {"file": (file, f, "application/octet-stream")}
            result = self._http.post("/parse/sync", data=data, files=files, headers={"Idempotency-Key": secrets.token_urlsafe(16)})
        pending = _snapshot_task_id(result)
        if pending:
            response = Task(pending, self._poll_task).wait(
                poll_interval=_FOLLOW_POLL_INTERVAL, timeout=_follow_timeout(self._http)
            )
        else:
            response = ParseResponse.from_api(result)
            emit_warnings(response.warnings)
        response.source_file_name = Path(file).name
        return response

    @overload
    def parse(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> ParseResponse: ...

    @overload
    def parse(
        self,
        file: List[str],
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> List[ParseResponse]: ...

    def parse(
        self,
        file: FileInput,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> Union[ParseResponse, List[ParseResponse]]:
        self._check_api_key()
        resolved = resolve_file_inputs(file, file_list=file_list)
        ensure_files_exist(resolved.files)
        _enforce_oxr_for_http(self._http, resolved.files)
        batch = run_limited_sync(
            resolved.files,
            lambda item: self._parse_one(
                item, formats=formats, element_formats=element_formats, extract_config=extract_config
            ),
        )
        if resolved.is_batch:
            emit_warnings(batch.warnings)
        attach_warnings(batch.results, batch.warnings if resolved.is_batch else [])
        return batch.results if resolved.is_batch else batch.results[0]

    def _create_one(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
    ) -> Task:
        self._check_api_key()
        data = build_parse_data(formats or ["md"], element_formats, extract_config, is_somark_api(self._http))
        with open(file, "rb") as f:
            files = {"file": (file, f, "application/octet-stream")}
            result = self._http.post("/parse/async", data=data, files=files, headers={"Idempotency-Key": secrets.token_urlsafe(16)})
        task_id = result.get("data", {}).get("task_id", "")
        warnings = collect_api_warnings(result)
        emit_warnings(warnings)
        return Task(task_id, self._poll_task, warnings=warnings)

    @overload
    def create(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> Task: ...

    @overload
    def create(
        self,
        file: List[str],
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> List[Task]: ...

    def create(
        self,
        file: FileInput,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> Union[Task, List[Task]]:
        self._check_api_key()
        resolved = resolve_file_inputs(file, file_list=file_list)
        ensure_files_exist(resolved.files)
        _enforce_oxr_for_http(self._http, resolved.files)
        batch = run_limited_sync(
            resolved.files,
            lambda item: self._create_one(
                item, formats=formats, element_formats=element_formats, extract_config=extract_config
            ),
        )
        if resolved.is_batch:
            emit_warnings(batch.warnings)
        attach_warnings(batch.results, batch.warnings if resolved.is_batch else [])
        return batch.results if resolved.is_batch else batch.results[0]


class AsyncDocumentParser:
    def __init__(self, http):
        self._http = http

    def _check_api_key(self):
        _require_parser_credentials(self._http)

    async def _poll_task(self, task_id: str) -> dict:
        self._check_api_key()
        data = await self._http.post("/parse/async_check", data={"task_id": task_id})
        emit_warnings(collect_api_warnings(data))
        return data

    def task(self, task_id: str) -> AsyncTask:
        return AsyncTask(task_id, self._poll_task)

    async def _parse_one(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
    ) -> ParseResponse:
        self._check_api_key()
        data = build_parse_data(formats or ["md"], element_formats, extract_config, is_somark_api(self._http))
        with open(file, "rb") as f:
            files = {"file": (file, f, "application/octet-stream")}
            result = await self._http.post("/parse/sync", data=data, files=files, headers={"Idempotency-Key": secrets.token_urlsafe(16)})
        pending = _snapshot_task_id(result)
        if pending:
            response = await AsyncTask(pending, self._poll_task).wait(
                poll_interval=_FOLLOW_POLL_INTERVAL, timeout=_follow_timeout(self._http)
            )
        else:
            response = ParseResponse.from_api(result)
            emit_warnings(response.warnings)
        response.source_file_name = Path(file).name
        return response

    @overload
    async def parse(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> ParseResponse: ...

    @overload
    async def parse(
        self,
        file: List[str],
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> List[ParseResponse]: ...

    async def parse(
        self,
        file: FileInput,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> Union[ParseResponse, List[ParseResponse]]:
        self._check_api_key()
        resolved = resolve_file_inputs(file, file_list=file_list)
        ensure_files_exist(resolved.files)
        _enforce_oxr_for_http(self._http, resolved.files)
        batch = await run_limited_async(
            resolved.files,
            lambda item: self._parse_one(
                item, formats=formats, element_formats=element_formats, extract_config=extract_config
            ),
        )
        if resolved.is_batch:
            emit_warnings(batch.warnings)
        attach_warnings(batch.results, batch.warnings if resolved.is_batch else [])
        return batch.results if resolved.is_batch else batch.results[0]

    async def _create_one(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
    ) -> AsyncTask:
        self._check_api_key()
        data = build_parse_data(formats or ["md"], element_formats, extract_config, is_somark_api(self._http))
        with open(file, "rb") as f:
            files = {"file": (file, f, "application/octet-stream")}
            result = await self._http.post("/parse/async", data=data, files=files, headers={"Idempotency-Key": secrets.token_urlsafe(16)})
        task_id = result.get("data", {}).get("task_id", "")
        warnings = collect_api_warnings(result)
        emit_warnings(warnings)
        return AsyncTask(task_id, self._poll_task, warnings=warnings)

    @overload
    async def create(
        self,
        file: str,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> AsyncTask: ...

    @overload
    async def create(
        self,
        file: List[str],
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> List[AsyncTask]: ...

    async def create(
        self,
        file: FileInput,
        formats: Optional[List[str]] = None,
        element_formats: Optional[Union[ElementFormats, Dict]] = None,
        extract_config: Optional[Union[ExtractConfig, Dict]] = None,
        file_list: bool = False,
    ) -> Union[AsyncTask, List[AsyncTask]]:
        self._check_api_key()
        resolved = resolve_file_inputs(file, file_list=file_list)
        ensure_files_exist(resolved.files)
        _enforce_oxr_for_http(self._http, resolved.files)
        batch = await run_limited_async(
            resolved.files,
            lambda item: self._create_one(
                item, formats=formats, element_formats=element_formats, extract_config=extract_config
            ),
        )
        if resolved.is_batch:
            emit_warnings(batch.warnings)
        attach_warnings(batch.results, batch.warnings if resolved.is_batch else [])
        return batch.results if resolved.is_batch else batch.results[0]

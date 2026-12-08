"""同步解析按幂等键命中进行中的任务时，后端只回任务快照；SDK 要改去 async_check 跟进。"""

import asyncio
import time
from urllib.parse import parse_qs

import httpx
import pytest

from somark._exceptions import ParseFailedError
from somark._http import AsyncHttpClient, HttpClient
from somark.resources.parser import AsyncDocumentParser, DocumentParser

SNAPSHOT = {
    "code": 0,
    "message": "ok",
    "data": {"task_id": "t9", "status": "PROCESSING", "page_num": 1, "project_id": "prj_1", "usage_source": "somark-cli"},
}
DONE = {
    "code": 0,
    "data": {
        "task_id": "t9",
        "status": "SUCCESS",
        "metadata": {"page_num": 1},
        "result": {"outputs": {"markdown": "done"}},
    },
}
RUNNING = {"code": 0, "data": {"task_id": "t9", "status": "PROCESSING", "metadata": {"page_num": 1}}}
FAILED = {"code": 0, "data": {"task_id": "t9", "status": "FAILED", "error_message": "boom"}}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    async def instant(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", instant)


def _pdf(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    return str(path)


def _router(sync_reply, checks):
    calls = []

    def handler(request: httpx.Request):
        path = request.url.path
        if path.endswith("/parse/sync"):
            calls.append(("sync", None))
            return httpx.Response(200, json=sync_reply)
        if path.endswith("/parse/async_check"):
            form = parse_qs(request.content.decode())
            calls.append(("check", form.get("task_id", [None])[0]))
            return httpx.Response(200, json=checks.pop(0))
        raise AssertionError(path)

    return handler, calls


def _parser(handler):
    http = HttpClient("sk-test", "https://somark.cn/api/v1", 5, 0, httpx.Client(transport=httpx.MockTransport(handler)))
    return DocumentParser(http)


def test_sync_snapshot_is_followed_until_the_task_finishes(tmp_path):
    handler, calls = _router(SNAPSHOT, [RUNNING, DONE])
    response = _parser(handler).parse(_pdf(tmp_path))
    assert response.md == "done"
    assert response.source_file_name == "a.pdf"
    assert calls == [("sync", None), ("check", "t9"), ("check", "t9")]


def test_snapshot_of_a_finished_task_reads_the_result_once(tmp_path):
    finished_snapshot = {"code": 0, "data": {"task_id": "t9", "status": "SUCCESS", "page_num": 1}}
    handler, calls = _router(finished_snapshot, [DONE])
    response = _parser(handler).parse(_pdf(tmp_path))
    assert response.md == "done"
    assert calls == [("sync", None), ("check", "t9")]


def test_followed_task_that_fails_raises(tmp_path):
    handler, _calls = _router(SNAPSHOT, [FAILED])
    with pytest.raises(ParseFailedError):
        _parser(handler).parse(_pdf(tmp_path))


def test_a_normal_sync_result_is_not_followed(tmp_path):
    handler, calls = _router(DONE, [])
    response = _parser(handler).parse(_pdf(tmp_path))
    assert response.md == "done"
    assert calls == [("sync", None)]


def test_async_parser_follows_the_snapshot_too(tmp_path):
    handler, calls = _router(SNAPSHOT, [RUNNING, DONE])

    async def run():
        http = AsyncHttpClient(
            "sk-test", "https://somark.cn/api/v1", 5, 0, httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return await AsyncDocumentParser(http).parse(_pdf(tmp_path))

    response = asyncio.run(run())
    assert response.md == "done"
    assert calls == [("sync", None), ("check", "t9"), ("check", "t9")]

"""本机同时有会话和 API Key 时，用配置时间更晚的那一种。"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from somark.cli._locale import is_english
from somark.cli._session import Session

DISPLAY_NAMES = {
    "somark-cli-py": "SoMark CLI (Python)",
    "somark-cli": "SoMark CLI",
    "somark-workbuddy-cli": "SoMark 文档解析（WorkBuddy）",
    "somark-doubao-cli": "SoMark 文档解析（豆包）",
}


@dataclass(frozen=True)
class Choice:
    kind: str
    session: Optional[Session] = None
    api_key: Optional[str] = None


def choose_credential(session, api_key, session_at, key_at, command_api_key) -> Choice:
    if command_api_key:
        return Choice("api_key", api_key=str(command_api_key))
    has_session = session is not None
    has_key = bool(api_key)
    if has_session and has_key:
        if float(session_at or 0) >= float(key_at or 0):
            return Choice("session", session=session)
        return Choice("api_key", api_key=str(api_key))
    if has_session:
        return Choice("session", session=session)
    if has_key:
        return Choice("api_key", api_key=str(api_key))
    return Choice("none")


def mask_key(value: str) -> str:
    text = str(value or "")
    if len(text) > 8:
        return f"{text[:4]}...{text[-4:]}"
    return "***"


DISPLAY_NAMES_EN = {
    "somark-workbuddy-cli": "SoMark Document Parsing (WorkBuddy)",
    "somark-doubao-cli": "SoMark Document Parsing (Doubao)",
}


def display_name(client_id: str) -> str:
    if is_english() and client_id in DISPLAY_NAMES_EN:
        return DISPLAY_NAMES_EN[client_id]
    return DISPLAY_NAMES.get(client_id, client_id)


def login_notice(project_name: str, project_id: str, masked: str, client_id: str, english: bool) -> str:
    name = display_name(client_id)
    if english:
        return (
            "Using the application authorization from this login.\n"
            f"Project: {project_name} ({project_id})\n"
            f"An API key ({masked}) is still on this machine and will not be used.\n"
            f'Usage will be attributed to "{name}", not to the API key.\n'
            "To switch back, configure the API key again (SOMARK_API_KEY or the config file).\n"
            "The newer configuration takes priority."
        )
    return (
        "已使用本次登录的应用授权。\n"
        f"项目：{project_name}（{project_id}）\n"
        f"本机还留着 API Key（{masked}），这次不会用它。之后的解析会计到「{name}」，不会计到 API Key。\n"
        "要改回 API Key，请重新配置它（修改环境变量 SOMARK_API_KEY，或写入配置文件）。配置时间更新后，Key 会重新优先。"
    )


def _stamp(value: Optional[float]) -> str:
    if not value:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))


_KEY_SOURCES_ZH = {"env": "环境变量", "file": "配置文件", "option": "命令行参数"}
_KEY_SOURCES_EN = {"env": "environment", "file": "config file", "option": "command line"}


def status_lines(
    choice: Choice,
    session: Optional[Session],
    key: Optional[str],
    key_source: Optional[str],
    key_at: Optional[float],
    english: bool,
) -> list:
    """`auth status` 的凭证明细。两种都在时给出当前选用、配置时间和各自是否在用；只有一种时只打印那一种。"""
    if choice.kind == "none" or (session is None and not key):
        return []
    masked = mask_key(key) if key else ""
    using_session = choice.kind == "session"

    def state(active: bool) -> str:
        if english:
            return "in use" if active else "unused"
        return "使用中" if active else "未使用"

    def session_line() -> str:
        assert session is not None
        at = _stamp(session.configured_at)
        if english:
            when = f", configured at {at}" if at else ""
            return (
                f"Application authorization: project {session.project_name} ({session.project_id})"
                f"{when}, {state(using_session)}"
            )
        when = f"，配置于 {at}" if at else ""
        return f"应用授权：项目 {session.project_name}（{session.project_id}）{when}，{state(using_session)}"

    def key_line() -> str:
        at = _stamp(key_at)
        if english:
            where = _KEY_SOURCES_EN.get(key_source or "", "")
            return (
                f"API key: {masked}"
                + (f", configured at {at}" if at else "")
                + (f", from {where}" if where else "")
                + f", {state(not using_session)}"
            )
        where = _KEY_SOURCES_ZH.get(key_source or "", "")
        return (
            f"API Key：{masked}"
            + (f"，配置于 {at}" if at else "")
            + (f"，来自{where}" if where else "")
            + f"，{state(not using_session)}"
        )

    if session is not None and key:
        if english:
            head = "This command will use: " + ("application authorization" if using_session else "API key")
        else:
            head = "当前请求会使用：" + ("应用授权" if using_session else "API Key")
        return [head, session_line(), key_line()]
    if session is not None:
        return [session_line()]
    return [key_line()]


def call_notice(choice: Choice, masked: str, key_project: str, english: bool) -> Optional[str]:
    if choice.kind == "none" or not masked or choice.session is None and choice.kind == "session":
        return None
    if choice.kind == "session" and choice.session is not None:
        name = display_name(choice.session.client_id)
        project = choice.session.project_name
        if english:
            return (
                f"Using application authorization · {name} · project {project}\n"
                f"An older API key ({masked}) is present and was not used."
            )
        return f"使用应用授权 · {name} · 项目 {project}\n本机另有 API Key（{masked}），配置更早，本次未使用。"
    if choice.kind == "api_key" and choice.session is not None:
        project = choice.session.project_name
        if english:
            return (
                f"Using API key ({masked}). Usage is attributed to the API key, project {key_project}.\n"
                f"An older application authorization (project {project}) is present and was not used.\n"
                "Run `somark login` to switch back."
            )
        return (
            f"使用 API Key（{masked}）。用量记在 API Key，项目 {key_project}。\n"
            f"本机另有应用授权（项目 {project}），配置更早，本次未使用。\n"
            "要改回应用授权，请重新运行 somark login。"
        )
    return None

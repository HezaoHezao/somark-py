"""Request overrides shared by the CLI commands. Does not import command modules."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Optional

import typer

from somark import SoMark
from somark._config import get_config_value, resolve_config, save_config
from somark.cli._credential_choice import Choice, call_notice, choose_credential, mask_key
from somark.cli._locale import is_english, tr
from somark.cli._output import err_console, print_error
from somark.cli._session import Session, SessionStore, SessionStoreError, note_seen_api_key
from somark.cli._session_http import attach_session

api_key: Optional[str] = None
base_url: Optional[str] = None
timeout: Optional[float] = None


def _remember(source: str, value: str) -> float:
    def read(key: str):
        return get_config_value(key)

    def write(key: str, stored: str) -> None:
        save_config(**{key: stored})

    return note_seen_api_key(source, value, time.time(), read, write)


def load_saved_session() -> Optional[Session]:
    site = get_config_value("session_site")
    client_id = get_config_value("session_client_id")
    if not site or not client_id:
        return None
    try:
        return SessionStore().load(str(site), str(client_id))
    except SessionStoreError:
        return None


@dataclass(frozen=True)
class Credentials:
    """本机上的两种官网凭证，以及这次请求会用哪一种。"""

    choice: Choice
    session: Optional[Session] = None
    key: Optional[str] = None
    key_source: Optional[str] = None  # option | env | file
    key_at: Optional[float] = None


def gather_credentials() -> Credentials:
    try:
        mode = resolve_config(api_key=api_key, base_url=base_url).get("active_mode")
    except ValueError:
        mode = "auto"
    if mode != "auto":
        return Credentials(Choice("none"))
    session = load_saved_session()
    env_key = (os.environ.get("SOMARK_API_KEY") or "").strip()
    file_key = str(get_config_value("api_key") or "").strip()
    if api_key:
        key, source, key_at = api_key, "option", None
    elif env_key:
        key, source, key_at = env_key, "env", _remember("env", env_key)
    elif file_key:
        key, source, key_at = file_key, "file", _remember("file", file_key)
    else:
        key, source, key_at = None, None, None
    choice = choose_credential(
        session,
        key,
        session.configured_at if session else None,
        key_at,
        api_key,
    )
    return Credentials(choice, session, key, source, key_at)


def current_choice() -> Choice:
    return gather_credentials().choice


def _english(choice: Choice) -> bool:
    return is_english()


def make_client() -> SoMark:
    choice = current_choice()
    key_on_machine = (os.environ.get("SOMARK_API_KEY") or "").strip() or str(get_config_value("api_key") or "").strip()
    # 提示只进 stderr：parse 默认把结果写到 stdout，`somark parse a.pdf > a.md` 和按 stdout 取结果的插件不能混进提示
    notice = None
    if choice.kind == "session" and choice.session is not None and key_on_machine and not api_key:
        notice = call_notice(choice, mask_key(key_on_machine), "", _english(choice))
    if choice.kind == "api_key" and choice.session is not None and not api_key:
        notice = call_notice(choice, mask_key(choice.api_key or ""), tr("API Key 所属项目", "the API key's project"), _english(choice))
    if notice:
        err_console.print(notice)
    try:
        if choice.kind == "session" and choice.session is not None and not api_key:
            client = SoMark(api_key=None, base_url=base_url or choice.session.base_url, timeout=timeout)
            attach_session(client._http, choice.session, SessionStore())
            client._http.base_url = (base_url or choice.session.base_url).rstrip("/")
            return client
        return SoMark(api_key=api_key, base_url=base_url, timeout=timeout)
    except (ValueError, SessionStoreError) as exc:
        print_error(
            str(exc)
            or tr(
                "系统凭据库不可用，请使用 somark login --api-key",
                "The system credential store is unavailable. Use somark login --api-key instead.",
            )
        )
        raise typer.Exit(1)

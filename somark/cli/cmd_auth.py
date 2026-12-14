from __future__ import annotations

import json

import typer

from somark._config import (
    clear_config,
    get_active_profile,
    get_config_value,
    has_official_credentials,
    has_private_credentials,
    resolve_config,
    save_config,
)
from somark.cli._output import console, print_error, print_success
from somark.cli._browser_auth import BrowserAuthError
from somark.cli._help import HELP_CONTEXT_SETTINGS
from somark.cli._credential_choice import mask_key, status_lines
from somark.cli._locale import is_english, tr
from somark.cli._session import SessionStore, SessionStoreError
from somark.cli._session_http import origin_for_site, revoke
import somark.cli._runtime as runtime

app = typer.Typer(help="Connection status helpers for WorkBuddy.", no_args_is_help=True)


@app.command("status", context_settings=HELP_CONTEXT_SETTINGS)
def status(
    output: str = typer.Option("text", "--output", help="Output format: text|json"),
):
    """Report readiness for the active_mode (oxr always ready)."""
    cfg = resolve_config()
    mode = cfg.get("active_mode") or "auto"
    profile = get_active_profile() or "default"

    if mode == "oxr":
        logged_in = True
        method = "oxr"
    elif mode == "private":
        logged_in = has_private_credentials()
        method = "private"
    else:
        session = runtime.load_saved_session()
        # 应用授权不需要 API Key，也就不受“缺少 Key”造成的 request_blocked 影响
        logged_in = session is not None or (has_official_credentials() and not cfg.get("request_blocked"))
        method = "auto"

    creds = runtime.gather_credentials() if mode == "auto" else None
    choice = creds.choice if creds is not None else None
    session = creds.session if creds is not None else None
    key = creds.key if creds is not None else None
    payload = {
        "logged_in": logged_in,
        "method": method,
        "active_mode": mode,
        "profile": profile,
        "has_file_credential": bool(get_config_value("api_key")),
        "base_url": cfg.get("base_url") or (session.base_url if session else cfg.get("base_url")),
        "credential": choice.kind if choice is not None else method,
        "project_id": session.project_id if session else None,
        "project_name": session.project_name if session else None,
        "session_expires_at": session.session_expires_at if session else None,
        "session_configured_at": session.configured_at if session else None,
        "api_key_masked": mask_key(key) if key else None,
        "api_key_source": creds.key_source if creds is not None and key else None,
        "api_key_configured_at": creds.key_at if creds is not None and key else None,
    }

    choice = output.strip().lower()
    if choice not in {"text", "json"}:
        print_error("Invalid --output. Use text or json")
        raise typer.Exit(2)

    if choice == "json":
        typer.echo(json.dumps(payload, ensure_ascii=False))
    elif logged_in:
        console.print(f"active_mode={mode}")
        console.print(f"Ready ({method})")
        if creds is not None:
            for line in status_lines(creds.choice, creds.session, creds.key, creds.key_source, creds.key_at, is_english()):
                console.print(line)
    else:
        console.print(f"active_mode={mode}")
        console.print("Not ready for current mode")

    raise typer.Exit(0 if logged_in else 1)


@app.command("logout", context_settings=HELP_CONTEXT_SETTINGS)
def logout():
    """Clear saved credentials and reset active_mode to auto."""
    end_saved_session()
    clear_config(
        "api_key",
        "base_url",
        "private_api_key",
        "private_base_url",
        "active_mode",
        "session_site",
        "session_client_id",
    )
    save_config(active_mode="auto")
    print_success("Logged out; active_mode reset to auto")


def end_saved_session() -> bool:
    """在服务端撤销本机保存的应用授权，再删掉本机记录。返回本机原来有没有会话。

    退出登录和改用 API Key 都走这里：改用 Key 时授权不能留在工作台上继续显示「有效」。
    """
    session = runtime.load_saved_session()
    if session is None:
        return False
    try:
        confirmed = revoke(origin_for_site(session.site), session, _revoke_post)
    except BrowserAuthError:
        confirmed = False
    if not confirmed:
        console.print(
            tr(
                "服务端撤销未确认，请到工作台撤销",
                "Server-side revocation was not confirmed. Revoke it in the workbench.",
            )
        )
    try:
        SessionStore().delete(session.site, session.client_id)
    except SessionStoreError:
        # 下面会清掉 session_site，CLI 不会再读这条记录；只是凭据库里还留着
        console.print(
            tr(
                "本机凭据库里的会话记录没能删除，CLI 之后不会再使用它",
                "The session could not be removed from the system credential store. The CLI will not use it again.",
            )
        )
    clear_config("session_site", "session_client_id")
    return True


def _revoke_post(url: str, body: dict):
    import httpx

    try:
        response = httpx.post(url, json=body, timeout=30.0)
        payload = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        return 0, {}
    return response.status_code, payload

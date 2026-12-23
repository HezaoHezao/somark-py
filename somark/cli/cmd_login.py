from __future__ import annotations

import contextlib
import os
import sys
import time
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

import httpx
import typer

from somark._config import (
    CONFIG_FILE,
    OFFICIAL_REGION_BASE_URLS,
    classify_destination,
    get_config_value,
    is_official_api_host,
    resolve_config,
    save_config,
    write_pair,
)
from somark.cli._browser_auth import (
    ORIGIN_CN,
    ORIGIN_GLOBAL,
    BrowserAuthError,
    client_id_for_current_profile,
    origin_for_official_url,
    resolve_auth_origin,
    run_browser_login,
)
from somark.cli.cmd_auth import end_saved_session
from somark.cli._credential_choice import login_notice, mask_key
from somark.cli._device import current_device_label, get_or_create_device_id
from somark.cli._locale import default_region, is_english, region_hint, tr
from somark.cli._output import console, print_error, print_success
from somark.cli._reset import reset_saved_auth, warn_held_env
from somark.cli._session import (
    Session,
    SessionStore,
    SessionStoreError,
    note_seen_api_key,
    site_from_stored,
    stored_site,
)
from somark.cli._session_http import origin_for_site, revoke


def _read_secret(value: Optional[str], *, allow_empty: bool) -> str:
    if value is not None:
        return str(value).strip()
    if sys.stdin.isatty():
        if allow_empty:
            entered = typer.prompt("Enter your API key (optional)", default="", hide_input=True)
        else:
            entered = typer.prompt("Enter your API key", hide_input=True)
        return str(entered or "").strip()
    return sys.stdin.readline().strip()


def _normalize_region(region: str) -> str:
    choice = region.strip().lower()
    if choice in {"cn", "china"}:
        return "cn"
    if choice in {"global", "ai"}:  # ai 是旧版本对海外站的叫法，继续接受
        return "global"
    print_error("Invalid region. Use --region cn or --region global")
    raise typer.Exit(1)


def _origin_from_region(region: str) -> str:
    return ORIGIN_CN if region == "cn" else ORIGIN_GLOBAL


def _resolve_region(region: Optional[str]) -> str:
    """显式 --region 优先；否则按本机语言环境选站，并提示怎么切换。"""
    if region is not None and str(region).strip():
        return _normalize_region(str(region))
    chosen = default_region()
    if not os.environ.get("SOMARK_AUTH_ORIGIN"):
        # 提示里有要复制的命令（somark login --region xx），不能被 Rich 按终端宽度折成两行
        console.print(region_hint(chosen), soft_wrap=True)
    return chosen


def _remember_file_key(key: str) -> None:
    note_seen_api_key("file", key, time.time(), get_config_value, lambda name, value: save_config(**{name: value}))


def _import_official_key(api_key: str, base_url: str) -> None:
    key = str(api_key or "").strip()
    if not key.startswith("sk-"):
        print_error("Invalid API key format (should start with 'sk-')")
        raise typer.Exit(1)
    # 改用 API Key：先撤销本机的应用授权，工作台上不再留一条用不到的「有效」授权
    if end_saved_session():
        console.print(
            tr(
                "已撤销本机的应用授权，之后使用 API Key",
                "Revoked this machine's application authorization. The API key is used from now on.",
            )
        )
    write_pair(base_url.rstrip("/"), key)
    _remember_file_key(key)
    print_success(f"API key imported to {CONFIG_FILE}")
    console.print(f"base_url={base_url.rstrip('/')}")
    console.print("active_mode=api")
    _warn_env_base_url()


def _warn_env_base_url() -> None:
    # 环境变量里的地址优先于配置文件：刚写进去的这一对要等它去掉才生效
    env_url = (os.environ.get("SOMARK_BASE_URL") or os.environ.get("SOMARK_API_BASE_URL") or "").strip()
    if env_url:
        console.print(
            tr(
                f"环境变量 SOMARK_BASE_URL（{env_url}）优先于配置文件。如需使用以上设置，请清除该环境变量。",
                f"SOMARK_BASE_URL ({env_url}) is set in the environment and takes precedence over the config file.",
            )
        )


def _site_for_origin(origin: str) -> str:
    host = (urlparse(origin).hostname or "").lower()
    if host.endswith("somark.ai"):
        return "global"
    return "cn"


def _saved_official_site() -> Optional[str]:
    site = site_from_stored(get_config_value("session_site"))
    if site in ("cn", "global"):
        return site
    saved = str(get_config_value("base_url") or "").strip()
    if is_official_api_host(saved):
        return _site_for_origin(saved)
    return None


def _reset_if_switching(target_site: Optional[str] = None) -> None:
    """切换服务，或换到另一个官方站点，都先丢掉现有登录和配置。"""
    try:
        mode = resolve_config().get("active_mode")
    except ValueError:
        mode = "api"
    current = _saved_official_site()
    site_changes = bool(target_site and current and current != target_site)
    if mode != "api" or site_changes:
        reset_saved_auth()
        warn_held_env()


_SESSION_LIFETIME_SECONDS = 30 * 24 * 3600


def _epoch(value: str) -> float:
    """会话到期时间。后端 token_pair 返回的是不带时区的 UTC（isoformat 无 Z），
    不能按本机时区理解，否则东八区会早 8 小时。认不出的格式按 30 天兜底，不能因为
    这个字段让一次已经成功的授权在保存前抛错。"""
    text = (value or "").strip()
    if not text:
        return time.time() + _SESSION_LIFETIME_SECONDS
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return time.time() + _SESSION_LIFETIME_SECONDS
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _revoke_post(url: str, body: dict):
    try:
        response = httpx.post(url, json=body, timeout=30.0)
        payload = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        return 0, {}
    return response.status_code, payload


def _saved_under_another_id(store: SessionStore, site: str, client_id: str) -> Optional[Session]:
    """本机当前会话记在另一个 client_id 下时返回它，例如旧版本用 somark-cli 保存的会话。"""
    saved_id = str(get_config_value("session_client_id") or "")
    if not saved_id or saved_id == client_id or site_from_stored(get_config_value("session_site")) != site:
        return None
    return store.load(site, saved_id)


def _browser_login(origin: str, no_open: bool, device_label: Optional[str]) -> None:
    client_id = client_id_for_current_profile()
    label = current_device_label(device_label)
    if device_label and label:
        save_config(device_label=label)
    # device_id 只在本机生成并保存；后端接受该字段之前（SEND_DEVICE_ID）不会随请求发出
    # 新生成的编号先放内存，登录成功后才写入，失败的登录不留下任何配置
    new_ids: dict = {}
    device_id = get_or_create_device_id(get_config_value, lambda name, value: new_ids.update({name: value}))
    auth_origin = resolve_auth_origin(origin)
    site = _site_for_origin(auth_origin)
    try:
        store = SessionStore()
        previous = store.load(site, client_id) or _saved_under_another_id(store, site, client_id)
    except SessionStoreError:
        print_error(
            tr(
                "系统凭据库不可用，请使用 somark login --api-key",
                "The system credential store is unavailable. Use somark login --api-key instead.",
            )
        )
        raise typer.Exit(1)
    try:
        draft = run_browser_login(
            origin=auth_origin,
            client_id=client_id,
            open_browser=not no_open,
            device_label=label,
            device_id=device_id,
        )
    except BrowserAuthError as exc:
        print_error(str(exc))
        raise typer.Exit(1)
    now = time.time()
    session = Session(
        site=site,
        client_id=client_id,
        session_id=draft.session_id,
        account_label=draft.account_label,
        project_id=draft.project_id,
        project_name=draft.project_name,
        base_url=draft.base_url,
        access_token=draft.access_token,
        refresh_token=draft.refresh_token,
        access_expires_at=now + draft.expires_in,
        session_expires_at=_epoch(draft.session_expires_at),
        configured_at=now,
    )
    try:
        store.save(session)
    except Exception:
        # 服务端已经签发了这条会话，但本机没存下来：不切换当前会话，也不写配置
        print_error(
            tr(
                "授权已完成，但登录信息未能保存到系统凭据库。请在工作台撤销本次授权，或改用 somark login --api-key。",
                "Authorization completed, but it could not be saved to the system credential store. "
                "Revoke it in the workbench, or use somark login --api-key instead.",
            )
        )
        raise typer.Exit(1)
    save_config(session_site=stored_site(site), session_client_id=client_id, **new_ids)
    if previous is not None and previous.client_id != client_id:
        # 新会话存在另一个键下，旧条目不会被覆盖，要单独删掉
        with contextlib.suppress(SessionStoreError):
            store.delete(site, previous.client_id)
    # 先删后写：换成应用授权，配置文件里原来的地址和 Key 一起删掉。本机联调地址只留在会话里
    write_pair(draft.base_url if is_official_api_host(draft.base_url) else None)
    print_success(tr("已登录", "Logged in"))
    console.print(tr(f"站点：{site}", f"Site: {site}"))
    console.print(tr(f"账号：{draft.account_label}", f"Account: {draft.account_label}"))
    console.print(
        tr(
            f"项目：{draft.project_name}（{draft.project_id}）",
            f"Project: {draft.project_name} ({draft.project_id})",
        )
    )
    kept = (os.environ.get("SOMARK_API_KEY") or "").strip() or str(get_config_value("api_key") or "").strip()
    if kept:
        console.print(login_notice(draft.project_name, draft.project_id, mask_key(kept), client_id, is_english()))
    # 后端认出同一台设备时会原地覆盖原有授权，session_id 不变：那条已经被换掉，不用再撤销
    replaced = previous is not None and previous.session_id != session.session_id
    if replaced and previous.refresh_token != session.refresh_token:
        if not revoke(origin_for_site(site), previous, _revoke_post):
            console.print(
                tr(
                    "无法确认原应用授权是否已撤销。请在工作台检查并撤销原授权",
                    "The previous application authorization could not be revoked on the server. Revoke it in the workbench.",
                )
            )


def login(
    url: Optional[str] = typer.Option(None, "--url", help="Private base URL, or an official site URL to authorize there."),
    api_key: Optional[str] = typer.Option(
        None,
        "--api-key",
        help="Import an existing official API key (sk-...) without the browser. Private URLs may also pass a key.",
    ),
    region: Optional[str] = typer.Option(
        None,
        "--region",
        help="Official site: cn (somark.cn, mainland China) or global (somark.ai, outside mainland China). Defaults to this machine's language (Chinese -> cn, otherwise global).",
    ),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open the authorization page"),
    device_label: Optional[str] = typer.Option(
        None,
        "--device-label",
        help="Device or instance name shown in the authorization list. Defaults to this machine's name.",
    ),
):
    """Save SoMark credentials. Official login opens the browser and stores a project session."""
    if url is None:
        chosen = _resolve_region(region)
        _reset_if_switching(chosen)
        if api_key is not None:
            _import_official_key(api_key, OFFICIAL_REGION_BASE_URLS[chosen])
            return
        _browser_login(_origin_from_region(chosen), no_open, device_label)
        return

    target = str(url).strip()
    if not target.startswith(("http://", "https://")):
        print_error("Invalid URL (must start with http:// or https://)")
        raise typer.Exit(1)
    try:
        kind = classify_destination(target)
    except ValueError as exc:
        print_error(str(exc))
        raise typer.Exit(1)
    target = target.rstrip("/")

    if kind == "oxr":
        _reset_if_switching()
        write_pair(target)
        print_success("Switched to oxr")
        console.print("active_mode=oxr")
        _warn_env_base_url()
        return

    if kind == "official":
        _reset_if_switching(_site_for_origin(origin_for_official_url(target)))
        if api_key is not None:
            _import_official_key(api_key, target)
            return
        _browser_login(origin_for_official_url(target), no_open, device_label)
        return

    key = _read_secret(api_key, allow_empty=True)
    _reset_if_switching()
    write_pair(target, key or None)
    note = tr("地址和 API Key", "URL + API key") if key else tr("仅地址，原 API Key 已清除", "URL only, previous API key cleared")
    print_success(f"Private deployment saved ({note}) → {CONFIG_FILE}")
    console.print("active_mode=private")
    _warn_env_base_url()

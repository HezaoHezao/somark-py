from __future__ import annotations

import sys
from typing import Optional

import typer

from somark._config import (
    CONFIG_FILE,
    classify_destination,
    clear_config,
    save_config,
)
from somark.cli._browser_auth import (
    BrowserAuthError,
    client_id_for_current_profile,
    origin_for_official_url,
    resolve_auth_origin,
    run_browser_login,
    ORIGIN_CN,
    ORIGIN_AI,
)
from somark.cli._output import console, print_error, print_success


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
    if choice in {"ai", "global"}:
        return "ai"
    print_error("Invalid region. Use --region cn or --region ai")
    raise typer.Exit(1)


def _origin_from_region(region: str) -> str:
    return ORIGIN_CN if region == "cn" else ORIGIN_AI


def _resolve_region(region: Optional[str]) -> str:
    """交互终端可手选；非交互必须带 --region。"""
    if region is not None and str(region).strip():
        return _normalize_region(str(region))
    if sys.stdin.isatty():
        console.print("Select official API site:")
        console.print("  cn  China  (https://somark.cn)")
        console.print("  ai  Global (https://somark.ai)")
        entered = typer.prompt("region (cn or ai)")
        return _normalize_region(str(entered or ""))
    print_error("Official login requires --region cn or --region ai")
    raise typer.Exit(1)


def _browser_login(origin: str, no_open: bool) -> None:
    try:
        saved = run_browser_login(
            origin=resolve_auth_origin(origin),
            client_id=client_id_for_current_profile(),
            open_browser=not no_open,
        )
    except BrowserAuthError as exc:
        print_error(str(exc))
        raise typer.Exit(1)
    # API 档在配置里存为 auto；`use api` 是同一档的别名。
    save_config(api_key=saved["api_key"], base_url=saved["base_url"], active_mode="auto")
    print_success(f"Authenticated. Key + base_url saved to {CONFIG_FILE}")
    console.print(f"base_url={saved['base_url']}")
    console.print("active_mode=auto")


def login(
    url: Optional[str] = typer.Option(None, "--url", help="Private base URL, or an official site URL to authorize there."),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="Private deployment API key. Official login no longer accepts a pasted key."),
    region: Optional[str] = typer.Option(
        None,
        "--region",
        help="Official site for browser login: cn or ai. Required when not interactive and --url is omitted.",
    ),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open the authorization page"),
):
    """Save SoMark credentials. Official login picks a site, then uses browser OAuth into the API tier."""
    if url is None:
        if api_key is not None:
            print_error("官网登录已改为浏览器授权，不要再粘贴 API Key。")
            raise typer.Exit(1)
        _browser_login(_origin_from_region(_resolve_region(region)), no_open)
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
        save_config(active_mode="oxr")
        print_success("Switched active_mode to oxr")
        console.print("active_mode=oxr")
        return

    if kind == "official":
        if api_key is not None:
            print_error("官网登录已改为浏览器授权，不要再粘贴 API Key。")
            raise typer.Exit(1)
        _browser_login(origin_for_official_url(target), no_open)
        return

    key = _read_secret(api_key, allow_empty=True)
    save_config(private_base_url=target, active_mode="private")
    if key:
        save_config(private_api_key=key)
        note = "URL + API key"
    else:
        clear_config("private_api_key")
        save_config(private_api_key="")
        note = "URL only（已清除 API key）"
    print_success(f"Private deployment saved ({note}) → {CONFIG_FILE}")
    console.print("active_mode=private")

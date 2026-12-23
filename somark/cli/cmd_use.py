from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

import typer

from somark._config import (
    get_config_value,
    is_official_api_host,
    oxr_base_url,
    resolve_config,
    write_pair,
)
from somark.cli._locale import default_region
from somark.cli._output import console, print_error, print_success
from somark.cli._reset import reset_saved_auth, warn_held_env
from somark.cli._session import site_from_stored
import somark.cli._runtime as runtime

VALID_MODES = ("api", "oxr", "private")


def env_base_url() -> Optional[str]:
    """环境变量里仍生效的地址。切换服务后被停用的原值不算。"""
    from somark._config import env_value

    return env_value("SOMARK_BASE_URL") or env_value("SOMARK_API_BASE_URL")


def _site() -> str:
    """OXR Free API 按站点选入口：登录的站点，其次配置里的官方 API 地址，最后按本机语言。"""
    session_site = site_from_stored(get_config_value("session_site"))
    if session_site in ("cn", "global"):
        return session_site
    saved = str(get_config_value("base_url") or "").strip()
    if is_official_api_host(saved):
        return "global" if (urlparse(saved).hostname or "").lower().endswith("somark.ai") else "cn"
    return default_region()


def use(
    mode: Optional[str] = typer.Argument(
        None,
        help="Tier to use: api | oxr | private. Omit to show the current one.",
    ),
):
    """Switch among api / oxr / private, or show the current tier. Switching drops the login, address and key."""
    try:
        cfg = resolve_config()
    except ValueError as exc:
        print_error(str(exc))
        raise typer.Exit(1)
    current = cfg["active_mode"]
    if mode is None:
        console.print(f"active_mode={current}")
        console.print(f"base_url={cfg.get('base_url') or '(not set)'}")
        return

    mode = mode.strip().lower()
    if mode not in VALID_MODES:
        print_error(f"Unknown mode '{mode}'. Use: api | oxr | private")
        raise typer.Exit(1)
    if mode == current:
        if mode == "api" and runtime.load_saved_session() is None and not cfg.get("api_key"):
            print_error("SoMark API key not configured. Run: somark login")
            raise typer.Exit(1)
        print_success(f"Already using {mode}")
        console.print(f"active_mode={mode}")
        return

    # 切换服务：先记住 OXR Free API 该用哪个站点，再丢掉登录、地址和 Key。环境变量里原来的值同时停用。
    site = _site()
    reset_saved_auth()
    if mode == "oxr":
        write_pair(oxr_base_url(site))
        print_success(f"Switched to {mode}")
        console.print(f"active_mode={mode}")
        warn_held_env()
        return
    if mode == "private":
        print_error("Private deployment not configured. Run: somark login --url https://your-host/api/v1")
        warn_held_env()
        raise typer.Exit(1)
    print_error("Switched to api. The previous login was cleared. Run: somark login")
    warn_held_env()
    raise typer.Exit(1)

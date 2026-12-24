"""Drop the saved login when the tier or the site changes."""

from __future__ import annotations

from somark._config import LEGACY_TIER_KEYS, clear_config, get_config_value, held_env_names, hold_env
from somark.cli._browser_auth import client_id_for_current_profile
from somark.cli._locale import tr
from somark.cli._output import console
from somark.cli._session import SessionStore, SessionStoreError
from somark.cli._session_http import origin_for_site, revoke


def _revoke_post(url: str, body: dict):
    import httpx

    try:
        response = httpx.post(url, json=body, timeout=30.0)
        payload = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        return 0, {}
    return response.status_code, payload


def end_saved_sessions() -> None:
    """Revoke and delete every saved login for this application. The config file's key and address stay."""
    if not get_config_value("session_site"):
        clear_config("session_site", "session_client_id")
        return
    client_id = str(get_config_value("session_client_id") or "") or client_id_for_current_profile()
    try:
        store = SessionStore()
    except SessionStoreError:
        clear_config("session_site", "session_client_id")
        return
    for site in ("cn", "global"):
        try:
            session = store.load(site, client_id)
        except SessionStoreError:
            continue
        if session is None:
            continue
        revoke(origin_for_site(site), session, _revoke_post)
        try:
            store.delete(site, client_id)
        except SessionStoreError:
            pass
    clear_config("session_site", "session_client_id")


def reset_saved_auth() -> None:
    """A tier or site switch: the old login, address and key are gone, and the current env values stop counting."""
    end_saved_sessions()
    hold_env()
    clear_config("api_key", "base_url", *LEGACY_TIER_KEYS)


def warn_held_env() -> None:
    names = held_env_names()
    if not names:
        return
    listed = ", ".join(names)
    console.print(
        tr(
            f"已忽略以下环境变量的原值：{listed}。如需继续使用，请更新其值。",
            f"The previous values of these environment variables are now ignored. Change or unset them to use them again: {listed}",
        )
    )

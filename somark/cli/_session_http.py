"""刷新、撤销，以及解析请求在访问令牌失效后续期一次。"""
from __future__ import annotations

import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

import httpx

from somark._config import CONFIG_DIR
from somark._exceptions import SessionExpired
from somark.cli._browser_auth import ORIGIN_AI, ORIGIN_CN, resolve_auth_origin
from somark.cli._locale import tr
from somark.cli._session import Session, SessionStore


def origin_for_site(site: str) -> str:
    """刷新、撤销用的授权域。本机联调时跟登录一样遵循 SOMARK_AUTH_ORIGIN。"""
    return resolve_auth_origin(ORIGIN_AI if site == "ai" else ORIGIN_CN)


def _expired() -> str:
    return tr(
        "应用授权已失效，请重新运行 somark login",
        "The application authorization is no longer valid. Run somark login again.",
    )


def _data(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise SessionExpired(_expired())
    data = payload.get("data")
    if payload.get("code") not in (0, None) or not isinstance(data, dict):
        raise SessionExpired(_expired())
    return data


def refresh(origin: str, session: Session, store: SessionStore, post: Callable, lock) -> Session:
    with lock:
        current = store.load(session.site, session.client_id) or session
        if current.refresh_token != session.refresh_token:
            return current
        status, payload = post(
            f"{origin.rstrip('/')}/api/v2/integration_auth/refresh",
            {"client_id": current.client_id, "refresh_token": current.refresh_token},
        )
        if status != 200:
            raise SessionExpired(_expired())
        data = _data(payload)
        updated = replace(
            current,
            access_token=str(data["access_token"]),
            refresh_token=str(data["refresh_token"]),
            access_expires_at=time.time() + int(data.get("expires_in") or 900),
        )
        store.save(updated)
        return updated


def revoke(origin: str, session: Session, post: Callable) -> bool:
    try:
        status, payload = post(
            f"{origin.rstrip('/')}/api/v2/integration_auth/revoke",
            {"client_id": session.client_id, "refresh_token": session.refresh_token},
        )
    except Exception:
        return False
    return status == 200 and isinstance(payload, dict) and payload.get("code") in (0, None)


class FileLock:
    """跨进程独占锁。锁文件里没有令牌。"""

    def __init__(self, path: Path):
        self.path = path
        self._fh = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+b")
        if os.name == "nt":
            import msvcrt

            if self._fh.seek(0, os.SEEK_END) == 0:
                self._fh.write(b"\0")
                self._fh.flush()
            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *args):
        if self._fh is None:
            return
        if os.name == "nt":
            import msvcrt

            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        self._fh.close()
        self._fh = None


def lock_for(session: Session) -> FileLock:
    safe = f"{session.site}-{session.client_id}".replace("/", "-")
    return FileLock(CONFIG_DIR / f"refresh-{safe}.lock")


def _default_post(url: str, body: dict):
    try:
        response = httpx.post(url, json=body, timeout=30.0)
        payload = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        return 0, {}
    return response.status_code, payload


def attach_session(http, session: Session, store: SessionStore, post: Optional[Callable] = None, lock=None) -> None:
    origin = origin_for_site(session.site)
    held = lock or lock_for(session)
    sender = post or _default_post

    def supplier() -> str:
        current = store.load(session.site, session.client_id) or session
        if current.access_expires_at - time.time() < 30:
            current = refresh(origin, current, store, sender, held)
        return current.access_token

    def recover() -> None:
        current = store.load(session.site, session.client_id) or session
        refresh(origin, current, store, sender, held)

    http.api_key = None
    http.request_blocked = None
    http.bearer_supplier = supplier
    http.recover_auth = recover
    http.expired_message = _expired

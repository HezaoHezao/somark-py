"""刷新、撤销，以及解析请求在访问令牌失效后续期一次。"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

import httpx

from somark._config import CONFIG_DIR
from somark._exceptions import SessionExpired, TimeoutError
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


def _lock_timeout() -> str:
    return tr(
        "等待其他 somark 进程续期应用授权超时，请稍后重试",
        "Timed out waiting for another somark process to renew the application authorization. Try again later.",
    )


class FileLock:
    """跨进程独占锁，同一进程里的多个线程之间也互斥。锁文件里没有令牌。

    批量解析在线程池里并发发请求，所有线程共用 attach_session 里的同一个实例。
    所以先拿进程内的线程锁、再拿文件锁：文件句柄只有持有线程锁的线程会碰。
    文件锁用非阻塞方式轮询到超时为止（Windows 的 LK_LOCK 只重试约 10 秒就抛错）。
    """

    def __init__(self, path: Path, timeout: float = 60.0):
        self.path = path
        self.timeout = timeout
        self._thread_lock = threading.Lock()
        self._fh = None

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        if not self._thread_lock.acquire(timeout=self.timeout):
            raise TimeoutError(_lock_timeout())
        try:
            self._fh = self._lock_file(deadline)
        except BaseException:
            self._thread_lock.release()
            raise
        return self

    def _lock_file(self, deadline: float):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                if fh.seek(0, os.SEEK_END) == 0:
                    fh.write(b"\0")
                    fh.flush()

                def attempt() -> None:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                def attempt() -> None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            while True:
                try:
                    attempt()
                    return fh
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(_lock_timeout())
                    time.sleep(0.05)
        except BaseException:
            fh.close()
            raise

    def __exit__(self, *args):
        fh, self._fh = self._fh, None
        try:
            if fh is not None:
                try:
                    if os.name == "nt":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                finally:
                    fh.close()
        finally:
            self._thread_lock.release()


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

    def recover(rejected: Optional[str] = None) -> None:
        current = store.load(session.site, session.client_id) or session
        if rejected and current.access_token != rejected:
            # 并发的另一个请求已经续期过了：直接用新令牌重发，不再多轮换一次刷新令牌
            return
        refresh(origin, current, store, sender, held)

    http.api_key = None
    http.request_blocked = None
    http.bearer_supplier = supplier
    http.recover_auth = recover
    http.expired_message = _expired

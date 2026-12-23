"""CLI 会话。令牌只进系统凭据库，不进配置文件。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Callable, Optional, Protocol

from somark.cli._locale import tr

SERVICE = "somark-cli"


def stored_site(site: str) -> str:
    """站点写进凭据库和配置文件（session_site）时的名称。旧版本把海外站写成 ai，沿用它，已有的登录才能继续用。"""
    return "ai" if site == "global" else site


def site_from_stored(value: object) -> str:
    """凭据库或配置文件里的站点名称还原成 cn / global。"""
    text = str(value or "").strip()
    return "global" if text == "ai" else text


class SessionStoreError(Exception):
    pass


class KeyringBackend(Protocol):
    def get_password(self, service: str, user: str) -> Optional[str]: ...

    def set_password(self, service: str, user: str, password: str) -> None: ...

    def delete_password(self, service: str, user: str) -> None: ...


@dataclass
class Session:
    site: str
    client_id: str
    session_id: int
    account_label: str
    project_id: str
    project_name: str
    base_url: str
    access_token: str
    refresh_token: str
    access_expires_at: float
    session_expires_at: float
    configured_at: float

    def dump(self) -> str:
        # Windows 凭据管理器单条上限 2560 字节（UTF-16，约 1280 个字符）。默认的
        # ensure_ascii 会把每个汉字转义成 6 个字符，项目名稍长就超限，
        # 表现为"授权成功但保存失败"。保留原字符，一个汉字只占一个字符。
        return json.dumps({**asdict(self), "site": stored_site(self.site)}, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def load_json(cls, raw: str) -> Optional["Session"]:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        if not payload.get("access_token") or not payload.get("refresh_token"):
            return None
        try:
            return cls(
                site=site_from_stored(payload["site"]),
                client_id=str(payload["client_id"]),
                session_id=int(payload["session_id"]),
                account_label=str(payload["account_label"]),
                project_id=str(payload["project_id"]),
                project_name=str(payload["project_name"]),
                base_url=str(payload["base_url"]).rstrip("/"),
                access_token=str(payload["access_token"]),
                refresh_token=str(payload["refresh_token"]),
                access_expires_at=float(payload["access_expires_at"]),
                session_expires_at=float(payload["session_expires_at"]),
                configured_at=float(payload["configured_at"]),
            )
        except (TypeError, ValueError):
            return None


def _usable(backend) -> bool:
    """keyring 找不到可用后端时不会报错，而是退到 fail.Keyring（读写都抛 NoKeyringError）、
    丢弃一切写入的 null.Keyring，或者一个没有任何子后端的 ChainerBackend。都按"凭据库不可用"处理。"""
    try:
        from keyring.backends import chainer, fail, null
    except Exception:
        return True
    if isinstance(backend, (fail.Keyring, null.Keyring)):
        return False
    if isinstance(backend, chainer.ChainerBackend):
        try:
            return len(backend.backends) > 0
        except Exception:
            return False
    return True


def _open_keyring() -> Optional[KeyringBackend]:
    try:
        import keyring
    except Exception:
        return None
    try:
        backend = keyring.get_keyring()
    except Exception:
        return None
    return backend if _usable(backend) else None


def _unavailable(exc: BaseException) -> "SessionStoreError":
    detail = str(exc).strip()
    base = tr("系统凭据库不可用", "The system credential store is unavailable")
    return SessionStoreError(f"{base}: {detail}" if detail else base)


def _is_missing_entry(exc: BaseException) -> bool:
    try:
        from keyring.errors import PasswordDeleteError
    except Exception:
        return False
    return isinstance(exc, PasswordDeleteError)


_MISSING = object()


class SessionStore:
    def __init__(self, backend: Optional[KeyringBackend] = _MISSING):
        if backend is _MISSING:
            backend = _open_keyring()
        if backend is None:
            raise SessionStoreError(tr("系统凭据库不可用", "The system credential store is unavailable"))
        self.backend = backend

    def _user(self, site: str, client_id: str) -> str:
        return f"{stored_site(site)}:{client_id}"

    # 凭据库的任何异常（被锁、无后端、系统调用失败）都转成 SessionStoreError，
    # 调用方只需处理这一种，不会把 keyring 的 traceback 漏给用户。
    def save(self, session: Session) -> None:
        try:
            self.backend.set_password(SERVICE, self._user(session.site, session.client_id), session.dump())
        except Exception as exc:
            raise _unavailable(exc) from exc

    def load(self, site: str, client_id: str) -> Optional[Session]:
        try:
            raw = self.backend.get_password(SERVICE, self._user(site, client_id))
        except Exception as exc:
            raise _unavailable(exc) from exc
        if not raw:
            return None
        session = Session.load_json(raw)
        if session is None:
            self.delete(site, client_id)
        return session

    def delete(self, site: str, client_id: str) -> None:
        try:
            self.backend.delete_password(SERVICE, self._user(site, client_id))
        except Exception as exc:
            if _is_missing_entry(exc):
                return
            raise _unavailable(exc) from exc


def note_seen_api_key(source: str, value: str, now: float, read: Callable[[str], Optional[str]], write: Callable[[str, str], None]) -> float:
    """值没变就沿用上次时间；值变了才把时间更新为 now。配置里只写哈希。"""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    hash_key = f"api_key_seen_{source}"
    at_key = f"api_key_seen_at_{source}"
    previous = read(hash_key)
    seen_at = read(at_key)
    if previous == digest and seen_at not in (None, ""):
        return float(seen_at)
    write(hash_key, digest)
    write(at_key, str(now))
    return float(now)

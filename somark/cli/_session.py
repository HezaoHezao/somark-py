"""CLI 会话。令牌只进系统凭据库，不进配置文件。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Callable, Optional, Protocol

from somark.cli._locale import tr

SERVICE = "somark-cli"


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
        return json.dumps(asdict(self), separators=(",", ":"))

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
                site=str(payload["site"]),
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


def _open_keyring() -> Optional[KeyringBackend]:
    try:
        import keyring
    except Exception:
        return None
    try:
        return keyring.get_keyring()
    except Exception:
        return None


_MISSING = object()


class SessionStore:
    def __init__(self, backend: Optional[KeyringBackend] = _MISSING):
        if backend is _MISSING:
            backend = _open_keyring()
        if backend is None:
            raise SessionStoreError(tr("系统凭据库不可用", "The system credential store is unavailable"))
        self.backend = backend

    def _user(self, site: str, client_id: str) -> str:
        return f"{site}:{client_id}"

    def save(self, session: Session) -> None:
        self.backend.set_password(SERVICE, self._user(session.site, session.client_id), session.dump())

    def load(self, site: str, client_id: str) -> Optional[Session]:
        raw = self.backend.get_password(SERVICE, self._user(site, client_id))
        if not raw:
            return None
        session = Session.load_json(raw)
        if session is None:
            self.delete(site, client_id)
        return session

    def delete(self, site: str, client_id: str) -> None:
        self.backend.delete_password(SERVICE, self._user(site, client_id))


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

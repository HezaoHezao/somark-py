"""授权请求里的设备或实例名，以及本机的设备编号。

device_id 是本机第一次登录时生成的随机编号，存在配置文件里，不含任何机器信息。
后端用它认出「同一台设备上的同一个应用又登录了一次」，覆盖原有授权而不是另加一条。
"""
from __future__ import annotations

import re
import uuid
from typing import Callable, Mapping, Optional

SEND_DEVICE_ID = True
_HEX_ID = re.compile(r"^[0-9a-f]{32}$")


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = "".join(ch for ch in str(value).strip() if ch.isprintable() and ch != "\x7f")
    text = text[:64]
    return text or None


def resolve_device_label(cli_value: Optional[str], env: Mapping[str, str], saved: Optional[str], node: Optional[str]) -> Optional[str]:
    env_value = env.get("SOMARK_DEVICE_LABEL") if env else None
    for item in (cli_value, env_value, saved, node):
        cleaned = _clean(item)
        if cleaned:
            return cleaned
    return None


def get_or_create_device_id(read: Callable[[str], Optional[str]], write: Callable[[str, str], None]) -> str:
    current = read("device_id")
    if isinstance(current, str) and _HEX_ID.fullmatch(current):
        return current
    created = uuid.uuid4().hex
    write("device_id", created)
    return created


def current_device_label(cli_value: Optional[str]) -> Optional[str]:
    import os
    import platform

    from somark._config import get_config_value

    return resolve_device_label(cli_value, os.environ, get_config_value("device_label"), platform.node())


def build_request_body(
    client_id: str,
    device_label: Optional[str],
    device_id: Optional[str],
    send_device_id: bool = SEND_DEVICE_ID,
) -> dict:
    body = {"client_id": client_id, "authorization_mode": "project"}
    if device_label:
        body["device_label"] = device_label
    if send_device_id and device_id:
        body["device_id"] = device_id
    return body

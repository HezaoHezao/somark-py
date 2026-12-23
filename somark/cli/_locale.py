"""按本机语言环境决定默认站点和终端提示语言。中文环境使用国内站，其他使用海外站。"""
from __future__ import annotations

import locale
import os
import sys
from typing import Callable, Mapping, Optional

_ENV_ORDER = ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG")
_CHINESE_PRIMARY_LANG_ID = 0x04


def _is_chinese_tag(tag: str) -> bool:
    return tag.strip().lower().replace("_", "-").startswith("zh")


def _env_tag(env: Mapping[str, str]) -> Optional[str]:
    for name in _ENV_ORDER:
        value = str(env.get(name) or "").strip()
        if name == "LANGUAGE":
            value = value.split(":")[0].strip()
        if not value or value.upper() in {"C", "POSIX"} or value.upper().startswith("C."):
            continue
        return value
    return None


def _windows_ui_is_chinese() -> Optional[bool]:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:
        return None
    return (lang_id & 0x3FF) == _CHINESE_PRIMARY_LANG_ID


def _system_locale() -> Optional[str]:
    try:
        return locale.getlocale()[0]
    except (ValueError, TypeError):
        return None


def detect_language(
    env: Optional[Mapping[str, str]] = None,
    windows_ui_is_chinese: Optional[Callable[[], Optional[bool]]] = None,
    system_locale: Optional[Callable[[], Optional[str]]] = None,
) -> str:
    """返回 zh 或 en。SOMARK_LANG 可强制指定。识别不出来时按中文处理（沿用原来的国内站默认）。"""
    source = os.environ if env is None else env
    forced = str(source.get("SOMARK_LANG") or "").strip()
    if forced:
        return "zh" if _is_chinese_tag(forced) else "en"
    tag = _env_tag(source)
    if tag:
        return "zh" if _is_chinese_tag(tag) else "en"
    win = (windows_ui_is_chinese or _windows_ui_is_chinese)()
    if win is not None:
        return "zh" if win else "en"
    system = (system_locale or _system_locale)()
    if system:
        return "zh" if _is_chinese_tag(system) else "en"
    return "zh"


def is_english() -> bool:
    return detect_language() == "en"


def tr(zh: str, en: str) -> str:
    """终端提示：中文环境返回中文，其他返回英文。"""
    return en if is_english() else zh


def default_region() -> str:
    return "global" if is_english() else "cn"


SITE_URLS = {"cn": "https://somark.cn", "global": "https://somark.ai"}


def region_hint(region: str) -> str:
    """自动选站之后的说明，里面带切换到另一个站的命令。"""
    other = "global" if region == "cn" else "cn"
    if is_english():
        names = {"cn": "China site", "global": "global site"}
        return (
            f"Using the {names[region]} ({SITE_URLS[region]}), chosen from this machine's language.\n"
            f"To use the {names[other]} ({SITE_URLS[other]}) instead, run: somark login --region {other}"
        )
    names = {"cn": "国内站", "global": "海外站"}
    return (
        f"已根据系统语言选择{names[region]}（{SITE_URLS[region]}）。\n"
        f"如需使用{names[other]}（{SITE_URLS[other]}），请运行：somark login --region {other}"
    )

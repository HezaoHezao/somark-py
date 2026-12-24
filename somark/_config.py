from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Optional
from urllib.parse import urlparse

# 国内站（默认）；海外站见 OFFICIAL_REGION_BASE_URLS["global"]
DEFAULT_BASE_URL = "https://somark.cn/api/v1"
# OXR Free API：国内站和海外站各一个入口
OXR_BASE_URLS = {
    "cn": "https://free-oxr.somark.cn/api/v1",
    "global": "https://free-oxr.somark.ai/api/v1",
}
OXR_DEFAULT_BASE_URL = OXR_BASE_URLS["cn"]
OFFICIAL_REGION_BASE_URLS = {
    "cn": "https://somark.cn/api/v1",
    "global": "https://somark.ai/api/v1",
}
OFFICIAL_REGION_WORKBENCH = {
    "cn": "https://somark.cn/workbench/apikey",
    "global": "https://somark.ai/Studio/apikey",  # 大写 S：海外站只对 /Studio 开头的路径检查登录
}
DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_RETRIES = 2
# Hard limits of the OXR Free API (client-side guard; do not silently truncate)
OXR_MAX_FILE_BYTES = 10 * 1024 * 1024
OXR_MAX_PAGES = 20
# OXR 官方文件格式（8 种）；Office 等完整格式仅 api/private
OXR_ALLOWED_SUFFIXES = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
}
CONFIG_DIR = Path.home() / ".somark"
CONFIG_FILE = CONFIG_DIR / "config.toml"
_ACTIVE_PROFILE: Optional[str] = None


def _pdf_page_count(path: Path) -> Optional[int]:
    try:
        import sopdf
    except ImportError:
        return None
    try:
        with sopdf.open(str(path)) as doc:
            return len(doc.pages)
    except Exception:
        return None


def enforce_oxr_input_limits(files: list[str]) -> None:
    """Refuse a parse on the OXR Free API when a file exceeds its limits (no silent truncation)."""
    from somark._exceptions import FileTooLargeError, UnsupportedFileError

    for raw in files:
        path = Path(raw)
        if not path.exists():
            from somark._exceptions import InvalidParamError

            raise InvalidParamError(f"File not found: {path}")
        suffix = path.suffix.lower()
        if not suffix or suffix not in OXR_ALLOWED_SUFFIXES:
            raise UnsupportedFileError(
                f"The OXR Free API does not support '{suffix or '(no suffix)'}'. "
                "Run: somark login  (or somark login --url <private-base> for a private deployment).",
                code=1104,
            )
        size = path.stat().st_size
        if size > OXR_MAX_FILE_BYTES:
            mb = size / (1024 * 1024)
            raise FileTooLargeError(
                f"The OXR Free API limit is 10 MB / 20 pages; file is {mb:.2f} MB. "
                "Refuse to parse (will not truncate). Run: somark login",
                code=1132,
            )
        if suffix == ".pdf":
            pages = _pdf_page_count(path)
            if pages is None:
                raise FileTooLargeError(
                    "The OXR Free API limit is 10 MB / 20 pages; could not confirm the PDF page count. "
                    "Refuse to parse. Run: somark login",
                    code=1132,
                )
            if pages > OXR_MAX_PAGES:
                raise FileTooLargeError(
                    f"The OXR Free API limit is 10 MB / 20 pages; PDF has {pages} pages. "
                    "Refuse to parse (will not truncate). Run: somark login",
                    code=1132,
                )


_PROFILE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def config_file_for_profile(profile: Optional[str] = None) -> Path:
    if not profile or profile == "default":
        return CONFIG_DIR / "config.toml"
    if _PROFILE_NAME.fullmatch(profile) is None:
        raise ValueError(
            f'Invalid profile "{profile}". Use only letters, numbers, "_" and "-".'
        )
    root = CONFIG_DIR.resolve()
    path = (root / "profiles" / f"{profile}.toml").resolve()
    if path.parent != (root / "profiles"):
        raise ValueError(f'Invalid profile "{profile}". Path must stay inside {root}.')
    return path


def set_active_profile(profile: Optional[str]) -> Path:
    global CONFIG_FILE, _ACTIVE_PROFILE
    path = config_file_for_profile(profile)
    _ACTIVE_PROFILE = profile if profile and profile != "default" else None
    CONFIG_FILE = path
    return CONFIG_FILE


def get_active_profile() -> Optional[str]:
    return _ACTIVE_PROFILE


ConfigParser = Callable[[Any], Any]
ConfigValidator = Callable[[str, Any], None]
ConfigMasker = Callable[[str], str]
ConfigFormatter = Callable[[Any], str]


@dataclass(frozen=True)
class ConfigEntry:
    key: str
    env_var: str
    option_key: str
    default: Any
    parser: ConfigParser
    validator: ConfigValidator
    masker: ConfigMasker
    formatter: ConfigFormatter
    show_when_unset: bool


def _parse_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    return str(value)


def _parse_str(value: Any) -> str:
    return str(value)


def _parse_float(value: Any) -> float:
    return float(value)


def _parse_int(value: Any) -> int:
    return int(value)


def _validate_any(_key: str, _value: Any) -> None:
    return None


def _validate_base_url(key: str, value: Any) -> None:
    if value is not None and not str(value).startswith(("http://", "https://")):
        raise ValueError(f'Invalid {key} "{value}". Must start with http:// or https://')


def _mask_identity(value: str) -> str:
    return value


def _mask_api_key(value: str) -> str:
    return f"{value[:4]}...{value[-4:]}" if len(value) > 8 else "***"


def _format_default(value: Any) -> str:
    return str(value)


def _format_float(value: Any) -> str:
    numeric = float(value)
    return str(int(numeric)) if numeric.is_integer() else str(numeric)


CONFIG_SCHEMA: tuple[ConfigEntry, ...] = (
    ConfigEntry(
        key="api_key",
        env_var="SOMARK_API_KEY",
        option_key="api_key",
        default=None,
        parser=_parse_optional_str,
        validator=_validate_any,
        masker=_mask_api_key,
        formatter=_format_default,
        show_when_unset=False,
    ),
    ConfigEntry(
        key="base_url",
        env_var="SOMARK_BASE_URL",
        option_key="base_url",
        default=DEFAULT_BASE_URL,
        parser=_parse_str,
        validator=_validate_base_url,
        masker=_mask_identity,
        formatter=_format_default,
        show_when_unset=True,
    ),
    ConfigEntry(
        key="timeout",
        env_var="SOMARK_TIMEOUT",
        option_key="timeout",
        default=DEFAULT_TIMEOUT,
        parser=_parse_float,
        validator=_validate_any,
        masker=_mask_identity,
        formatter=_format_float,
        show_when_unset=True,
    ),
    ConfigEntry(
        key="max_retries",
        env_var="SOMARK_MAX_RETRIES",
        option_key="max_retries",
        default=DEFAULT_MAX_RETRIES,
        parser=_parse_int,
        validator=_validate_any,
        masker=_mask_identity,
        formatter=_format_default,
        show_when_unset=True,
    ),
    *(
        ConfigEntry(
            key=key,
            env_var="",
            option_key=key,
            default=None,
            parser=_parse_optional_str,
            validator=_validate_any,
            masker=_mask_identity,
            formatter=_format_default,
            show_when_unset=False,
        )
        for key in (
            "device_id",
            "device_label",
            "session_site",
            "session_client_id",
            "api_key_seen_env",
            "api_key_seen_at_env",
            "api_key_seen_file",
            "api_key_seen_at_file",
        )
    ),
)

CONFIG_SCHEMA_BY_KEY = {entry.key: entry for entry in CONFIG_SCHEMA}
VALID_CONFIG_KEYS = set(CONFIG_SCHEMA_BY_KEY)


def _load_toml_config() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        import toml

        return toml.load(CONFIG_FILE)
    except Exception:
        return {}


def _resolve_entry(
    entry: ConfigEntry,
    *,
    explicit_options: dict[str, Any],
    file_cfg: dict,
) -> tuple[Any, str]:
    if entry.option_key in explicit_options and explicit_options[entry.option_key] is not None:
        raw_value = explicit_options[entry.option_key]
        source = "explicit"
    elif entry.env_var and os.environ.get(entry.env_var):
        raw_value = os.environ[entry.env_var]
        source = "env"
    elif entry.key == "base_url" and os.environ.get("SOMARK_API_BASE_URL"):
        raw_value = os.environ["SOMARK_API_BASE_URL"]
        source = "env"
    elif file_cfg.get(entry.key) is not None:
        raw_value = file_cfg[entry.key]
        source = "file"
    else:
        raw_value = entry.default
        source = "default"

    value = entry.parser(raw_value)
    entry.validator(entry.key, value)
    return value, source


def _blank(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


OFFICIAL_API_HOSTS = {
    "somark.cn",
    "www.somark.cn",
    "somark.ai",
    "www.somark.ai",
    "somark.tech",
    "www.somark.tech",
}


def is_oxr_endpoint(url: Optional[str]) -> bool:
    return (url or "").strip().rstrip("/") in OXR_BASE_URLS.values()


def is_official_api_host(url: Optional[str]) -> bool:
    text = str(url or "").strip()
    return text.startswith("https://") and _host_of(text) in OFFICIAL_API_HOSTS


def _plaintext_official(url: Optional[str]) -> bool:
    text = str(url or "").strip()
    return bool(text) and _host_of(text) in OFFICIAL_API_HOSTS and not text.startswith("https://")


def _kind_or_none(url: str) -> Optional[str]:
    try:
        return classify_destination(url)
    except ValueError:
        return None


def classify_destination(url: str) -> str:
    """Return official, oxr, or private. Empty and non-http values are rejected."""
    text = str(url or "").strip()
    if not text.startswith(("http://", "https://")):
        raise ValueError(f'Invalid base url "{url}". Must start with http:// or https://')
    if is_oxr_endpoint(text):
        return "oxr"
    if _host_of(text) in OFFICIAL_API_HOSTS:
        if not text.startswith("https://"):
            raise ValueError(f'Official API host must use https://: "{url}"')
        return "official"
    return "private"


def allows_missing_api_key(base_url: Optional[str]) -> bool:
    """No user key is valid only for the OXR Free API or a non-official host."""
    if not isinstance(base_url, str):
        return False
    base = base_url.strip()
    if not base:
        return False
    if is_oxr_endpoint(base):
        return True
    return not is_official_api_host(base)


AUTO_LOGIN_HINT = "The official SoMark API needs a login or an API key. Run: somark login"
OFFICIAL_HTTPS_HINT = "official host must use https://"
# 旧分支写过的服务模式字段。现在只认 base_url 和 api_key 这一对，切换和 logout 时一并删掉
LEGACY_TIER_KEYS = ("active_mode", "private_base_url", "private_api_key")


def _origin(url: str) -> tuple:
    parsed = urlparse(str(url or "").strip())
    scheme = (parsed.scheme or "").lower()
    try:
        port = parsed.port or {"https": 443, "http": 80}.get(scheme)
    except ValueError:
        port = None
    return scheme, (parsed.hostname or "").lower(), port


def _key_follows(configured: Optional[str], target: str) -> bool:
    """配置的 Key 能否跟着这次另给的地址走。

    没配地址的 Key 和 0.1.0 一样跟着走。配了地址的只跟到同一处：同源，或两边都是官方 API。
    """
    if not configured:
        return True
    if _kind_or_none(configured) == "official" and _kind_or_none(target) == "official":
        return True
    return _origin(configured) == _origin(target)


# 切换服务或站点时记下这些变量当时的值。值不变就不再当作配置，用户改过之后才重新生效。
ENV_HOLD_NAMES = ("SOMARK_API_KEY", "SOMARK_BASE_URL", "SOMARK_API_BASE_URL")


def _hold_path() -> Path:
    return CONFIG_DIR / "env-hold.json"


def _read_hold() -> dict:
    path = _hold_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_hold(data: dict) -> None:
    path = _hold_path()
    if not data:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hold_env(*names: str) -> None:
    """停用这些环境变量里现在的值。没写名字就停用地址和 Key。"""
    current = _read_hold()
    for name in names or ENV_HOLD_NAMES:
        raw = os.environ.get(name, "")
        if str(raw).strip():
            current[name] = _digest(str(raw))
        else:
            current.pop(name, None)
    _write_hold(current)


def env_value(name: str) -> Optional[str]:
    """环境变量的值。切换服务或站点时记下的原值返回 None，直到用户改掉或删掉它。"""
    raw = os.environ.get(name, "")
    text = str(raw).strip()
    held = _read_hold()
    digest = held.get(name)
    if not isinstance(digest, str):
        return text or None
    if text and digest == _digest(str(raw)):
        return None
    held.pop(name, None)
    _write_hold(held)
    return text or None


def held_env_names() -> list[str]:
    """仍被停用的环境变量名。"""
    names = []
    for name in ENV_HOLD_NAMES:
        raw = os.environ.get(name, "")
        if str(raw).strip() and env_value(name) is None and str(raw).strip():
            names.append(name)
    return names


def _configured_pair(
    file_cfg: dict, explicit_url: Optional[str] = None,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Resolve the destination before deciding whether a configured key belongs to it."""
    file_url = _blank(file_cfg.get("base_url"))
    configured_url = env_value("SOMARK_BASE_URL") or env_value("SOMARK_API_BASE_URL") or file_url
    url = explicit_url if explicit_url is not None else configured_url
    env_key = env_value("SOMARK_API_KEY")
    key = env_key or _blank(file_cfg.get("api_key"))
    bound_url = configured_url if env_key else (file_url or configured_url)
    if not key or (url and not _key_follows(bound_url, url)):
        return url, None, None
    return url, key, "env" if env_key else "file"


def _apply_pair(
    cfg: dict[str, Any],
    *,
    explicit_api_key: bool,
    explicit_base_url: bool,
    file_cfg: dict,
) -> dict[str, Any]:
    """Use an explicit key only for this call and select the tier by destination."""
    cfg["request_blocked"] = None
    explicit_url = None
    if explicit_base_url:
        explicit_url = str(cfg.get("base_url") or "").strip().rstrip("/")
        classify_destination(explicit_url)
    url, key, source = _configured_pair(file_cfg, explicit_url)
    url = url.rstrip("/") if url else None
    if explicit_api_key:
        key = _blank(cfg.get("api_key"))
        source = "explicit"

    kind = _kind_or_none(url) if url else "official"
    if kind == "oxr":
        cfg.update(active_mode="oxr", base_url=url, api_key=None, api_key_source=None)
        return cfg
    if kind == "private":
        cfg.update(active_mode="private", base_url=url, api_key=key, api_key_source=source if key else None)
        return cfg
    cfg["active_mode"] = "api"
    if kind is None:
        # 配置里的官方 API 地址写成了 http://：不发请求，也不带 Key
        cfg.update(base_url="", api_key=None, api_key_source=None, request_blocked=OFFICIAL_HTTPS_HINT)
        return cfg
    if key:
        cfg.update(base_url=url or DEFAULT_BASE_URL, api_key=key, api_key_source=source)
        return cfg
    # 没有 Key：只能用应用授权。地址跟会话走，除非这次调用另给了地址
    cfg.update(base_url=url if explicit_base_url else "", api_key=None, api_key_source=None, request_blocked=AUTO_LOGIN_HINT)
    return cfg


def resolve_config(
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    timeout: Optional[float] = None,
    max_retries: Optional[int] = None,
) -> dict:
    file_cfg = _load_toml_config()
    explicit_options = {
        "api_key": api_key,
        "base_url": base_url,
        "timeout": timeout,
        "max_retries": max_retries,
    }
    cfg: dict[str, Any] = {}
    for entry in CONFIG_SCHEMA:
        value, _source = _resolve_entry(entry, explicit_options=explicit_options, file_cfg=file_cfg)
        cfg[entry.key] = value
    return _apply_pair(
        cfg,
        explicit_api_key=api_key is not None,
        explicit_base_url=base_url is not None,
        file_cfg=file_cfg,
    )


def has_official_credentials() -> bool:
    """配置的地址和 Key 属于官方 API，并且有 Key。"""
    url, key, _source = _configured_pair(_load_toml_config())
    return bool(key) and (not url or _kind_or_none(url) == "official")


def oxr_base_url(site: str) -> str:
    return OXR_BASE_URLS.get(site, OXR_DEFAULT_BASE_URL)


def write_pair(base_url: Optional[str], api_key: Optional[str] = None) -> None:
    """换一对地址和 Key：先删掉配置文件里原来的，再写新的。没给的就不写。"""
    clear_config("api_key", "base_url", *LEGACY_TIER_KEYS)
    values = {k: v for k, v in {"base_url": base_url, "api_key": api_key}.items() if v}
    if values:
        save_config(**values)


def save_config(**kwargs) -> None:
    import toml

    for key, value in kwargs.items():
        entry = CONFIG_SCHEMA_BY_KEY.get(key)
        if entry is None:
            raise ValueError(f'Unknown config key "{key}". Valid keys: {", ".join(sorted(VALID_CONFIG_KEYS))}')
        if value is not None:
            parsed_value = entry.parser(value)
            entry.validator(key, parsed_value)
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cfg = _load_toml_config()
    cfg.update({k: v for k, v in kwargs.items() if v is not None})
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        toml.dump(cfg, f)
    try:
        CONFIG_FILE.chmod(0o600)
    except OSError:
        pass


def clear_config(*keys: str) -> None:
    import toml

    if not keys:
        return
    cfg = _load_toml_config()
    changed = False
    for key in keys:
        if key in cfg:
            del cfg[key]
            changed = True
    if not changed and not CONFIG_FILE.exists():
        return
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        toml.dump(cfg, f)
    try:
        CONFIG_FILE.chmod(0o600)
    except OSError:
        pass


def get_config_value(key: str) -> Optional[str]:
    cfg = _load_toml_config()
    return cfg.get(key)


def mask_config_value(key: str, value: str) -> str:
    entry = CONFIG_SCHEMA_BY_KEY.get(key)
    if entry is None:
        return value
    return entry.masker(value)


def list_config() -> dict:
    return _load_toml_config()


def list_resolved_config() -> list[dict]:
    file_cfg = _load_toml_config()
    entries = []
    for entry in CONFIG_SCHEMA:
        value, source = _resolve_entry(entry, explicit_options={}, file_cfg=file_cfg)
        if value is None and not entry.show_when_unset:
            continue
        entries.append({"key": entry.key, "value": entry.formatter(value), "source": source})
    return entries

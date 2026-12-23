import os
from unittest.mock import patch

from somark._config import OXR_DEFAULT_BASE_URL, has_official_credentials, resolve_config


def _resolved(**kwargs):
    with patch.dict(os.environ, {}, clear=True):
        return resolve_config(**kwargs)


def _with(env: dict, file_cfg: dict, **kwargs):
    with patch.dict(os.environ, env, clear=True):
        with patch("somark._config._load_toml_config", return_value=file_cfg):
            return resolve_config(**kwargs)


def test_old_private_config_keeps_its_key():
    """0.1.0 的私有化部署配置：base_url 是私有地址，Key 在 api_key。"""
    cfg = _with({}, {"base_url": "https://private.example/api/v1", "api_key": "local-key"})
    assert cfg["active_mode"] == "private"
    assert cfg["base_url"] == "https://private.example/api/v1"
    assert cfg["api_key"] == "local-key"


def test_env_key_goes_to_the_private_address_in_the_config_file():
    cfg = _with({"SOMARK_API_KEY": "local-key"}, {"base_url": "https://private.example/api/v1"})
    assert cfg["base_url"] == "https://private.example/api/v1"
    assert cfg["api_key"] == "local-key"


def test_explicit_api_key_does_not_change_private_host():
    cfg = _with({}, {"base_url": "https://private.example/api/v1", "api_key": "local-key"}, api_key="sk-other")
    assert cfg["base_url"] == "https://private.example/api/v1"
    assert cfg["api_key"] == "sk-other"


def test_explicit_official_address_uses_the_env_key():
    """海外用户：SOMARK_API_KEY 在环境变量里，地址在代码或 --base-url 里。"""
    cfg = _with({"SOMARK_API_KEY": "sk-env"}, {}, base_url="https://somark.ai/api/v1")
    assert cfg["active_mode"] == "api"
    assert cfg["base_url"] == "https://somark.ai/api/v1"
    assert cfg["api_key"] == "sk-env"
    assert not cfg["request_blocked"]


def test_explicit_official_address_uses_the_key_saved_with_another_official_address():
    cfg = _with({}, {"base_url": "https://www.somark.cn/api/v1", "api_key": "sk-file"}, base_url="https://somark.tech/api/v1")
    assert cfg["base_url"] == "https://somark.tech/api/v1"
    assert cfg["api_key"] == "sk-file"


def test_explicit_private_address_uses_a_key_configured_without_an_address():
    """0.1.0：SoMark(base_url=私有地址) 加 SOMARK_API_KEY。"""
    for env, file_cfg in (({"SOMARK_API_KEY": "local-key"}, {}), ({}, {"api_key": "local-key"})):
        cfg = _with(env, file_cfg, base_url="http://10.0.0.5:8080/api/v1")
        assert cfg["active_mode"] == "private"
        assert cfg["base_url"] == "http://10.0.0.5:8080/api/v1"
        assert cfg["api_key"] == "local-key"


def test_explicit_address_on_the_configured_private_origin_keeps_its_key():
    cfg = _with({}, {"base_url": "https://private.example/api/v1", "api_key": "local-key"}, base_url="https://private.example/api/v2")
    assert cfg["api_key"] == "local-key"


def test_a_key_does_not_follow_an_explicit_address_away_from_its_own():
    official = {"base_url": "https://somark.cn/api/v1", "api_key": "sk-official"}
    cfg = _with({}, official, base_url="https://private.example/api/v1")
    assert cfg["active_mode"] == "private"
    assert cfg["api_key"] is None

    private = {"base_url": "https://private.example/api/v1", "api_key": "local-key"}
    for target in ("https://somark.cn/api/v1", "https://other.example/api/v1"):
        cfg = _with({}, private, base_url=target)
        assert cfg["api_key"] is None, target


def test_the_free_tier_of_both_sites_takes_no_key():
    for url in ("https://free-oxr.somark.cn/api/v1", "https://free-oxr.somark.ai/api/v1/"):
        cfg = _with({"SOMARK_API_KEY": "sk-env"}, {"base_url": url})
        assert cfg["active_mode"] == "oxr"
        assert cfg["base_url"] == url.rstrip("/")
        assert cfg["api_key"] is None


def test_legacy_custom_base_url_without_mode_is_not_rewritten_to_oxr():
    file_cfg = {"base_url": "https://old-private.example/api/v1"}
    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value=file_cfg):
            cfg = resolve_config()
    assert cfg["active_mode"] == "private"
    assert cfg["base_url"] == "https://old-private.example/api/v1"
    assert cfg["api_key"] is None
    assert cfg["base_url"] != OXR_DEFAULT_BASE_URL


def test_explicit_key_without_base_url_defaults_to_china():
    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value={}):
            cfg = resolve_config(api_key="sk-x")
    assert cfg["active_mode"] == "api"
    assert cfg["api_key"] == "sk-x"
    assert cfg["base_url"] == "https://somark.cn/api/v1"
    assert not cfg["request_blocked"]


def test_env_key_without_base_url_defaults_to_china():
    with patch.dict(os.environ, {"SOMARK_API_KEY": "sk-env"}, clear=True):
        with patch("somark._config._load_toml_config", return_value={}):
            cfg = resolve_config()
    assert cfg["active_mode"] == "api"
    assert cfg["api_key"] == "sk-env"
    assert cfg["base_url"] == "https://somark.cn/api/v1"
    assert not cfg["request_blocked"]


def test_legacy_file_key_without_base_url_defaults_to_china():
    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value={"api_key": "sk-old"}):
            cfg = resolve_config()
    assert cfg["active_mode"] == "api"
    assert cfg["api_key"] == "sk-old"
    assert cfg["base_url"] == "https://somark.cn/api/v1"
    assert not cfg["request_blocked"]


def test_plaintext_official_url_is_rejected():
    from somark._config import classify_destination

    try:
        classify_destination("http://somark.cn/api/v1")
    except ValueError as exc:
        assert "https://" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_saved_plaintext_official_url_does_not_keep_the_key():
    file_cfg = {"api_key": "sk-x", "base_url": "http://somark.cn/api/v1"}
    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value=file_cfg):
            cfg = resolve_config()
    assert cfg["request_blocked"]
    assert "https://" in cfg["request_blocked"]
    assert "requires an API key" not in cfg["request_blocked"]
    assert cfg["api_key"] is None
    assert cfg["base_url"] in ("", None)


def test_env_plaintext_official_base_url_explains_https():
    with patch.dict(
        os.environ,
        {"SOMARK_API_KEY": "sk-env", "SOMARK_BASE_URL": "http://somark.cn/api/v1"},
        clear=True,
    ):
        with patch("somark._config._load_toml_config", return_value={}):
            cfg = resolve_config()
    assert "https://" in (cfg["request_blocked"] or "")
    assert "requires an API key" not in (cfg["request_blocked"] or "")
    assert cfg["api_key"] is None


def test_sdk_plaintext_official_base_url_still_raises():
    from somark import SoMark

    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value={}):
            try:
                SoMark(api_key="sk-x", base_url="http://somark.cn/api/v1")
            except ValueError as exc:
                assert "https://" in str(exc)
            else:
                raise AssertionError("expected ValueError")


def test_fresh_install_uses_auto():
    with patch.dict(os.environ, {}, clear=True):
        with patch("somark._config._load_toml_config", return_value={}):
            cfg = resolve_config()
    assert cfg["active_mode"] == "api"
    assert cfg["request_blocked"]
    assert cfg["base_url"] in ("", None)
    assert cfg["api_key"] is None


def test_address_overrides_respect_the_saved_key_origin():
    saved = {"base_url": "https://private.example/api/v1", "api_key": "local-key"}
    other = "https://other.example/api/v1"
    for name in ("SOMARK_BASE_URL", "SOMARK_API_BASE_URL"):
        cfg = _with({name: other}, saved)
        assert cfg["base_url"] == other
        assert cfg["api_key"] is None
        assert cfg["api_key_source"] is None
        assert _with({name: other}, saved, base_url=other)["api_key"] is None
        assert _with({name: other}, saved, api_key="explicit")["api_key"] == "explicit"
        assert _with({name: "https://somark.cn/api/v1"}, saved)["api_key"] is None
        with patch.dict(os.environ, {name: "https://somark.cn/api/v1"}, clear=True):
            with patch("somark._config._load_toml_config", return_value=saved):
                assert not has_official_credentials()
        assert _with({name: "https://private.example/api/v2"}, saved)["api_key"] == "local-key"
        assert _with({name: other}, saved, base_url=saved["base_url"])["api_key"] == "local-key"
        assert _with({name: other, "SOMARK_API_KEY": "new-key"}, saved)["api_key"] == "new-key"

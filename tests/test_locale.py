from somark.cli._locale import detect_language, region_hint


def _none():
    return None


def test_somark_lang_forces_language():
    assert detect_language({"SOMARK_LANG": "en", "LANG": "zh_CN.UTF-8"}, _none, _none) == "en"
    assert detect_language({"SOMARK_LANG": "zh-CN", "LANG": "en_US.UTF-8"}, _none, _none) == "zh"


def test_env_locale_decides_language():
    assert detect_language({"LANG": "zh_CN.UTF-8"}, _none, _none) == "zh"
    assert detect_language({"LANG": "en_US.UTF-8"}, _none, _none) == "en"
    assert detect_language({"LC_ALL": "ja_JP.UTF-8", "LANG": "zh_CN.UTF-8"}, _none, _none) == "en"
    assert detect_language({"LANGUAGE": "zh_CN:en"}, _none, _none) == "zh"


def test_c_locale_is_skipped_and_falls_back():
    assert detect_language({"LANG": "C.UTF-8"}, lambda: False, _none) == "en"
    assert detect_language({"LANG": "POSIX"}, lambda: True, _none) == "zh"


def test_windows_ui_language_then_system_locale():
    assert detect_language({}, lambda: True, _none) == "zh"
    assert detect_language({}, lambda: False, _none) == "en"
    assert detect_language({}, _none, lambda: "zh_TW") == "zh"
    assert detect_language({}, _none, lambda: "de_DE") == "en"


def test_unknown_defaults_to_chinese():
    assert detect_language({}, _none, _none) == "zh"


def test_region_hint_names_the_other_site_command(monkeypatch):
    monkeypatch.setenv("SOMARK_LANG", "zh")
    assert "somark login --region global" in region_hint("cn")
    assert "somark login --region cn" in region_hint("global")
    monkeypatch.setenv("SOMARK_LANG", "en")
    assert "somark login --region global" in region_hint("cn")
    assert "China site" in region_hint("cn")

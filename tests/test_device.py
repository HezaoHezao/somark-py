from somark.cli._device import build_request_body, get_or_create_device_id, resolve_device_label


def test_label_prefers_cli_over_env_over_saved_over_node():
    assert resolve_device_label("a", {"SOMARK_DEVICE_LABEL": "b"}, "c", "d") == "a"
    assert resolve_device_label(None, {"SOMARK_DEVICE_LABEL": "b"}, "c", "d") == "b"
    assert resolve_device_label(None, {}, "c", "d") == "c"
    assert resolve_device_label(None, {}, None, "d") == "d"


def test_label_is_trimmed_stripped_and_capped():
    label = resolve_device_label("  Mac\x00Book  " + "x" * 100, {}, None, "n")
    assert "\x00" not in label and len(label) == 64 and label.startswith("MacBook")


def test_empty_label_is_omitted_from_body():
    body = build_request_body("somark-cli", None, None)
    assert body == {"client_id": "somark-cli", "authorization_mode": "project"}


def test_device_id_is_sent_so_the_backend_can_overwrite_the_same_device():
    body = build_request_body("somark-cli", "Mac", "a" * 32)
    assert body == {"client_id": "somark-cli", "authorization_mode": "project", "device_label": "Mac", "device_id": "a" * 32}
    assert "device_id" not in build_request_body("somark-cli", "Mac", "a" * 32, send_device_id=False)


def test_device_id_is_generated_once_and_reused():
    store = {}
    first = get_or_create_device_id(store.get, store.__setitem__)
    assert get_or_create_device_id(store.get, store.__setitem__) == first

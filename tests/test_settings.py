import json

import pytest

import settings_manager as sm
from color_scheme import ColorScheme, channel_color, resolve_palette


def test_missing_file_gives_defaults(isolated_settings):
    loaded = sm.load_settings()
    assert loaded["model"] == "ER21C"
    assert loaded["board_prefs"] == {}


def test_defaults_are_not_shared_between_loads(isolated_settings):
    first = sm.load_settings()
    first["board_prefs"]["ER41T"] = {"channels": [0]}
    assert sm.load_settings()["board_prefs"] == {}


def test_corrupt_file_is_quarantined_not_overwritten(isolated_settings):
    isolated_settings.write_text("{not json", encoding="utf-8")
    loaded = sm.load_settings()
    assert loaded["model"] == "ER21C"
    assert not isolated_settings.exists()
    backups = list(isolated_settings.parent.glob("settings.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not json"


def test_non_object_json_is_quarantined(isolated_settings):
    isolated_settings.write_text("[1, 2]", encoding="utf-8")
    assert sm.load_settings()["model"] == "ER21C"
    assert list(isolated_settings.parent.glob("settings.json.corrupt-*"))


@pytest.mark.parametrize("key, bad", [
    ("model", "ER99X"), ("model", 5), ("baudrate", 12345), ("baudrate", "115200"),
    ("sample_rate_hz", -1), ("sample_rate_hz", float("inf")), ("sample_rate_hz", True),
    ("window_seconds", 99999), ("palette_visible", "yes"),
])
def test_invalid_scalar_falls_back_to_default(isolated_settings, key, bad):
    isolated_settings.write_text(json.dumps({key: bad}), encoding="utf-8")
    assert sm.load_settings()[key] == sm.DEFAULTS[key]


def test_one_bad_value_does_not_discard_the_rest(isolated_settings):
    isolated_settings.write_text(json.dumps({"model": "ER41T", "baudrate": 1}), encoding="utf-8")
    loaded = sm.load_settings()
    assert loaded["model"] == "ER41T"
    assert loaded["baudrate"] == 115200


def test_board_prefs_roundtrip_and_cleanup(isolated_settings):
    data = sm.load_settings()
    data["board_prefs"] = {
        "ER41T": {"sample_rate_hz": 250.0, "channels": [3, 0, 0, 9, -1, True]},
        "NOPE": {"channels": [0]},
        "ER21C": "garbage",
    }
    sm.save_settings(data)
    prefs = sm.load_settings()["board_prefs"]
    assert prefs == {"ER41T": {"sample_rate_hz": 250.0, "channels": [0, 3]}}


def test_save_is_atomic_and_leaves_no_temp_files(isolated_settings):
    sm.save_settings(sm.load_settings())
    assert [p.name for p in isolated_settings.parent.iterdir()] == ["settings.json"]


def test_colors_are_filtered_to_known_roles(isolated_settings):
    isolated_settings.write_text(json.dumps({
        "colors": {"text": "#abcdef", "CHANNELS": "#000000", "set_color": "#111111", "GRID": "red"},
        "channel_colors": ["#112233", "nope", None, "#445566", "#778899", "#aabbcc"],
    }), encoding="utf-8")
    loaded = sm.load_settings()
    assert loaded["colors"] == {"TEXT": "#ABCDEF"}
    assert loaded["channel_colors"] == ["#112233", None, None, "#445566"]


def test_set_color_rejects_non_role_attributes():
    channels = list(ColorScheme.CHANNELS)
    assert not ColorScheme.set_color("CHANNELS", "#000000")
    assert not ColorScheme.set_color("set_color", "#000000")
    assert not ColorScheme.set_color("TEXT", "red")
    assert ColorScheme.CHANNELS == channels


def test_channel_color_extends_beyond_four_channels_without_collisions():
    colors = [channel_color(i) for i in range(20)]
    assert colors[:4] == list(ColorScheme.CHANNELS)
    assert len(set(colors)) == 20


def test_resolve_palette_ignores_bad_overrides():
    palette = resolve_palette({"TEXT": "#abcdef", "BOGUS": "#000000", "GRID": "x"}, ["#123456", "bad"], 6)
    assert palette["colors"]["TEXT"] == "#ABCDEF"
    assert "BOGUS" not in palette["colors"]
    assert palette["channels"][0] == "#123456"
    assert len(palette["channels"]) == 6

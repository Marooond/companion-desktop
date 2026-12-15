"""settings.json: layered over the defaults, locked keys, and only your changes are saved."""

import json

import pytest

from companion.settings import Settings
from companion.settings.store import LockedSettingError, _overrides


@pytest.fixture
def files(tmp_path):
    defaults = tmp_path / "defaults.json"
    defaults.write_text(json.dumps({"orb": {"style": "nebula", "size_px": 64}, "assistant": {"type_hotkey": "A"},
                                    "layouts": {"work": {"x": 1}}, "safety": {"bulk_limit": 10}}))
    return tmp_path / "settings.json", defaults


def test_only_changes_are_written(files):
    path, defaults = files
    s = Settings(path, defaults)
    s.update({"orb.style": "crystal"}, source="test")
    assert json.loads(path.read_text()) == {"orb": {"style": "crystal"}}


def test_a_later_default_change_still_reaches_existing_users(files):
    path, defaults = files
    Settings(path, defaults).update({"orb.style": "crystal"}, source="test")
    d = json.loads(defaults.read_text())
    d["assistant"]["type_hotkey"] = "B"               # a new release changes a default
    defaults.write_text(json.dumps(d))
    s = Settings(path, defaults)
    assert s.get("assistant.type_hotkey") == "B"
    assert s.get("orb.style") == "crystal"            # your own choice is kept


def test_setting_a_value_back_to_the_default_drops_it(files):
    path, defaults = files
    s = Settings(path, defaults)
    s.update({"orb.size_px": 80}, source="test")
    s.update({"orb.size_px": 64}, source="test")
    assert json.loads(path.read_text()) == {}


def test_locked_keys_need_the_settings_window(files):
    path, defaults = files
    s = Settings(path, defaults)
    with pytest.raises(LockedSettingError):
        s.update({"safety.bulk_limit": 1000}, source="router")
    s.update({"safety.bulk_limit": 5}, source="settings_ui")
    assert s.get("safety.bulk_limit") == 5


def test_broken_file_is_kept_aside_and_defaults_used(files):
    path, defaults = files
    path.write_text("{not json")
    s = Settings(path, defaults)
    assert s.get("orb.style") == "nebula"
    assert path.with_suffix(".broken.json").exists()


def test_overrides_helper():
    assert _overrides({"a": {"b": 1, "c": 2}}, {"a": {"b": 1, "c": 3}, "new": [1]}) == {"a": {"c": 3}, "new": [1]}


# ---------------------------------------------------------------- reply mode (voice.reply)
@pytest.mark.parametrize("old, mode", [
    ({"text_only": True}, "text"),
    ({"speak_replies": False}, "text"),
    ({"text_only": False, "speak_replies": True}, "voice"),
    ({"text_only": False}, "voice"),
])
def test_older_voice_switches_become_the_reply_mode(tmp_path, old, mode):
    from companion.settings.paths import defaults_file
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"voice": {**old, "speed": 1.2}}))
    s = Settings(path, defaults_file())
    assert s.get("voice.reply") == mode
    saved = json.loads(path.read_text())["voice"]
    assert "text_only" not in saved and "speak_replies" not in saved and saved["speed"] == 1.2
    assert Settings(path, defaults_file()).get("voice.reply") == mode      # it survives a restart


def test_reply_mode_is_voice_unless_changed_and_only_takes_known_modes():
    from companion.settings.schema import validate
    assert Settings().get("voice.reply") == "voice"
    assert validate({"voice.reply": "both"}, lambda k: None) == {"voice.reply": "both"}
    with pytest.raises(Exception):
        validate({"voice.reply": "shout"}, lambda k: None)

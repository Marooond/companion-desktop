"""Settings window and first-run wizard (SPEC Part E): the schema, the core service, the vault,
and the rule that only the Settings window can change locked settings."""

import json
import queue

import numpy as np
import pytest

from companion import keychain
from companion.app import Companion
from companion.settings.schema import SCHEMA, SettingError, validate
from companion.shell_bridge import Bridge
from companion.vault import Vault, VaultError
from companion.voice import catalog
from companion.voice.audio import gate
from companion.voice.hotkey import HotkeyError, canonical_combo
from companion.voice.tts import pitch_factor, shift_pitch
from companion.voice.wakeword import suggest_threshold

from fakes import FakePlatform


class MemoryKeys:
    def __init__(self):
        self.key = None

    def get(self):
        return self.key

    def set(self, key):
        self.key = key

    def delete(self):
        self.key = None


@pytest.fixture
def bridge(tmp_path, isolated_app_data, monkeypatch):
    events: queue.Queue = queue.Queue()
    b = Bridge(Companion(platform=FakePlatform(tmp_path)), events.put, voice=False)
    b.settings_service.vault = Vault(isolated_app_data / "vault.enc", MemoryKeys())
    monkeypatch.setattr("companion.voice.hotkey.is_free", lambda combo: combo != "Ctrl+Alt+T")
    b.start()
    b.events = events
    b.skipped = []
    yield b
    b.shutdown()


def rpc(b, method, frm="settings", **params):
    """Send a request the way the shell does and wait for its reply."""
    rpc.n = getattr(rpc, "n", 0) + 1
    b.handle({"cmd": "rpc", "id": rpc.n, "method": method, "params": params, "from": frm})
    while True:
        msg = b.events.get(timeout=10)
        if msg["ev"] == "reply" and msg["id"] == rpc.n:
            return msg
        b.skipped.append(msg)


# ---------------------------------------------------------------------------- schema

def test_every_editable_setting_has_a_default():
    from companion.settings.paths import defaults_file
    defaults = json.loads(defaults_file().read_text(encoding="utf-8"))
    for key in SCHEMA:
        node = defaults
        for part in key.split("."):
            assert isinstance(node, dict) and part in node, key
            node = node[part]


def test_values_are_checked_and_tidied():
    out = validate({"assistant.name": "  Nova  ", "orb.size_px": 999, "voice.speed": 0.1,
                    "orb.resting_colour": "#38e1ff", "assistant.push_to_talk": "space+ctrl"}, lambda k: None)
    assert out == {"assistant.name": "Nova", "orb.size_px": 128, "voice.speed": 0.6,
                   "orb.resting_colour": "#38E1FF", "assistant.push_to_talk": "Ctrl+Space"}


@pytest.mark.parametrize("key,value", [
    ("orb.style", "sparkles"), ("orb.size_px", "big"), ("voice.speak_replies", "yes"),
    ("orb.resting_colour", "cyan"), ("assistant.push_to_talk", "Space"), ("assistant.name", "x" * 41),
    ("apps.search_url", "https://evil.example/?q={query}"), ("voice.tts_voice", "../../etc"),
    ("assistant.wake_word.model", "C:/nowhere/model.onnx"), ("orb.opacity", float("nan")),
])
def test_bad_values_are_refused(key, value):
    with pytest.raises(SettingError) as e:
        validate({key: value}, lambda k: None)
    assert e.value.key == key


def test_unknown_keys_are_refused():
    with pytest.raises(SettingError, match="isn't a setting"):
        validate({"router.threshold": 0.1}, lambda k: None)
    with pytest.raises(SettingError):
        validate({"layouts.study": {}}, lambda k: None)


def test_talk_and_type_shortcuts_must_differ():
    with pytest.raises(SettingError, match="must be different"):
        validate({"assistant.type_hotkey": "Ctrl+Space"}, {"assistant.push_to_talk": "Ctrl+Space"}.get)


def test_shortcut_spelling():
    assert canonical_combo("shift+alt+space") == "Alt+Shift+Space"
    assert canonical_combo("win+`") == "Win+`"
    assert canonical_combo("F13") == "F13"           # nobody types F13: fine on its own
    with pytest.raises(HotkeyError):
        canonical_combo("Shift+A")                   # would take capital A from every app
    with pytest.raises(HotkeyError):
        canonical_combo("Ctrl+Shift")                # no main key


# ---------------------------------------------------------------------------- who may change what

def test_only_the_settings_window_may_make_requests(bridge):
    for sender in ("orb", "launcher", None):
        reply = rpc(bridge, "set", frm=sender, changes={"safety.bulk_limit": 99})
        assert reply["ok"] is False and "Only the Settings window" in reply["error"]["message"]
    assert bridge.c.settings.get("safety.bulk_limit") == 10


def test_settings_window_can_change_locked_settings(bridge):
    reply = rpc(bridge, "set", changes={"safety.bulk_limit": 5, "safety.admin_commands": "off"})
    assert reply["ok"] and reply["to"] == "settings"
    assert bridge.c.settings.get("safety.bulk_limit") == 5
    assert bridge.c.settings.get("safety.admin_commands") == "off"


def test_the_overlay_still_cannot(bridge):
    bridge.handle({"cmd": "set", "changes": {"safety.bulk_limit": 99}, "from": "orb"})
    assert bridge.c.settings.get("safety.bulk_limit") == 10


def test_a_bad_change_names_the_setting_and_changes_nothing(bridge):
    reply = rpc(bridge, "set", changes={"orb.size_px": 80, "orb.style": "sparkles"})
    assert reply["ok"] is False and reply["error"]["key"] == "orb.style"
    assert bridge.c.settings.get("orb.size_px") == 64


def test_changes_are_saved_and_announced(bridge, isolated_app_data):
    rpc(bridge, "set", changes={"orb.style": "crystal"})
    saved = json.loads((isolated_app_data / "settings.json").read_text(encoding="utf-8"))
    assert saved["orb"]["style"] == "crystal"
    announced = [m for m in bridge.skipped if m["ev"] == "settings"]
    assert announced and announced[-1]["settings"]["orb"]["style"] == "crystal"


def test_reset_puts_a_section_back(bridge):
    rpc(bridge, "set", changes={"orb.style": "helix", "orb.size_px": 90})
    reply = rpc(bridge, "reset", section="orb")
    assert reply["ok"]
    assert bridge.c.settings.get("orb.style") == "nebula" and bridge.c.settings.get("orb.size_px") == 64


def test_shortcut_taken_by_another_app_is_refused(bridge):
    reply = rpc(bridge, "set", changes={"assistant.type_hotkey": "Ctrl+Alt+T"})
    assert reply["ok"] is False and "already used" in reply["error"]["message"]
    check = rpc(bridge, "hotkey_check", combo="ctrl+alt+t")["result"]
    assert check == {"ok": False, "combo": "Ctrl+Alt+T", "message": "Ctrl+Alt+T is already used by another app."}
    assert rpc(bridge, "hotkey_check", combo="Ctrl+Alt+J")["result"]["ok"] is True
    assert rpc(bridge, "hotkey_check", combo="J")["result"]["ok"] is False


class RecordingVoice:
    """Stands in for the voice controller: remembers what the bridge asked of it."""
    class tts:
        @staticmethod
        def stop(): pass

    def __init__(self):
        self.calls, self.hotkey = [], None

    def pause_hotkey(self, paused):
        self.calls.append(paused)

    def stop(self): pass


def test_shortcuts_pause_while_recording_and_come_back(bridge):
    bridge.voice = RecordingVoice()
    restarts = []
    bridge.restart_type_hotkey = lambda: restarts.append(bridge.hotkeys_paused)
    assert rpc(bridge, "hotkeys_pause", on=True)["result"] == {"paused": True}
    assert bridge.hotkeys_paused and bridge.voice.calls == [True] and restarts == [True]
    rpc(bridge, "hotkeys_pause", on=True)                       # twice is harmless
    assert bridge.voice.calls == [True]
    rpc(bridge, "hotkeys_pause", on=False)
    assert not bridge.hotkeys_paused and bridge.voice.calls == [True, False] and restarts == [True, False]


def test_paused_shortcuts_come_back_on_their_own_and_when_settings_closes(bridge, monkeypatch):
    import time
    bridge.voice = RecordingVoice()
    bridge.restart_type_hotkey = lambda: None
    monkeypatch.setattr(type(bridge.settings_service), "HOTKEY_PAUSE_LIMIT_S", 0.05)
    rpc(bridge, "hotkeys_pause", on=True)
    deadline = time.monotonic() + 3
    while bridge.hotkeys_paused and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not bridge.hotkeys_paused and bridge.voice.calls == [True, False]

    monkeypatch.setattr(type(bridge.settings_service), "HOTKEY_PAUSE_LIMIT_S", 60)
    rpc(bridge, "hotkeys_pause", on=True)
    bridge.settings_service.close()
    assert not bridge.hotkeys_paused and bridge.voice.calls == [True, False, True, False]


def test_voice_controller_keeps_the_talk_shortcut_off_while_paused(monkeypatch):
    from companion.voice import controller as ctl
    registered = []

    class FakeHotkey:
        def __init__(self, combo, cb):
            self.combo = combo
            registered.append(combo)

        def start(self): pass
        def stop(self): registered.append("stop")
        def join(self): pass

    monkeypatch.setattr(ctl, "GlobalHotkey", FakeHotkey)
    vc = ctl.VoiceController.__new__(ctl.VoiceController)
    vc.settings = {"assistant.push_to_talk": "Ctrl+Space", "voice.text_only": False}
    vc.hotkey, vc.hotkey_paused, vc.on_notice = None, False, lambda m: None
    vc._start_hotkey()
    assert registered == ["Ctrl+Space"]
    vc.pause_hotkey(True)
    assert vc.hotkey is None and registered[-1] == "stop"
    vc._start_hotkey()                                          # a reconfigure meanwhile: stays off
    assert vc.hotkey is None
    vc.pause_hotkey(False)
    assert vc.hotkey is not None and registered[-1] == "Ctrl+Space"


def test_setup_is_needed_until_completed(bridge):
    while True:
        msg = bridge.events.get(timeout=5)
        if msg["ev"] == "ready":
            assert msg["setup_needed"] is True
            break
    assert rpc(bridge, "complete_setup")["ok"]
    bridge.handle({"cmd": "sync"})
    while True:
        msg = bridge.events.get(timeout=5)
        if msg["ev"] == "ready":
            assert msg["setup_needed"] is False
            break


# ---------------------------------------------------------------------------- snapshot

def test_snapshot_has_everything_the_window_shows(bridge):
    snap = rpc(bridge, "snapshot")["result"]
    assert snap["settings"]["orb"]["style"] == "nebula"
    assert snap["defaults"]["orb"]["style"] == "nebula"
    assert "safety." in snap["locked"] and "orb.style" in snap["editable"]
    meta = snap["meta"]
    assert meta["has_api_key"] is False and meta["voice_available"] is False
    assert {v["id"] for v in meta["voices"]} >= {"kokoro:bf_emma", "en_GB-cori-medium", "cbx:irish_male"}
    assert [m["id"] for m in meta["wake_models"]] == ["hey_jarvis", "hey_mycroft", "hey_rhasspy", "alexa"]
    assert meta["monitors"] and meta["monitors"][0]["number"] == 1


def test_snapshot_never_carries_vault_values(bridge):
    rpc(bridge, "vault_save", fields={"email": "someone@example.com"}, custom=[])
    snap = json.dumps(rpc(bridge, "snapshot")["result"])
    assert "someone@example.com" not in snap
    assert '"vault_filled": ["email"]' in snap


# ---------------------------------------------------------------------------- API key

def test_api_key_goes_to_the_keychain_only(bridge, memory_keyring, isolated_app_data):
    bad = rpc(bridge, "api_key_set", key="hello")
    assert bad["ok"] is False and "sk-ant-" in bad["error"]["message"]
    key = "sk-ant-api03-" + "x" * 40
    ok = rpc(bridge, "api_key_set", key=f"  {key}\n")
    assert ok["ok"] and ok["result"]["has_api_key"] is True
    assert keychain.get_api_key() == key
    # not in any file in the app-data folder
    for f in isolated_app_data.rglob("*"):
        if f.is_file():
            assert key not in f.read_text(encoding="utf-8", errors="ignore")
    rpc(bridge, "set", changes={"brain.mode": "router+claude"})
    assert rpc(bridge, "snapshot")["result"]["meta"]["brain_effective"] == "router+claude"
    assert rpc(bridge, "api_key_delete")["result"] == {"has_api_key": False, "brain_effective": "router-only"}


def test_a_key_anthropic_refuses_is_not_saved(bridge, monkeypatch):
    import companion.brain.claude as claude
    monkeypatch.setattr(claude, "check_key", lambda key, **kw: "bad")
    out = rpc(bridge, "api_key_set", key="sk-ant-api03-" + "y" * 40)
    assert out["ok"] is False and "didn't accept" in out["error"]["message"]
    assert keychain.get_api_key() is None


def test_a_key_that_cant_be_checked_offline_is_still_saved(bridge, monkeypatch):
    import companion.brain.claude as claude
    monkeypatch.setattr(claude, "check_key", lambda key, **kw: "unknown")
    out = rpc(bridge, "api_key_set", key="sk-ant-api03-" + "z" * 40)
    assert out["ok"] and out["result"]["checked"] is False and keychain.has_api_key()


def test_snapshot_shows_this_months_claude_spend(bridge):
    from companion.brain.usage import Usage
    Usage().add("claude-haiku-5-5", {"input_tokens": 1_000_000, "output_tokens": 0})
    u = rpc(bridge, "snapshot")["result"]["meta"]["usage"]
    assert u["requests"] == 1 and u["usd"] > 0


# ---------------------------------------------------------------------------- vault

def test_vault_round_trip_is_encrypted(tmp_path):
    keys = MemoryKeys()
    v = Vault(tmp_path / "vault.enc", keys)
    assert v.load() == {"fields": {}, "custom": []}
    v.save({"full_name": "Sam Example", "email": " sam@example.com ", "phone": ""},
           [{"label": "Library card", "value": "12345"}, {"label": "", "value": ""}])
    raw = (tmp_path / "vault.enc").read_bytes()
    assert b"Sam" not in raw and b"example.com" not in raw and b"12345" not in raw
    assert v.load() == {"fields": {"full_name": "Sam Example", "email": "sam@example.com"},
                        "custom": [{"label": "Library card", "value": "12345"}]}
    assert v.field_names() == ["full_name", "email", "Library card"]


def test_vault_without_its_key_says_so(tmp_path):
    keys = MemoryKeys()
    v = Vault(tmp_path / "vault.enc", keys)
    v.save({"email": "a@b.c"}, [])
    keys.delete()
    with pytest.raises(VaultError, match="key is missing"):
        v.load()
    assert v.field_names() == []
    v.clear()
    assert not (tmp_path / "vault.enc").exists()


def test_vault_refuses_unknown_fields_and_long_values(tmp_path):
    v = Vault(tmp_path / "vault.enc", MemoryKeys())
    with pytest.raises(VaultError):
        v.save({"password": "hunter2"}, [])
    with pytest.raises(VaultError):
        v.save({"email": "x" * 201}, [])
    with pytest.raises(VaultError, match="needs a name"):
        v.save({}, [{"label": "", "value": "orphan"}])


def test_vault_requests_through_the_bridge(bridge):
    assert rpc(bridge, "vault_save", fields={"postcode": "AB1 2CD"}, custom=[])["result"] == {"filled": ["postcode"]}
    assert rpc(bridge, "vault_load")["result"]["fields"] == {"postcode": "AB1 2CD"}
    assert rpc(bridge, "vault_clear")["result"] == {"filled": []}


# ---------------------------------------------------------------------------- voice bits

def test_voice_preview_without_voice_explains(bridge):
    reply = rpc(bridge, "voice_preview", voice="en_GB-cori-medium")
    assert reply["ok"] is False and "unavailable" in reply["error"]["message"]
    assert rpc(bridge, "voice_preview", voice="nope")["ok"] is False


def test_voice_catalogue():
    ids = [v["id"] for v in catalog.listing()]
    assert ids[0] == "kokoro:bf_emma" and len(ids) == len(set(ids))
    assert catalog.is_known_voice("en_US-ryan-medium") and not catalog.is_known_voice("en_US-nobody-medium")


def test_pitch_shift_keeps_length_matched():
    assert pitch_factor(0) == 1 and pitch_factor(12) == pitch_factor(4) > 1 and pitch_factor(-4) < 1
    x = np.sin(np.linspace(0, 100, 22050)).astype(np.float32)
    up = shift_pitch(x, pitch_factor(2))
    assert len(up) == round(len(x) / pitch_factor(2)) and up.dtype == np.float32
    assert shift_pitch(x, 1.0) is x


def test_mic_sensitivity_moves_the_gate_the_right_way():
    lo, mid, hi = gate(0.0), gate(0.5), gate(1.0)
    assert lo[0] > mid[0] > hi[0]          # more sensitive: quieter sounds count
    assert lo[1] > mid[1] > hi[1]
    assert mid == gate(None)
    assert all(g[2] < g[1] for g in (lo, mid, hi))


def test_wake_threshold_suggestion():
    assert suggest_threshold([0.9, 0.8]) is None                 # too few to judge
    assert suggest_threshold([0.9, 0.8, 0.6, 0.02]) == 0.42      # 70% of the weakest real one
    assert suggest_threshold([0.99, 0.98, 0.97]) == 0.68
    assert suggest_threshold([0.2, 0.15, 0.3]) == 0.25           # never below 0.25


def test_try_runs_a_sample_command(bridge):
    assert rpc(bridge, "try", text="volume 30")["ok"]
    while True:
        msg = bridge.events.get(timeout=5)
        if msg["ev"] == "outcome":
            assert msg["message"] == "Volume 30."
            break


def test_unknown_request(bridge):
    assert rpc(bridge, "format_c_drive")["ok"] is False


# ---------------------------------------------------------------------------- the browser helper

def test_browser_helper_set_up_status_and_removal(bridge, tmp_path, monkeypatch, isolated_local_data):
    import companion.browser.install as hi
    host = tmp_path / "build" / "companion-browser-host.exe"
    host.parent.mkdir(exist_ok=True)
    host.write_bytes(b"MZ host")
    monkeypatch.setattr(hi, "BUILT_HOST", host)
    opened = []
    monkeypatch.setattr(hi, "open_setup", lambda exe, kind: opened.append(kind))
    monkeypatch.setattr(hi, "browser_path", lambda exe: "")
    st = rpc(bridge, "browser_helper")["result"]
    assert st["installed"] is False and st["built"] is True and st["connected"] == []
    st = rpc(bridge, "browser_helper_install")["result"]
    assert st["installed"] is True and set(st["registered"]) >= {"chrome", "edge"}
    assert opened and opened[0] in hi.EXTENSIONS_PAGE
    ext = hi.extension_dir()
    assert (ext / "manifest.json").exists() and (ext / "page.js").exists()
    man = hi.host_manifest(host)
    assert man["allowed_origins"] == ["chrome-extension://nobdbpbigehahabefiejfdnndfajmpcm/"]
    st = rpc(bridge, "browser_helper_remove")["result"]
    assert st["installed"] is False and isolated_local_data.keys == {}
    assert not ext.exists()


def test_browser_helper_set_up_says_when_it_isnt_built(bridge, tmp_path, monkeypatch):
    import companion.browser.install as hi
    monkeypatch.setattr(hi, "BUILT_HOST", tmp_path / "nope.exe")
    msg = rpc(bridge, "browser_helper_install")
    assert msg["ok"] is False and "npm run build" in msg["error"]["message"]


def test_the_extension_manifest_matches_the_host():
    """The extension's fixed ID (from its public key) is the one the host and core accept."""
    import base64
    import hashlib
    import json
    from companion.browser.helper import ORIGIN
    from companion.browser.install import SOURCE
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    der = base64.b64decode(manifest["key"])
    ext_id = "".join("abcdefghijklmnop"[int(c, 16)] for c in hashlib.sha256(der).hexdigest()[:32])
    assert ORIGIN == f"chrome-extension://{ext_id}/"
    host_src = (SOURCE.parent / "shell" / "browser-host" / "src" / "main.rs").read_text(encoding="utf-8")
    assert ORIGIN in host_src
    assert set(manifest["permissions"]) == {"nativeMessaging", "tabs", "scripting", "sessions"}

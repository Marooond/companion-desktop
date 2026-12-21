"""What the Settings window (and the first-run wizard) can ask the core to do (SPEC Part E).

Only the Settings window may call these: the shell stamps every message with the window it came
from, and the bridge refuses `rpc` from anywhere else. That's what makes the locked settings safe:
the orb, the typing popup, voice commands and Claude have no way to reach them.

Calls that take a while (downloading a voice, tuning the wake word) reply when they finish; in the
meantime they may send progress events addressed to the Settings window.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from . import keychain
from .appinfo import APP_NAME
from .settings import SOURCE_SETTINGS_UI
from .settings.schema import FONTS, SCHEMA, SEARCH_ENGINES, WAKE_MODELS, SettingError, validate
from .settings.store import LOCKED_PREFIXES
from .vault import FIELDS, Vault, VaultError

# changing any of these restarts the shortcut / wake word listeners
VOICE_TRIGGER_KEYS = ("assistant.push_to_talk", "assistant.wake_word.", "voice.input_device")
WAKE_LABELS = {"hey_jarvis": "Hey Jarvis", "hey_mycroft": "Hey Mycroft", "hey_rhasspy": "Hey Rhasspy",
               "alexa": "Alexa"}
BROWSERS = {"chromehtml": "Google Chrome", "msedgehtm": "Microsoft Edge", "firefoxurl": "Firefox",
            "bravehtml": "Brave", "operastable": "Opera", "operagxstable": "Opera GX", "vivaldihtm": "Vivaldi"}


class ServiceError(RuntimeError):
    def __init__(self, message: str, key: str | None = None):
        super().__init__(message)
        self.key = key


def used_browser(choice: str | None) -> str | None:
    """The browser the assistant uses, by name: the one chosen in Settings › Apps if installed,
    else Windows' default."""
    try:
        from .platform.windows.apps import chosen_browser
        exe, path = chosen_browser(choice)
    except Exception:
        exe, path = "", ""
    if path and exe in ("chrome.exe", "msedge.exe"):
        return "Google Chrome" if exe == "chrome.exe" else "Microsoft Edge"
    return default_browser()


def default_browser() -> str | None:
    """The browser Windows opens links in (HKCU UserChoice), by name."""
    try:
        import winreg
        path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            prog = str(winreg.QueryValueEx(k, "ProgId")[0]).lower()
    except OSError:
        return None
    for prefix, name in BROWSERS.items():
        if prog.startswith(prefix):
            return name
    return prog or None


def _matches(key: str, prefixes) -> bool:
    return any(key == p.rstrip(".") or key.startswith(p) for p in prefixes)


class SettingsService:
    def __init__(self, bridge, vault: Vault | None = None):
        self.b = bridge
        self.c = bridge.c
        self.vault = vault or Vault.default()
        self._meter = None
        self._wake_stop: threading.Event | None = None
        self._pause_lock = threading.Lock()
        self._pause_timer: threading.Timer | None = None
        self._installing = threading.Event()

    # ---------------------------------------------------------------- dispatch
    def call(self, method: str, params: dict, reply: Callable[[bool, Any], None]) -> None:
        fn = getattr(self, f"rpc_{method}", None)
        if fn is None:
            reply(False, {"message": f"Unknown request {method!r}."})
            return
        try:
            result = fn(reply=reply, **(params or {})) if getattr(fn, "deferred", False) else fn(**(params or {}))
        except (ServiceError, SettingError, VaultError, keychain.KeyringError, ValueError) as exc:
            reply(False, {"message": str(exc), "key": getattr(exc, "key", None)})
            return
        except TypeError as exc:
            reply(False, {"message": f"Bad request: {exc}"})
            return
        if not getattr(fn, "deferred", False):
            reply(True, result)

    def send(self, ev: str, **data) -> None:
        self.b.send({"ev": ev, "to": "settings", **data})

    # ---------------------------------------------------------------- reading
    def rpc_snapshot(self) -> dict:
        s = self.c.settings
        voice = self.b.voice
        from .voice import catalog
        return {
            "settings": s.data,
            "defaults": s._defaults,
            "editable": sorted(SCHEMA),
            "locked": list(LOCKED_PREFIXES),
            "meta": {
                "app": APP_NAME,
                "data_dir": str(s.path.parent),
                "has_api_key": keychain.has_api_key(),
                "brain_effective": keychain.effective_brain_mode(s.get("brain.mode")),
                "usage": _usage_month(),
                "speech": _speech_engine(voice),
                "voice_available": voice is not None,
                "talk_hotkey_active": bool(voice and voice.hotkey),
                "type_hotkey_active": bool(self.b.type_hotkey),
                "voices": catalog.listing(),
                "wake_models": [{"id": m, "label": WAKE_LABELS[m]} for m in WAKE_MODELS],
                "fonts": list(FONTS),
                "search_engines": SEARCH_ENGINES,
                "default_browser": default_browser(),
                "vault_fields": [{"key": k, "label": label} for k, label in FIELDS],
                "vault_filled": self.vault.field_names() if self.vault.path.exists() else [],
                "monitors": self._monitors(),
            },
        }

    def _monitors(self) -> list[dict]:
        try:
            mons = self.c.platform.monitors()
        except Exception:
            return []
        from .platform.base import number_monitors
        ordered = number_monitors(mons, self.c.settings.get("monitors.main"))
        return [{"number": i + 1, "device": m.device, "primary": m.primary,
                 "x": m.rect.left, "y": m.rect.top, "w": m.rect.right - m.rect.left, "h": m.rect.bottom - m.rect.top}
                for i, m in enumerate(ordered)]

    def rpc_devices(self) -> dict:
        try:
            from .voice.audio import list_devices
            return {"inputs": list_devices("input"), "outputs": list_devices("output")}
        except Exception as exc:
            raise ServiceError(f"Couldn't list the sound devices: {exc}") from None

    # ---------------------------------------------------------------- changing settings
    def rpc_set(self, changes: dict) -> dict:
        s = self.c.settings
        clean = validate(changes, s.get)
        for key in ("assistant.push_to_talk", "assistant.type_hotkey"):
            if key in clean and clean[key] != s.get(key):
                self._check_hotkey_free(clean[key], key)
        s.update(clean, source=SOURCE_SETTINGS_UI)
        self._apply(clean)
        return {"settings": s.data, "changed": sorted(clean)}

    def rpc_reset(self, section: str) -> dict:
        """Put one section back to its defaults (only the keys Settings shows)."""
        s = self.c.settings
        keys = [k for k in SCHEMA if k.startswith(section + ".") and k != "setup.completed"]
        if not keys:
            raise ServiceError(f"There's no section called {section!r}.")
        defaults = {}
        for k in keys:
            node: Any = s._defaults
            for part in k.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            defaults[k] = node
        s.update(defaults, source=SOURCE_SETTINGS_UI)
        clean = defaults
        self._apply(clean)
        return {"settings": s.data, "changed": sorted(clean)}

    def _check_hotkey_free(self, combo: str, key: str) -> None:
        from .voice.hotkey import is_free
        if combo in self._our_hotkeys():
            return            # we hold it (it's moving between talk and type): fine
        if not is_free(combo):
            raise ServiceError(f"{combo} is already used by another app. Try a different shortcut.", key)

    def _our_hotkeys(self) -> set[str]:
        held = set()
        if self.b.voice and self.b.voice.hotkey:
            held.add(self.b.voice.hotkey.combo)
        if self.b.type_hotkey:
            held.add(self.b.type_hotkey.combo)
        return held

    def _apply(self, changed: dict) -> None:
        """Make the change take effect now, not on the next start."""
        keys = list(changed)
        if self.b.voice and any(_matches(k, VOICE_TRIGGER_KEYS) for k in keys):
            self.b.voice.reconfigure()
        if "assistant.type_hotkey" in keys:
            self.b.restart_type_hotkey()
        if self.b.voice and ("performance.mode" in keys or "performance.keep_stt_loaded" in keys):
            if self.c.settings.get("performance.mode") == "max" or self.c.settings.get("performance.keep_stt_loaded"):
                self.b.voice.stt.preload_async(both=True)
        if self.b.voice and "voice.tts_voice" in keys:
            self.b.voice.tts.preload_async()     # a new voice loads (or warms up) straight away
        self.c.notify("settings", keys[0] if keys else "")

    def rpc_hotkey_check(self, combo: str) -> dict:
        from .voice.hotkey import HotkeyError, canonical_combo, is_free
        try:
            canon = canonical_combo(combo)
        except HotkeyError as exc:
            return {"ok": False, "combo": combo, "message": str(exc)}
        if canon in self._our_hotkeys():
            return {"ok": True, "combo": canon, "message": "That's one of mine already."}
        if not is_free(canon):
            return {"ok": False, "combo": canon, "message": f"{canon} is already used by another app."}
        return {"ok": True, "combo": canon, "message": f"{canon} is free."}

    HOTKEY_PAUSE_LIMIT_S = 30.0

    def rpc_hotkeys_pause(self, on: bool) -> dict:
        """While the page records a shortcut, let go of ours: Windows would otherwise swallow the keys
        (and start listening). Taken back when recording stops, or after 30 s whatever happens."""
        self._pause_hotkeys(bool(on))
        return {"paused": bool(on)}

    def _pause_hotkeys(self, on: bool) -> None:
        with self._pause_lock:
            if self._pause_timer:
                self._pause_timer.cancel()
                self._pause_timer = None
            self.b.pause_hotkeys(on)
            if on:
                t = self._pause_timer = threading.Timer(self.HOTKEY_PAUSE_LIMIT_S, self._pause_hotkeys, (False,))
                t.daemon = True
                t.start()

    def rpc_complete_setup(self) -> dict:
        self.c.settings.update({"setup.completed": True}, source=SOURCE_SETTINGS_UI)
        return {"ok": True}

    # ---------------------------------------------------------------- the API key (keychain only)
    def rpc_api_key_set(self, key: str) -> dict:
        key = (key or "").strip()
        if not key.startswith("sk-ant-") or len(key) < 30 or any(c.isspace() for c in key):
            raise ServiceError("That doesn't look like an Anthropic API key (they start with sk-ant-).")
        from .brain.claude import check_key
        check = check_key(key)
        if check == "bad":
            raise ServiceError("Anthropic didn't accept that key. Check you copied all of it, and that it "
                               "hasn't been deleted in the Console.")
        keychain.set_api_key(key)
        return {**self._brain_status(), "checked": check == "ok"}

    def rpc_api_key_delete(self) -> dict:
        keychain.delete_api_key()
        return self._brain_status()

    def _brain_status(self) -> dict:
        self.c.notify("settings", "brain.mode")
        return {"has_api_key": keychain.has_api_key(),
                "brain_effective": keychain.effective_brain_mode(self.c.settings.get("brain.mode"))}

    # ---------------------------------------------------------------- the vault
    def rpc_vault_load(self) -> dict:
        return self.vault.load()

    def rpc_vault_save(self, fields: dict, custom: list) -> dict:
        self.vault.save(fields, custom)
        return {"filled": self.vault.field_names()}

    def rpc_vault_clear(self) -> dict:
        self.vault.clear()
        return {"filled": []}

    # ---------------------------------------------------------------- mic meter
    def rpc_mic_test(self, on: bool, device: str | None = None) -> dict:
        self._stop_meter()
        if not on:
            return {"running": False}
        voice = self.b.voice
        if voice and voice.state != "idle":
            raise ServiceError("I'm using the microphone right now. Try again in a moment.")
        from .voice.audio import MicMeter, gate
        last = [0.0]

        def report(rms: float) -> None:
            now = time.monotonic()
            if now - last[0] >= 0.045 or rms == 0.0:
                last[0] = now
                self.send("mic_level", rms=round(rms, 5))

        if voice:
            voice.pause_wake(True)
        meter = self._meter = MicMeter(device if device is not None else self.c.settings.get("voice.input_device"),
                                       report, limit=90)
        meter.start()
        time.sleep(0.25)
        if meter.error:
            self._stop_meter()
            raise ServiceError(meter.error)
        min_rms, _, _ = gate(self.c.settings.get("voice.mic_sensitivity"))
        return {"running": True, "gate": min_rms}

    def _stop_meter(self) -> None:
        if self._meter:
            self._meter.stop()
            self._meter = None
            if self.b.voice:
                self.b.voice.pause_wake(False)

    # ---------------------------------------------------------------- voices
    def rpc_voice_preview(self, reply, voice: str, speed: float = 1.0, pitch: int = 0, volume: float = 1.0,
                          text: str | None = None) -> None:
        from .voice import catalog
        if not catalog.is_known_voice(voice):
            raise ServiceError("I don't know that voice.")
        tts = self.b.voice.tts if self.b.voice else None
        if tts is None:
            raise ServiceError("Voice is unavailable on this PC, so I can't play a preview.")
        clean = validate({"voice.speed": speed, "voice.pitch": pitch, "voice.volume": volume}, lambda k: None)

        def run() -> None:
            try:
                if not catalog.installed(voice):
                    self.send("voice_download", voice=voice, state="downloading")
                    catalog.download(voice)
                    self.send("voice_download", voice=voice, state="done")
                if catalog.engine_of(voice) == "chatterbox":
                    engine = tts.ensure_voice(voice)
                    if not engine.ready:
                        self.send("voice_download", voice=voice, state="warming")
                        engine.wait_ready()
                        self.send("voice_download", voice=voice, state="done")
                tts.preview(text or catalog.SAMPLE, voice, clean["voice.speed"], clean["voice.pitch"],
                            clean["voice.volume"])
                reply(True, {"playing": True, "installed": True})
            except Exception as exc:
                self.send("voice_download", voice=voice, state="failed")
                reply(False, {"message": f"Couldn't get that voice: {exc}"})
        threading.Thread(target=run, name="voice-preview", daemon=True).start()
    rpc_voice_preview.deferred = True  # type: ignore[attr-defined]

    def rpc_accents_install(self, reply) -> None:
        """Install the Scottish and Irish voices (several GB; minutes). Progress goes to the window."""
        from .voice import accents, catalog
        if self._installing.is_set():
            raise ServiceError("The install is already running.")
        self._installing.set()

        def run() -> None:
            try:
                accents.install(lambda text: self.send("accents_progress", text=text))
                reply(True, {"voices": catalog.listing()})
            except Exception as exc:
                reply(False, {"message": f"Couldn't install the Scottish and Irish voices: {exc}"})
            finally:
                self._installing.clear()
        threading.Thread(target=run, name="accents-install", daemon=True).start()
    rpc_accents_install.deferred = True  # type: ignore[attr-defined]

    def rpc_accents_remove(self) -> dict:
        from .voice import accents, catalog
        if self._installing.is_set():
            raise ServiceError("Wait for the install to finish first.")
        if catalog.engine_of(self.c.settings.get("voice.tts_voice") or "") == "chatterbox":
            self.c.settings.update({"voice.tts_voice": "kokoro:bf_emma"}, source=SOURCE_SETTINGS_UI)
        if self.b.voice:
            self.b.voice.tts.unload()
        try:
            accents.remove()
        except OSError as exc:
            raise ServiceError(f"Couldn't delete every file ({exc}). Close the app and try again.") from exc
        return {"voices": catalog.listing(), "settings": self.c.settings.data}

    def rpc_voice_stop(self) -> dict:
        if self.b.voice:
            self.b.voice.tts.stop()
        return {"stopped": True}

    # ---------------------------------------------------------------- wake word: test and tune
    def rpc_wake_listen(self, reply, model: str, seconds: float = 8, tune: bool = False) -> None:
        """Test (`tune` false): listen until the phrase is heard once. Tune: listen for `seconds` while
        you say it several times, then suggest a threshold from how strongly each one scored."""
        from .voice.wakeword import measure, suggest_threshold
        if model not in WAKE_MODELS:
            raise ServiceError("Pick one of the listed wake phrases first.")
        voice = self.b.voice
        if voice and voice.state != "idle":
            raise ServiceError("I'm using the microphone right now. Try again in a moment.")
        self._stop_meter()
        if self._wake_stop:
            self._wake_stop.set()
        stop = self._wake_stop = threading.Event()
        threshold = float(self.c.settings.get("assistant.wake_word.threshold") or 0.5)
        seconds = max(3.0, min(30.0, float(seconds)))
        peaks: list[float] = []
        current = [0.0]
        last_sent = [0.0]

        def on_score(score: float) -> None:
            now = time.monotonic()
            if now - last_sent[0] > 0.1:
                last_sent[0] = now
                self.send("wake_score", score=round(score, 3))
            if score >= 0.1:
                current[0] = max(current[0], score)
            elif current[0] and score < 0.05:       # one saying of the phrase has ended
                peaks.append(round(current[0], 3))
                self.send("wake_peak", score=peaks[-1], count=len(peaks))
                current[0] = 0.0
                if not tune and peaks[-1] >= threshold:
                    stop.set()

        def run() -> None:
            if voice:
                voice.pause_wake(True)
            try:
                measure(model, self.c.settings.get("voice.input_device"), seconds, on_score, stop)
                if current[0]:
                    peaks.append(round(current[0], 3))
                best = max(peaks, default=0.0)
                reply(True, {"peaks": peaks, "best": best, "heard": best >= threshold, "threshold": threshold,
                             "suggested": suggest_threshold(peaks) if tune else None})
            except Exception as exc:
                reply(False, {"message": f"Couldn't listen for the wake word: {exc}"})
            finally:
                if voice:
                    voice.pause_wake(False)
        threading.Thread(target=run, name="wake-listen", daemon=True).start()
    rpc_wake_listen.deferred = True  # type: ignore[attr-defined]

    def rpc_wake_stop(self) -> dict:
        if self._wake_stop:
            self._wake_stop.set()
        return {"stopped": True}

    # ---------------------------------------------------------------- the last screen
    # ---------------------------------------------------------------- the browser helper
    def rpc_browser_helper(self) -> dict:
        from .browser import install as helper_install
        st = helper_install.status()
        st["connected"] = self.c.executor.actions.helper.status()["connected"]
        st["built"] = helper_install.host_exe() is not None
        return st

    def rpc_browser_helper_install(self) -> dict:
        """Register the helper for this user, then show the folder and the browser's extensions page."""
        from .browser import install as helper_install
        from .browser.helper import EXES
        try:
            helper_install.install()
        except helper_install.HelperInstallError as exc:
            raise ServiceError(str(exc)) from exc
        try:
            from .platform.windows.apps import chosen_browser
            exe = chosen_browser(self.c.settings.get("apps.browser"))[0] or "chrome.exe"
        except Exception:
            exe = "chrome.exe"
        kind = EXES.get(exe.lower(), "edge")
        if kind not in helper_install.EXTENSIONS_PAGE:         # e.g. Firefox: use Chrome, else Edge
            exe, kind = ("chrome.exe", "chrome") if helper_install.browser_path("chrome.exe") else ("msedge.exe", "edge")
        helper_install.open_setup(helper_install.browser_path(exe), kind)
        return self.rpc_browser_helper()

    def rpc_browser_helper_remove(self) -> dict:
        from .browser import install as helper_install
        helper_install.remove()
        return self.rpc_browser_helper()

    def rpc_try(self, text: str) -> dict:
        """'Try three sample commands': run one, exactly as if you'd typed it."""
        text = str(text or "").strip()[:200]
        if not text:
            raise ServiceError("Nothing to try.")
        self.b.submit_text(text)
        return {"sent": True}

    def rpc_close(self) -> dict:
        self.close()
        return {}

    def close(self) -> None:
        """The Settings window closed: let go of the mic and anything still listening."""
        self._stop_meter()
        self._pause_hotkeys(False)
        if self._wake_stop:
            self._wake_stop.set()
        if self.b.voice:
            self.b.voice.tts.stop()


def _usage_month() -> dict:
    from .brain.usage import Usage
    return Usage().month()


def _speech_engine(voice) -> dict | None:
    """Which speech model is in use, and where it runs (Settings → Performance)."""
    if voice is None:
        return None
    try:
        fast, accurate = voice.stt.plan()
        return {"model": fast, "second": accurate, "device": voice.stt.device}
    except Exception:
        return None

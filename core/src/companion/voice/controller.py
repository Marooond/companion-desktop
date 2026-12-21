"""Voice loop: hotkey / wake word -> listen -> transcribe -> (read back if unsure) -> run -> speak ->
listen briefly for a follow-up. States: idle, listening, thinking, speaking."""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

from ..router import RouteResult
from ..settings import app_data_dir, reply_mode
from ..timing import Trace
from .audio import Endpointer, MicError, Recorder, sounds_unfinished
from .hotkey import GlobalHotkey, HotkeyError
from .stt import Transcriber, stt_prompt
from .tts import Speaker

# SPEC Part C §6 "just do it" tier: run even when speech recognition was unsure
JUST_DO_IT = {
    "open_app", "open_site", "play_youtube", "play_spotify", "play_default", "quick_search", "media",
    "window_move", "window_snap", "window_state", "screenshot", "timer", "persona_simple", "undo", "dismiss",
}
# after these, the mic would hear the music/video, so no follow-up window
NO_FOLLOW_UP = {"play_youtube", "play_spotify", "play_default", "system"}

YES = re.compile(r"^(yes|yeah|yep|yup|sure|correct|right|that's right|do it|go ahead|ok|okay|please|affirmative)\b", re.I)
NO = re.compile(r"^(no|nope|nah|cancel|stop|don't|do not|never ?mind|wrong|forget it)\b", re.I)


def needs_readback(route: RouteResult, confidence: float, threshold: float) -> bool:
    """SPEC Part C §8: unsure transcript + anything beyond 'just do it' -> read the key detail back first."""
    if confidence >= threshold or not route.is_action:
        return False
    intents = [s["intent"] for s in route.slots.get("steps", [])] if route.intent == "sequence" else [route.intent]
    if any(i == "media" for i in intents) and route.slots.get("action") in ("mute", "unmute"):
        return False
    return any(i not in JUST_DO_IT for i in intents)


def follow_up_allowed(route: RouteResult | None) -> bool:
    if route is None or not route.is_action:
        return True
    intents = [s["intent"] for s in route.slots.get("steps", [])] if route.intent == "sequence" else [route.intent]
    if any(i in NO_FOLLOW_UP for i in intents):
        return False
    return not (route.intent == "media" and route.slots.get("action") in ("play", "next", "previous"))



class VoiceController:
    def __init__(self, companion, submit: Callable[[str, dict], None], *,
                 on_state: Callable[[str], None] = lambda s: None,
                 on_transcript: Callable[[str, float], None] = lambda t, c: None,
                 on_level: Callable[[float], None] = lambda v: None,
                 on_notice: Callable[[str], None] = lambda m: None):
        self.c = companion
        self.settings = companion.settings
        self.submit = submit
        self.on_state, self.on_transcript, self.on_level, self.on_notice = on_state, on_transcript, on_level, on_notice
        models = app_data_dir() / "models"
        self.stt = Transcriber(self.settings, models)
        self.tts = Speaker(self.settings, models, on_level=on_level)
        self.state = "idle"
        self._cancel = threading.Event()
        self._busy = threading.Lock()
        self._pending: tuple[str, float] | None = None
        self._last_route: RouteResult | None = None
        self.hotkey: GlobalHotkey | None = None
        self.hotkey_paused = False      # Settings is recording a new shortcut
        self.wake = None
        self.recorder_cls = None        # `companion bench` plays recordings through here

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._start_triggers()
        # the speech detector is small (~30 MB): warm it so the first press listens at once. The bigger
        # models load when listening starts (hidden behind your speech) unless the mode keeps them loaded.
        threading.Thread(target=Recorder.warm_up, name="vad-warmup", daemon=True).start()
        if self.settings.get("performance.mode") == "max" or self.settings.get("performance.keep_stt_loaded"):
            self.stt.preload_async(both=True)
            self.tts.preload_async()

    def stop(self) -> None:
        self._cancel.set()
        self.tts.stop()
        self._stop_triggers()

    def _start_triggers(self) -> None:
        """The push-to-talk shortcut and the wake word, as the settings say. Text reply mode only
        changes the replies: you can still talk to it."""
        self._start_hotkey()
        ww = self.settings.get("assistant.wake_word") or {}
        if ww.get("enabled") and ww.get("model"):
            from .wakeword import WakeWordListener
            self.wake = WakeWordListener(ww["model"], lambda: self.trigger("wake"),
                                         self.settings.get("voice.input_device"),
                                         float(ww.get("threshold", 0.5)))
            self.wake.start()

    def _start_hotkey(self) -> None:
        if self.hotkey or self.hotkey_paused:
            return
        combo = self.settings.get("assistant.push_to_talk") or "Ctrl+Space"
        try:
            self.hotkey = GlobalHotkey(combo, lambda: self.trigger("hotkey"))
            self.hotkey.start()
        except HotkeyError as exc:
            self.hotkey = None
            self.on_notice(str(exc))

    def _stop_hotkey(self) -> None:
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey.join()
            self.hotkey = None

    def _stop_triggers(self) -> None:
        self._stop_hotkey()
        if self.wake:
            self.wake.stop()
            self.wake = None

    def reconfigure(self) -> None:
        """Settings changed the shortcut, the wake word, the mic or text-only mode: apply it now."""
        self._stop_triggers()
        self._start_triggers()

    def pause_hotkey(self, paused: bool) -> None:
        """Let go of the talk shortcut while Settings records a new one, so Windows passes the keys
        through instead of starting to listen."""
        self.hotkey_paused = paused
        (self._stop_hotkey if paused else self._start_hotkey)()

    def pause_wake(self, paused: bool) -> None:
        """Let Settings use the mic (meter, wake-word tuning) without the wake word listening too."""
        if self.wake:
            (self.wake.pause if paused else self.wake.resume)()

    @property
    def hotkey_label(self) -> str:
        return self.hotkey.combo if self.hotkey else ""

    def _set(self, state: str) -> None:
        self.state = state
        self.on_state(state)

    # ---------------------------------------------------------------- triggers
    def trigger(self, source: str = "button") -> None:
        """Hotkey, wake word or mic button. Interrupts speech; pressing again while listening cancels."""
        if self.tts.speaking:
            self.tts.stop()
        if self.state == "listening":
            self._cancel.set()
            return
        if self.state == "thinking":
            return
        self._start_listening(follow_up=False, trace=Trace(source))

    def _start_listening(self, follow_up: bool, trace: Trace | None = None) -> None:
        # a follow-up can be requested from inside the turn that is just finishing: give it a moment
        if not self._busy.acquire(timeout=2.0 if follow_up else 0):
            return

        def run():
            try:
                self._listen(follow_up, trace)
            except MicError as exc:
                self._set("idle")
                self.on_notice(f"{exc}. Check the microphone in Windows sound settings.")
            except Exception as exc:
                self._set("idle")
                self.on_notice(f"Voice error: {exc!r}")
            finally:
                if self.wake:
                    self.wake.resume()
                self._busy.release()
        threading.Thread(target=run, name="listen", daemon=True).start()

    # ---------------------------------------------------------------- one turn
    def _listen(self, follow_up: bool, trace: Trace | None = None) -> None:
        trace = trace or Trace("follow_up")
        trace.info["model_was_loaded"] = bool(self.stt.loaded)
        self._cancel.clear()
        if self.wake:
            self.wake.pause()
        self.stt.preload_async(both=True)   # loads while you talk; a no-op once loaded
        self.tts.preload_async()
        self._set("listening")
        rec = (self.recorder_cls or Recorder)(self.settings.get("voice.input_device"), self.on_level,
                       self.settings.get("voice.mic_sensitivity"))
        hint = self._stt_hint()
        # transcribe as soon as you pause, and keep listening if it sounds like there's more to come
        ep = Endpointer(float(self.settings.get("voice.end_silence_ms") or 1200) / 1000,
                        check=lambda a: self.stt.transcribe(a, hint),
                        unfinished=lambda tr: sounds_unfinished(tr.text))
        audio = rec.record_utterance(
            start_timeout=float(self.settings.get("voice.follow_up_s") or 4) if follow_up else 7.0,
            cancel=self._cancel, endpointer=ep, trace=trace)
        if audio is None:
            self._set("idle")
            if self._pending and follow_up:
                self._pending = None
                self.on_notice("No answer, so I didn't do it.")
            elif not follow_up and not self._cancel.is_set():
                self.on_notice("I didn't hear anything.")
            return

        self._set("thinking")
        tr = ep.reuse(audio) or self.stt.transcribe(audio, hint)
        trace.mark("transcript")
        trace.info.update(stt_ms=round(tr.seconds * 1000), confidence=round(tr.confidence, 2))
        min_conf = float(self.settings.get("voice.stt_min_confidence") or 0.35)
        if not tr.text or tr.confidence < min_conf:
            if follow_up and not self._pending:
                self._set("idle")      # background noise during the follow-up window: ignore quietly
                return
            self.on_transcript(tr.text or "…", tr.confidence)
            self.say("Sorry, I didn't catch that.", follow_up=True)
            return
        self.on_transcript(tr.text, tr.confidence)

        if self._pending:
            text, _conf = self._pending
            self._pending = None
            if YES.match(tr.text.strip()):
                self.submit(text, {"input_mode": "voice", "stt_confidence": 1.0, "confirmed": True, "trace": trace})
                return
            if NO.match(tr.text.strip()):
                self.say("Okay, I won't.")
                return
            # anything else is a fresh command

        route = self.c.route(tr.text)
        threshold = float(self.settings.get("voice.stt_threshold") or 0.6)
        if needs_readback(route, tr.confidence, threshold):
            self._pending = (tr.text, tr.confidence)
            self.say(f"Did you say: {tr.text.rstrip('.?!')}?", follow_up=True)
            return
        self.submit(tr.text, {"input_mode": "voice", "stt_confidence": tr.confidence, "trace": trace})

    def _stt_hint(self) -> str:
        """Names the speech model should expect: open apps, layouts, screen names."""
        try:
            return stt_prompt(self.c.vocabulary())
        except Exception:
            return ""

    # ---------------------------------------------------------------- replies
    def on_outcome(self, route: RouteResult, outcome, meta: dict) -> None:
        """Called once a command finished. Speaks for voice input (or always, if the user asked)."""
        self._last_route = route
        voice = meta.get("input_mode") == "voice"
        if not self.should_speak(meta):
            if voice:
                self._set("idle")
            return
        # Claude's reply may already have been said while it streamed in
        self.say(meta.get("say") or outcome.message, follow_up=voice and follow_up_allowed(route),
                 queued=bool(getattr(outcome, "spoken", False)))

    def should_speak(self, meta: dict) -> bool:
        voice = meta.get("input_mode") == "voice"
        return reply_mode(self.settings) != "text" and bool(voice or self.settings.get("voice.always_speak"))

    def say(self, text: str, follow_up: bool = False, queued: bool = False) -> None:
        if not queued:
            self.tts.speak(text)
        self._set("speaking")

        def after():
            self.tts.wait(60)
            if self.state != "speaking":       # interrupted: a new turn has already started
                return
            if follow_up and float(self.settings.get("voice.follow_up_s") or 4) > 0 and not self._media_playing():
                time.sleep(0.25)               # let the speaker's echo die away
                self._set("idle")
                self._start_listening(follow_up=True)
            else:
                self._set("idle")
        threading.Thread(target=after, name="after-speech", daemon=True).start()

    @staticmethod
    def _media_playing() -> bool:
        try:
            from ..platform.windows import init_thread, media
            init_thread()
            return media.current().status == "playing"
        except Exception:
            return False

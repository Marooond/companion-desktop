"""What the Settings window may change, and what values are allowed (SPEC Part E).

Every change from the Settings window goes through `validate()`: unknown keys are refused, values are
checked and normalised (trimmed text, clamped numbers, canonical shortcut spelling). The window can't
write anything the app doesn't understand, and a bad value never reaches settings.json.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

Validator = Callable[[Any], Any]

STYLES = ("nebula", "shapeshifter", "helix", "crystal", "dot")
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
FONTS = ("Inter", "Segoe UI Variable Text", "Segoe UI", "Arial", "Verdana", "Georgia", "Cascadia Code")
MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")
ESCALATION_MODELS = ("claude-sonnet-5-5", "claude-opus-5-5")
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q={query}",
    "bing": "https://www.bing.com/search?q={query}",
    "duckduckgo": "https://duckduckgo.com/?q={query}",
    "brave": "https://search.brave.com/search?q={query}",
    "ecosia": "https://www.ecosia.org/search?q={query}",
}
WAKE_MODELS = ("hey_jarvis", "hey_mycroft", "hey_rhasspy", "alexa")


class SettingError(ValueError):
    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    raise ValueError("should be on or off")


def _enum(*allowed: str) -> Validator:
    def check(v: Any) -> str:
        if isinstance(v, str) and v in allowed:
            return v
        raise ValueError(f"should be one of {', '.join(allowed)}")
    return check


def _num(lo: float, hi: float, integer: bool = False, nullable: bool = False) -> Validator:
    def check(v: Any):
        if v is None and nullable:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:   # NaN
            raise ValueError("should be a number")
        v = max(lo, min(hi, v))
        return int(round(v)) if integer else round(float(v), 3)
    return check


def _text(limit: int, nullable: bool = False) -> Validator:
    def check(v: Any):
        if v is None and nullable:
            return None
        if not isinstance(v, str):
            raise ValueError("should be text")
        v = re.sub(r"\s+", " ", v).strip()
        if len(v) > limit:
            raise ValueError(f"should be at most {limit} characters")
        return v or (None if nullable else "")
    return check


def _colour(v: Any) -> str:
    if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v.strip()):
        return v.strip().upper()
    raise ValueError("should be a colour like #38E1FF")


def _hotkey(v: Any) -> str:
    from ..voice.hotkey import HotkeyError, canonical_combo
    if not isinstance(v, str) or not v.strip():
        raise ValueError("needs a shortcut")
    try:
        return canonical_combo(v)
    except HotkeyError as exc:
        raise ValueError(str(exc)) from None


def _wake_model(v: Any):
    if v is None or v in WAKE_MODELS:
        return v
    if isinstance(v, str) and v.lower().endswith(".onnx") and Path(v).is_file():
        return v
    raise ValueError("should be one of the listed phrases or a .onnx model file that exists")


def _search(v: Any) -> str:
    if v in SEARCH_ENGINES.values():
        return v
    raise ValueError("should be one of the listed search engines")


def _aliases(v: Any) -> dict:
    if not isinstance(v, dict) or len(v) > 16:
        raise ValueError("should be a short list of names")
    out = {}
    for name, device in v.items():
        name = _text(30)(name).lower() if isinstance(name, str) else None
        if not name or not isinstance(device, str) or not device.strip():
            raise ValueError("each monitor needs a name")
        out[name] = device.strip()
    return out


def _voice(v: Any) -> str:
    from ..voice.catalog import is_known_voice
    if isinstance(v, str) and is_known_voice(v):
        return v
    raise ValueError("isn't one of the voices I can use")


SCHEMA: dict[str, Validator] = {
    # 2 · name & wake word
    "assistant.name": _text(40),
    "assistant.push_to_talk": _hotkey,
    "assistant.type_hotkey": _hotkey,
    "assistant.wake_word.enabled": _bool,
    "assistant.wake_word.model": _wake_model,
    "assistant.wake_word.threshold": _num(0.1, 0.95),
    # 3 · mic & speaker
    "voice.input_device": _text(200, nullable=True),
    "voice.output_device": _text(200, nullable=True),
    "voice.mic_sensitivity": _num(0, 1),
    # 4 · voice
    "voice.tts_voice": _voice,
    "voice.speed": _num(0.6, 1.6),
    "voice.pitch": _num(-4, 4, integer=True),
    "voice.volume": _num(0, 1),
    "voice.speak_replies": _bool,
    "voice.always_speak": _bool,
    "voice.text_only": _bool,
    "voice.follow_up_s": _num(0, 10, integer=True),
    # 5 · orb
    "orb.style": _enum(*STYLES),
    "orb.resting_colour": _colour,
    "orb.state_colours.thinking": _colour,
    "orb.state_colours.confirm": _colour,
    "orb.state_colours.error": _colour,
    "orb.state_colours.done": _colour,
    "orb.size_px": _num(40, 128, integer=True),
    "orb.position": _enum(*CORNERS, "free"),
    "orb.follow_cursor_monitor": _bool,
    "orb.opacity": _num(0.3, 1),
    "orb.animation": _enum("full", "reduced", "static"),
    "orb.shape_shift": _bool,
    # 6 · message box
    "message_box.style": _enum("glass", "solid", "minimal"),
    "message_box.font": _enum(*FONTS),
    "message_box.font_size": _num(11, 20, integer=True),
    "message_box.radius": _num(0, 24, integer=True),
    "message_box.max_width": _num(260, 560, integer=True),
    "message_box.anchor": _enum("beside-orb", "above-orb"),
    "message_box.auto_hide_s": _num(0, 30, integer=True),
    "message_box.theme": _enum("system", "light", "dark"),
    # 7 · personality
    "personality.preset": _enum("calm", "dry", "upbeat", "business"),
    "personality.custom": _text(300),
    "personality.verbosity": _enum("minimal", "brief", "detailed"),
    "personality.address_as": _text(40),
    # 8 · brain
    "brain.mode": _enum("router-only", "router+claude"),
    "brain.model": _enum(*MODELS),
    "brain.escalation_model": _enum(*ESCALATION_MODELS),
    "brain.allow_escalation": _bool,
    "brain.monthly_cap_gbp": _num(1, 1000, integer=True, nullable=True),
    # 9 · monitors
    "monitors.aliases": _aliases,
    "monitors.main": _text(200, nullable=True),
    # 10 · safety (locked)
    "safety.money_threshold_gbp": _num(0, 10000, integer=True),
    "safety.bulk_limit": _num(1, 100, integer=True),
    "safety.admin_commands": _enum("off", "ask"),
    "safety.confirm_method": _enum("click", "hotkey"),
    # 12 · apps
    "apps.browser": _enum("chrome", "edge", "default"),
    "apps.music": _enum("spotify", "youtube"),
    "apps.search_url": _search,
    # 13 · research
    "research.proof_screenshots": _bool,
    "research.strictness": _enum("official", "official+reference", "community"),
    "research.min_sources": _num(1, 5, integer=True),
    # 14 · performance & startup
    "performance.mode": _enum("eco", "balanced", "max"),
    "performance.launch_on_boot": _bool,
    "performance.keep_stt_loaded": _bool,
    # 15 · done
    "setup.completed": _bool,
}


def validate(changes: dict[str, Any], current: Callable[[str], Any]) -> dict[str, Any]:
    """Check and normalise a batch of changes. Raises SettingError naming the first bad key."""
    if not isinstance(changes, dict) or not changes:
        raise SettingError("", "Nothing to change.")
    out: dict[str, Any] = {}
    for key, value in changes.items():
        check = SCHEMA.get(key)
        if check is None:
            raise SettingError(key, f"'{key}' isn't a setting I know.")
        try:
            out[key] = check(value)
        except ValueError as exc:
            raise SettingError(key, f"{label(key)} {exc}.") from None

    def after(k: str) -> Any:
        return out[k] if k in out else current(k)

    # the two shortcuts can't be the same key
    talk, type_ = after("assistant.push_to_talk"), after("assistant.type_hotkey")
    if talk and type_ and talk == type_:
        key = "assistant.type_hotkey" if "assistant.type_hotkey" in out else "assistant.push_to_talk"
        raise SettingError(key, "The talk and typing shortcuts must be different.")
    return out


def label(key: str) -> str:
    """'voice.tts_voice' -> 'Tts voice': good enough for error messages."""
    last = key.rsplit(".", 1)[-1].replace("_", " ")
    return last[:1].upper() + last[1:]

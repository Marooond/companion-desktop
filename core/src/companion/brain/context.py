"""The live context sent with each request to Claude (SPEC Part C §1).

Compact on purpose (Part A, token-saving principle 2): window titles and the clipboard are trimmed
and redacted, and the vault contributes only the *names* of saved details, never their values.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from ..platform.base import number_monitors
from ..executor.action_log import redact

MAX_WINDOWS = 12
TITLE_CHARS = 70
CLIPBOARD_CHARS = 200


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _safe(fn: Callable[[], Any], default: Any = None) -> Any:
    try:
        return fn()
    except Exception:          # context is best-effort: a missing piece never blocks a request
        return default


def describe_window(w) -> str:
    if w is None:
        return "none"
    app = w.app_name or w.process_name.removesuffix(".exe")
    title = _clip(redact(w.title or ""), TITLE_CHARS)
    return f"{app} — {title}" if title and title != app else app


def monitors_block(platform, settings) -> list[str]:
    mons = _safe(platform.monitors, []) or []
    ordered = number_monitors(mons, settings.get("monitors.main"))
    aliases = {dev: name for name, dev in (settings.get("monitors.aliases") or {}).items()}
    main = settings.get("monitors.main")
    cursor = _safe(platform.cursor_monitor)
    lines = []
    for i, m in enumerate(ordered, 1):
        bits = [f"{i}: {m.rect.width}x{m.rect.height} at ({m.rect.left},{m.rect.top})"]
        if m.primary:
            bits.append("Windows primary")
        if (main and m.device == main) or (not main and m.primary):
            bits.append("main")
        if m.device in aliases:
            bits.append(f'alias "{aliases[m.device]}"')
        if cursor is not None and m.device == cursor.device:
            bits.append("cursor here")
        lines.append(", ".join(bits))
    return lines


def build(platform, settings, *, request: str, meta: dict, last_actions: list[str],
          vault_keys: list[str], default_browser: str | None = None, pointer: str = "") -> str:
    """The user message for one request: live context, then what the user said."""
    now = time.strftime("%A %d %B %Y, %H:%M")
    focused = _safe(platform.active_window)
    windows = _safe(lambda: platform.recent_windows(MAX_WINDOWS), []) or []
    clipboard = _safe(getattr(platform, "clipboard_text", lambda: ""), "") or ""
    mode = meta.get("input_mode", "text")
    conf = meta.get("stt_confidence")

    ctx = [f"time: {now}", f"input_mode: {mode}"]
    if mode == "voice" and conf is not None:
        ctx.append(f"stt_confidence: {float(conf):.2f}")
    ctx.append("monitors (numbered left to right):")
    ctx += [f"  {line}" for line in monitors_block(platform, settings)] or ["  unknown"]
    ctx.append(f"focused_window: {describe_window(focused)}")
    if windows:
        ctx.append("open_windows (most recent first):")
        ctx += [f"  {describe_window(w)}" for w in windows]
    ctx.append(f"default_browser: {default_browser or 'unknown'}")
    ctx.append("last_actions: " + ("; ".join(last_actions[-5:]) if last_actions else "none"))
    if clipboard.strip():
        ctx.append(f"clipboard_preview: {_clip(redact(clipboard), CLIPBOARD_CHARS)}")
    if pointer:
        ctx += pointer.splitlines()

    persona = {
        "name": settings.get("assistant.name") or "",
        "personality": settings.get("personality.preset"),
        "verbosity": settings.get("personality.verbosity"),
        "address_as": settings.get("personality.address_as") or "",
        "note": _clip(settings.get("personality.custom") or "", 300),
        "always_speak": bool(settings.get("voice.always_speak")),
        "reply_mode": settings.get("voice.reply") or "voice",
    }
    prefs = {
        "music_app": settings.get("apps.music"),
        "monitor_aliases": sorted((settings.get("monitors.aliases") or {}).keys()),
        "layouts": sorted((settings.get("layouts") or {}).keys()),
    }
    research = {
        "strictness": settings.get("research.strictness") or "official+reference",
        "min_sources": settings.get("research.min_sources") or 2,
        "proof_screenshots": "on" if settings.get("research.proof_screenshots", True) else "off",
    }
    conversation = meta.get("conversation") or "(new conversation)"

    def kv(d: dict) -> str:
        return "\n".join(f"{k}: {v}" for k, v in d.items() if v not in (None, "", []))

    return (
        "<context>\n" + "\n".join(ctx) + "\n</context>\n"
        f"<vault_keys>{', '.join(vault_keys) if vault_keys else 'none saved'}</vault_keys>\n"
        f"<conversation>\n{conversation}\n</conversation>\n"
        f"<persona>\n{kv(persona)}\n</persona>\n"
        f"<prefs>\n{kv(prefs)}\n</prefs>\n"
        f"<research>\n{kv(research)}\n</research>\n"
        f"<request>{request}</request>"
    )

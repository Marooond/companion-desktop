"""Media sessions (Windows media transport controls), master volume, and media-key fallback."""

from __future__ import annotations

import asyncio
import time

from ..base import MediaState
from . import win32

_STATUS = {"PLAYING": "playing", "PAUSED": "paused", "STOPPED": "stopped", "CLOSED": "none",
           "OPENED": "stopped", "CHANGING": "stopped"}


async def _manager():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
    return await M.request_async()


async def _describe(session) -> MediaState:
    if session is None:
        return MediaState()
    status = session.get_playback_info().playback_status
    st = _STATUS.get(getattr(status, "name", str(status)).upper(), "stopped")
    try:
        props = await session.try_get_media_properties_async()
        title, artist = props.title or "", props.artist or ""
    except Exception:
        title = artist = ""
    return MediaState(st, title, artist, session.source_app_user_model_id or "")


def current() -> MediaState:
    async def go():
        m = await _manager()
        return await _describe(m.get_current_session())
    try:
        return asyncio.run(go())
    except Exception:
        return MediaState()


def sessions() -> list[MediaState]:
    async def go():
        m = await _manager()
        return [await _describe(s) for s in m.get_sessions()]
    try:
        return asyncio.run(go())
    except Exception:
        return []


def command(action: str) -> MediaState:
    """play | pause | next | previous. Uses the media session; falls back to media keys."""
    async def go():
        m = await _manager()
        s = m.get_current_session()
        if s is None:
            return False
        fn = {"play": s.try_play_async, "pause": s.try_pause_async,
              "next": s.try_skip_next_async, "previous": s.try_skip_previous_async}[action]
        return bool(await fn())
    try:
        ok = asyncio.run(go())
    except Exception:
        ok = False
    if not ok:
        key = {"play": "media_play_pause", "pause": "media_play_pause",
               "next": "media_next", "previous": "media_prev"}[action]
        before = current().status
        if not (action == "play" and before == "playing") and not (action == "pause" and before == "paused"):
            win32.press([key])
    want = {"play": "playing", "pause": "paused"}.get(action)
    deadline = time.monotonic() + 1.5
    state = current()
    while want and state.status != want and time.monotonic() < deadline:
        time.sleep(0.1)
        state = current()
    return state


# ------------------------------------------------------------------------ volume
def _endpoint():
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def get_volume() -> tuple[int, bool]:
    ep = _endpoint()
    return int(round(ep.GetMasterVolumeLevelScalar() * 100)), bool(ep.GetMute())


def set_volume(percent: int) -> None:
    _endpoint().SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100, None)


def set_mute(muted: bool) -> None:
    _endpoint().SetMute(1 if muted else 0, None)

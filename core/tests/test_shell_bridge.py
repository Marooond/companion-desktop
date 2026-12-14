"""The overlay's background core: protocol messages, without the real OS (except one end-to-end run)."""

import json
import os
import queue
import subprocess
import sys

import pytest

from companion.app import Companion
from companion.router import RouteResult
from companion.shell_bridge import OVERLAY_WRITABLE, Bridge, shape_for, ui_settings

from fakes import FakePlatform


@pytest.fixture
def bridge(tmp_path, isolated_app_data):
    events: queue.Queue = queue.Queue()
    b = Bridge(Companion(platform=FakePlatform(tmp_path)), events.put, voice=False)
    b.start()
    b.events = events
    yield b
    b.shutdown()


def wait_for(b, ev, timeout=5):
    seen = []
    while True:
        msg = b.events.get(timeout=timeout)
        seen.append(msg)
        if msg["ev"] == ev:
            return msg


def test_ready_carries_what_the_overlay_needs(bridge):
    ready = wait_for(bridge, "ready")
    s = ready["settings"]
    assert s["orb"]["style"] == "nebula" and s["orb"]["size_px"] == 64
    assert s["message_box"]["max_width"] == 380
    assert s["performance"]["mode"] == "balanced"
    assert ready["brain"] == "router-only" and ready["voice"] is False


def test_typed_command_reports_route_then_outcome(bridge):
    bridge.handle({"cmd": "text", "text": "volume 30"})
    routed = wait_for(bridge, "routed")
    assert routed["intent"] == "media" and routed["shape"] == "play" and routed["input_mode"] == "text"
    out = wait_for(bridge, "outcome")
    assert out["status"] == "done" and out["message"] == "Volume 30."


def test_claude_requests_have_no_intent(bridge):
    bridge.handle({"cmd": "text", "text": "what's the weather like tomorrow?"})
    assert wait_for(bridge, "routed")["intent"] is None
    assert wait_for(bridge, "outcome")["status"] == "needs_claude"


def test_blank_text_is_ignored(bridge):
    wait_for(bridge, "ready")
    bridge.handle({"cmd": "text", "text": "   "})
    with pytest.raises(queue.Empty):
        while True:
            msg = bridge.events.get(timeout=0.3)
            assert msg["ev"] not in ("routed", "outcome")


def test_hello_registers_the_shell_as_ours(bridge):
    from companion.platform.windows import win32
    bridge.handle({"cmd": "hello", "pid": 424242})
    try:
        assert 424242 in win32.OWN_PIDS and bridge.shell_pid == 424242
    finally:
        win32.OWN_PIDS.discard(424242)


def test_overlay_can_only_change_its_own_settings(bridge):
    bridge.handle({"cmd": "set", "changes": {"orb.position": "free", "orb.free_position": [100, 200]}})
    orb = wait_for(bridge, "settings")["settings"]["orb"]
    assert orb["free_position"] == [100, 200] and orb["position"] == "free"
    # one forbidden key spoils the whole message: nothing is applied
    bridge.handle({"cmd": "set", "changes": {"orb.position": "top-left", "safety.money_threshold_gbp": 100000}})
    assert "can't change" in wait_for(bridge, "error")["text"]
    assert bridge.c.settings.get("safety.money_threshold_gbp") == 50
    assert bridge.c.settings.get("orb.position") == "free"
    bridge.handle({"cmd": "set", "changes": {}})
    assert wait_for(bridge, "error")
    assert all(not k.startswith(("safety", "vault", "privacy", "brain")) for k in OVERLAY_WRITABLE)


def test_persona_change_pushes_new_settings(bridge):
    bridge.handle({"cmd": "text", "text": "be purple"})
    s = wait_for(bridge, "settings")["settings"]
    assert s["orb"]["resting_colour"].lower() != "#38e1ff"


def test_sync_resends_ready_for_late_pages(bridge):
    wait_for(bridge, "ready")
    bridge.handle({"cmd": "sync"})
    assert wait_for(bridge, "ready")["settings"]["orb"]


def test_unknown_command_is_an_error_not_a_crash(bridge):
    bridge.handle({"cmd": "format_c_drive"})
    assert wait_for(bridge, "error")


def test_talk_without_voice_explains(bridge):
    bridge.handle({"cmd": "talk"})
    assert "type" in wait_for(bridge, "notice")["text"]


@pytest.mark.parametrize("route,shape", [
    (RouteResult("action", "media", {"action": "pause"}), "play"),
    (RouteResult("action", "play_youtube", {"query": "x"}), "play"),
    (RouteResult("action", "quick_search", {"query": "x"}), "search"),
    (RouteResult("action", "open_app", {"app": "x"}), "orb"),
    (RouteResult("action", "sequence", {"steps": [{"intent": "open_app", "slots": {}},
                                               {"intent": "play_spotify", "slots": {}}]}), "play"),
])
def test_shapes(route, shape):
    assert shape_for(route) == shape


def test_ui_settings_only_has_ui_keys(isolated_app_data):
    from companion.settings import Settings
    s = ui_settings(Settings())
    assert set(s) == {"orb", "message_box", "performance", "voice", "assistant"}
    assert set(s["voice"]) == {"speak_replies"}


def test_core_process_speaks_only_protocol_on_stdout(tmp_path):
    """The real `python -m companion core`: stray prints must never reach the shell's pipe."""
    env = {**os.environ, "COMPANION_HOME": str(tmp_path / "home"), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen([sys.executable, "-m", "companion", "core", "--no-voice"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
    try:
        p.stdin.write(json.dumps({"cmd": "hello", "pid": os.getpid()}) + "\n")
        p.stdin.write(json.dumps({"cmd": "text", "text": "thanks"}) + "\n")
        p.stdin.flush()
        seen = []
        for line in p.stdout:
            msg = json.loads(line)            # every line is a protocol message
            seen.append(msg["ev"])
            if msg["ev"] == "outcome":
                assert msg["message"] == "Any time."
                break
        assert seen[0] == "ready" and "routed" in seen
        p.stdin.close()                       # the shell going away ends the core
        assert p.wait(timeout=10) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_claude_events_reach_the_overlay(bridge):
    wait_for(bridge, "ready")
    bridge.c.speak_hook("Opening it.", {"input_mode": "text"})
    assert wait_for(bridge, "reply_partial")["text"] == "Opening it."
    bridge.c.notify("open_settings", "voice")
    assert wait_for(bridge, "open_settings")["section"] == "voice"
    bridge.c.notify("notice", "You've used £8.00 of this month's £10 Claude limit.")
    assert "£10" in wait_for(bridge, "notice")["text"]


def test_claude_settings_changes_apply_like_settings_does(bridge):
    wait_for(bridge, "ready")
    bridge.c.settings.update({"orb.size_px": 80}, source="claude")     # what the plan step does
    bridge.c.notify("settings_changes", {"orb.size_px": 80})
    assert wait_for(bridge, "settings")["settings"]["orb"]["size_px"] == 80


# ---------------------------------------------------------------- the Review card window
@pytest.fixture
def form_bridge(bridge):
    import json as _json

    from fakes import FakeBrowser
    page = FakeBrowser(bridge.c.platform)
    forms = bridge.c.executor.actions.forms
    forms._vault = lambda: _json.loads(_json.dumps({"fields": {"full_name": "Sam Rivers",
                                                               "email": "sam@uni.example.ac.uk"}, "custom": []}))
    forms.sleep = lambda s: None
    bridge.page = page
    return bridge


def test_filling_a_form_opens_the_card_window_without_its_data(form_bridge):
    form_bridge.handle({"cmd": "text", "text": "fill in this form"})
    opened = wait_for(form_bridge, "review_open")
    assert opened == {"ev": "review_open"}                     # the card's contents go only to its window
    assert wait_for(form_bridge, "outcome")["status"] == "needs_confirmation"
    form_bridge.handle({"cmd": "review", "from": "review", "id": 7, "method": "get"})
    reply = wait_for(form_bridge, "reply")
    assert reply["to"] == "review" and reply["ok"] and reply["result"]["submit"] == "Join"


@pytest.mark.parametrize("sender", ["main", "settings", None])
def test_only_the_card_window_can_confirm(form_bridge, sender):
    form_bridge.handle({"cmd": "text", "text": "fill in this form"})
    wait_for(form_bridge, "outcome")
    card = form_bridge.c.executor.actions.forms.card()
    form_bridge.c.executor.actions.forms.clock = lambda: 1e12        # well past the one-second wait
    form_bridge.handle({"cmd": "review", "from": sender, "id": 1, "method": "confirm",
                        "params": {"id": card["id"], "version": card["version"]}})
    reply = wait_for(form_bridge, "reply")
    assert not reply["ok"] and "Only the Review card" in reply["error"]["message"]
    assert form_bridge.page.pressed == []


def test_closing_the_card_window_cancels(form_bridge):
    form_bridge.handle({"cmd": "text", "text": "fill in this form"})
    wait_for(form_bridge, "outcome")
    form_bridge.handle({"cmd": "review_closed", "from": "review"})
    assert wait_for(form_bridge, "review_closed") == {"ev": "review_closed"}
    out = wait_for(form_bridge, "outcome")
    assert out["message"] == "Cancelled. Nothing was sent." and form_bridge.page.pressed == []

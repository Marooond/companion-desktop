"""Executor behaviour: actions, undo log, confirmation gate, settings locks and log redaction."""

import json

import pytest
from fakes import LEFT, MAIN, FakePlatform

from companion.executor import ConfirmGate, Executor
from companion.executor.action_log import ActionLog, redact
from companion.settings import LockedSettingError, Settings


@pytest.fixture
def plat(tmp_path):
    return FakePlatform(tmp_path)


@pytest.fixture
def settings(isolated_app_data):
    return Settings()


@pytest.fixture
def ex(plat, settings, tmp_path):
    return Executor(plat, settings, action_log=ActionLog(tmp_path))


def run(ex, router, said):
    return ex.handle(router.route(said))


# ---------------------------------------------------------------- undo
def test_volume_and_undo(ex, router, plat):
    out = run(ex, router, "volume 30")
    assert out.ok and out.verified and plat.volume == 30
    out = run(ex, router, "undo that")
    assert out.ok and plat.volume == 50


def test_undo_order_is_last_first(ex, router, plat):
    run(ex, router, "volume 20")
    run(ex, router, "volume 80")
    run(ex, router, "undo")
    assert plat.volume == 20
    run(ex, router, "undo")
    assert plat.volume == 50
    assert run(ex, router, "undo").message == "Nothing to undo."


def test_window_move_and_undo(ex, router, plat):
    win = plat.active_window()
    out = run(ex, router, "move this to the left monitor")
    assert out.ok and out.verified and plat.where[win.hwnd] == LEFT
    run(ex, router, "undo")
    assert plat.where[win.hwnd] == MAIN and plat.placement[win.hwnd] == "normal"


def test_move_to_other_monitor_picks_the_one_not_in_use(ex, router, plat):
    win = plat.active_window()
    run(ex, router, "move this to the other screen")
    assert plat.where[win.hwnd] == LEFT


def test_main_monitor_uses_saved_alias_over_primary(ex, router, plat, settings):
    settings.update({"monitors.main": LEFT.device}, source="settings_ui")
    win = plat.active_window()
    run(ex, router, "move this to my main monitor")
    assert plat.where[win.hwnd] == LEFT


def test_radio_and_undo(ex, router, plat):
    out = run(ex, router, "bluetooth on")
    assert out.ok and plat.radios["bluetooth"] is True
    run(ex, router, "undo")
    assert plat.radios["bluetooth"] is False


def test_radio_already_in_state_has_no_undo(ex, router, plat):
    out = run(ex, router, "wifi on")
    assert "already" in out.message and out.undo is None


def test_brightness_step_and_undo(ex, router, plat):
    run(ex, router, "brightness up")
    assert plat.brightness == [90, 70]
    run(ex, router, "undo")
    assert plat.brightness == [80, 60]


def test_media_pause_verified(ex, router, plat):
    plat.media.status = "playing"
    out = run(ex, router, "pause")
    assert out.ok and out.verified and plat.media.status == "paused"


def test_screenshot_undo_bins_file(ex, router, plat):
    out = run(ex, router, "screenshot this")
    shot = next(f for f in plat.tmp.iterdir() if f.suffix == ".png")
    assert out.ok and shot.exists()
    run(ex, router, "undo")
    assert not shot.exists()


def test_timer_undo_cancels(ex, router, plat):
    out = run(ex, router, "timer 10 minutes")
    assert out.ok and "10 minutes" in out.message
    out = run(ex, router, "undo")
    assert out.message == "Timer cancelled."


def test_open_app_launches_then_focuses(ex, router, plat):
    run(ex, router, "open spotify")
    assert ("launch", "Spotify") in plat.calls
    plat.focus(plat.windows[min(plat.windows)])  # something else in front
    out = run(ex, router, "open spotify")
    assert out.message == "Switched to Spotify."
    assert plat.calls.count(("launch", "Spotify")) == 1


def test_close_with_unsaved_changes_hands_over(ex, router, plat):
    plat.close_result = "prompting"
    out = run(ex, router, "close this")
    assert out.status == "needs_attention" and "unsaved" in out.message


def test_close_and_undo_reopens(ex, router, plat):
    run(ex, router, "open spotify")
    out = run(ex, router, "close spotify")
    assert out.ok and not plat.find_app_windows("Spotify")
    run(ex, router, "undo")
    assert plat.find_app_windows("Spotify")


# ---------------------------------------------------------------- keyboard, mouse, sequences
def test_keys_go_to_the_target_window(ex, router, plat):
    win = plat.active_window()
    out = run(ex, router, "press control shift t")
    assert out.ok and ("keys", ("ctrl", "shift", "t"), win.hwnd) in plat.calls


def test_typing_refused_if_window_cant_be_focused(ex, router, plat):
    plat.foreground_ok = False
    out = run(ex, router, "type hello")
    assert out.status == "failed"


def test_sequence_minimise_and_put_left(ex, router, plat):
    win = plat.active_window()
    out = run(ex, router, "minimise this and put it in the left so i can see both")
    assert out.ok
    assert plat.placement[win.hwnd] == "snap-left"
    run(ex, router, "undo")
    assert plat.placement[win.hwnd] == "normal"


def test_sequence_carries_it_to_the_opened_app(ex, router, plat):
    run(ex, router, "open spotify and move it to the left monitor")
    spotify = plat.find_app_windows("Spotify")[0]
    assert plat.where[spotify.hwnd] == LEFT


def test_sequence_stops_at_first_failure(ex, router, plat):
    out = run(ex, router, "open spotify and close vs code")
    assert out.status == "failed" and "isn't open" in out.message


# ---------------------------------------------------------------- settings by voice
def test_persona_colour_and_undo(ex, router, settings):
    old = settings.get("orb.resting_colour")
    run(ex, router, "be purple")
    assert settings.get("orb.resting_colour") == "#A47CFF"
    run(ex, router, "undo")
    assert settings.get("orb.resting_colour") == old


def test_settings_saved_to_app_data_not_repo(ex, router, settings, isolated_app_data):
    run(ex, router, "talk faster")
    saved = json.loads((isolated_app_data / "settings.json").read_text())
    assert saved["voice"]["speed"] == 1.1


def test_locked_settings_refuse_voice_and_claude(settings):
    for key in ("safety.money_threshold_gbp", "brain.monthly_cap_gbp", "vault.anything", "privacy.x"):
        with pytest.raises(LockedSettingError):
            settings.update({key: 1}, source="router")
        with pytest.raises(LockedSettingError):
            settings.update({key: 1}, source="claude")
    settings.update({"safety.bulk_limit": 5}, source="settings_ui")
    assert settings.get("safety.bulk_limit") == 5


def test_layout_save_and_restore(ex, router, plat, settings):
    out = run(ex, router, "save this layout as study")
    assert out.ok and settings.get("layouts.study")
    out = run(ex, router, "study mode")
    assert out.ok


# ---------------------------------------------------------------- confirmation gate
def test_sensitive_tool_refused_without_token(ex):
    out = ex.run_tool("email.send", {"to": "a@example.com"})
    assert out.status == "refused"


def test_token_bound_to_exact_args_and_single_use(ex):
    args = {"to": "a@example.com", "body": "hi"}
    token = ex.gate.issue("email.send", args)
    assert ex.run_tool("email.send", {**args, "to": "b@example.com"}, token).status == "refused"
    token = ex.gate.issue("email.send", args)
    assert ex.run_tool("email.send", args, token).status != "refused"
    assert ex.run_tool("email.send", args, token).status == "refused"  # reused


def test_token_expires():
    now = [0.0]
    gate = ConfirmGate(clock=lambda: now[0])
    token = gate.issue("file.delete", {"path": "x"})
    now[0] = 10_000
    assert gate.consume(token, "file.delete", {"path": "x"}) is False


def test_handoff_goes_to_brain_stub(ex, router):
    out = run(ex, router, "what's this error")
    assert out.status == "needs_claude"


# ---------------------------------------------------------------- logging
def test_action_log_written_and_redacted(ex, router, tmp_path):
    run(ex, router, "type my card 4111 1111 1111 1111 and email me at someone@example.com")
    run(ex, router, "volume 40")
    log = next(tmp_path.glob("actions-*.jsonl")).read_text()
    assert "4111" not in log and "someone@example.com" not in log
    assert '"intent": "media"' in log


def test_redact_keys():
    fake = "sk-ant-api03-" + "x" * 40
    assert "sk-ant" not in redact(f"key={fake}")


# ---------------------------------------------------------------- complex commands, end to end
def test_open_play_and_snap_in_order(ex, router, plat):
    out = run(ex, router, "open spotify, play some lofi and snap it to the left")
    assert out.ok, out.message
    spotify = plat.find_app_windows("Spotify")[0]
    assert plat.placement[spotify.hwnd] == "snap-left"
    assert any(c[0] == "spotify" or "lofi" in str(c) for c in plat.calls)


def test_minimise_everything_else_and_undo(ex, router, plat):
    other = plat.active_window()
    out = run(ex, router, "open spotify and minimise everything else")
    assert out.ok and "except Spotify" in out.message
    spotify = plat.find_app_windows("Spotify")[0]
    assert plat.placement[other.hwnd] == "minimise" and plat.placement[spotify.hwnd] != "minimise"
    assert plat.active_window().hwnd == spotify.hwnd
    run(ex, router, "undo")
    assert plat.placement[other.hwnd] == "normal"


def test_a_part_not_understood_runs_nothing_and_says_which(ex, router, plat):
    out = run(ex, router, "open spotify, make me a sandwich and snap it left")
    assert out.status == "needs_claude" and "make me a sandwich" in out.message
    assert plat.calls == []


# -- screen numbers: 1 is the main screen, then the others from the left
def test_second_monitor_is_the_one_that_is_not_main(ex, router, plat):
    win = plat.active_window()
    run(ex, router, "move this to my second monitor")
    assert plat.where[win.hwnd] == LEFT
    run(ex, router, "move this to monitor 1")
    assert plat.where[win.hwnd] == MAIN


def test_second_monitor_follows_the_main_one_picked_in_settings(ex, router, plat, settings):
    settings.update({"monitors.main": LEFT.device}, source="settings_ui")
    win = plat.active_window()
    run(ex, router, "move this to the second screen")
    assert plat.where[win.hwnd] == MAIN


def test_left_and_right_still_mean_left_and_right(ex, router, plat):
    win = plat.active_window()
    run(ex, router, "move this to the left monitor")
    assert plat.where[win.hwnd] == LEFT
    run(ex, router, "move this to the right monitor")
    assert plat.where[win.hwnd] == MAIN


def test_a_main_monitor_that_is_unplugged_falls_back_to_windows(settings):
    from companion.platform.base import main_monitor, number_monitors
    assert main_monitor([LEFT, MAIN], "gone") == MAIN
    assert number_monitors([LEFT, MAIN], "gone") == [MAIN, LEFT]
    assert main_monitor([]) is None


def test_open_on_my_second_monitor(ex, router, plat):
    out = run(ex, router, "open spotify on my second monitor")
    assert out.ok and plat.where[plat.active_window().hwnd] == LEFT

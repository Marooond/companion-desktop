"""Router intent matching (SPEC Part B), including misheard speech."""

import pytest

from companion.router.text import normalise, parse_duration, parse_number, parse_percent


def check(router, said, intent, **slots):
    r = router.route(said)
    assert r.is_action, f"{said!r} was handed off: {r.reason}"
    assert r.intent == intent, f"{said!r} -> {r.intent} {r.slots}"
    for k, v in slots.items():
        assert r.slots.get(k) == v, f"{said!r}: slot {k}={r.slots.get(k)!r}, expected {v!r}"
    assert r.confidence >= 0.85
    return r


def handoff(router, text):
    r = router.route(text)
    assert not r.is_action, f"{text!r} should go to Claude but routed to {r.intent} {r.slots}"
    return r


# ---------------------------------------------------------------- open_site / open_app
@pytest.mark.parametrize("text", [
    "open youtube", "Open YouTube.", "go to youtube", "open you tube", "please open youtube for me",
    "can you open youtube", "open yutube",
])
def test_open_youtube(router, text):
    check(router, text, "open_site", site="youtube", url="https://www.youtube.com")


@pytest.mark.parametrize("text", ["open you too", "Open you too.", "go to you too", "open u tube"])
def test_misheard_youtube(router, text):
    check(router, text, "open_site", site="youtube")


@pytest.mark.parametrize("text,site", [
    ("go to gmail", "gmail"), ("open g mail", "gmail"), ("open gee mail", "gmail"),
    ("open my email", "gmail"), ("go to git hub", "github"), ("open red it", "reddit"),
    ("open net flicks", "netflix"), ("open chat gpt", "chatgpt"), ("visit wikipedia", "wikipedia"),
])
def test_open_site_variants(router, text, site):
    check(router, text, "open_site", site=site)


def test_open_url(router):
    check(router, "go to bbc.co.uk/sport", "open_site", url="https://bbc.co.uk/sport")


@pytest.mark.parametrize("text,app", [
    ("open spotify", "Spotify"), ("launch vs code", "Visual Studio Code"),
    ("open v s code", "Visual Studio Code"), ("launch visual studio code", "Visual Studio Code"),
    ("open chrome", "Google Chrome"), ("start discord", "Discord"), ("open spot if i", "Spotify"),
    ("open disc cord", "Discord"), ("open calculator", "Calculator"), ("open calc", "Calculator"),
    ("open the notepad app", "Notepad"), ("switch to edge", "Microsoft Edge"),
    ("show me my files", "File Explorer"), ("open spottify", "Spotify"), ("open notpad", "Notepad"),
])
def test_open_app(router, text, app):
    check(router, text, "open_app", app=app)


def test_app_wins_over_site_with_same_name(router):
    check(router, "open spotify", "open_app", app="Spotify")
    check(router, "open the spotify website", "open_site", site="spotify")
    check(router, "go to discord in the browser", "open_site", site="discord")


@pytest.mark.parametrize("text", [
    "open the thing from yesterday", "open my essay", "open chrome and the thing from yesterday",
])
def test_open_unknown_or_compound_goes_to_claude(router, text):
    handoff(router, text)


# ---------------------------------------------------------------- play
@pytest.mark.parametrize("text,query", [
    ("play lofi hip hop on youtube", "lofi hip hop"),
    ("open youtube and play cat videos", "cat videos"),
    ("open you too and play minecraft music", "minecraft music"),
    ("play bohemian rhapsody on you too", "bohemian rhapsody"),
    ("go to youtube and then play the news", "the news"),
])
def test_play_youtube(router, text, query):
    check(router, text, "play_youtube", query=query)


@pytest.mark.parametrize("text,query", [
    ("play bohemian rhapsody on spotify", "bohemian rhapsody"),
    ("open spotify and play taylor swift", "taylor swift"),
    ("play you too on spotify", "you too"),  # the band U2, not YouTube
    ("play don't stop me now on spot if i", "don't stop me now"),
])
def test_play_spotify(router, text, query):
    check(router, text, "play_spotify", query=query)


def test_play_without_platform_uses_default_music_app(router):
    check(router, "play some jazz", "play_default", query="jazz")


def test_play_with_extra_conditions_goes_to_claude(router):
    handoff(router, "play lofi on youtube unless it's late")
    handoff(router, "play something on my phone")


# ---------------------------------------------------------------- media
@pytest.mark.parametrize("text,action", [
    ("pause", "pause"), ("pause the music", "pause"), ("stop the video", "pause"),
    ("play", "play"), ("resume", "play"), ("unpause", "play"), ("play music", "play"),
    ("next", "next"), ("skip", "next"), ("skip this song", "next"), ("next track", "next"),
    ("previous song", "previous"), ("play the previous track", "previous"), ("go back a song", "previous"),
    ("mute", "mute"), ("mute the sound", "mute"), ("unmute", "unmute"),
])
def test_media_actions(router, text, action):
    check(router, text, "media", action=action)


@pytest.mark.parametrize("text,level", [
    ("volume 30", 30), ("volume thirty", 30), ("set volume to 45", 45), ("volume to 80 percent", 80),
    ("set the volume to twenty five", 25), ("volume 30%", 30), ("max volume", 100), ("volume per cent 5", None),
])
def test_volume_set(router, text, level):
    if level is None:
        handoff(router, text)
    else:
        check(router, text, "media", action="volume_set", level=level)


@pytest.mark.parametrize("text,delta", [
    ("volume up", 10), ("turn it up", 10), ("turn the volume down", -10), ("louder", 10),
    ("quieter", -10), ("volume up by 20", 20), ("turn up the volume", 10), ("lower the volume", -10),
])
def test_volume_step(router, text, delta):
    check(router, text, "media", action="volume_step", delta=delta)


# ---------------------------------------------------------------- windows
@pytest.mark.parametrize("text,monitor", [
    ("move this to my main monitor", "main"), ("move this to the other screen", "other"),
    ("move it to the left monitor", "left"), ("send this to my right screen", "right"),
    ("put this on the second monitor", "2"), ("move this to monitor 2", "2"),
    ("move this to the primary display", "main"), ("move this to my laptop screen", "alias:laptop"),
    ("move it over to the left", "left"),
])
def test_window_move_active(router, text, monitor):
    check(router, text, "window_move", monitor=monitor, window="active")


def test_window_move_named_app(router):
    check(router, "move spotify to the other monitor", "window_move", app="Spotify", monitor="other")
    check(router, "move vs code to my main screen", "window_move", app="Visual Studio Code")


def test_window_move_to_unknown_place_goes_to_claude(router):
    handoff(router, "move this to the kitchen")
    handoff(router, "move my essay to documents")


@pytest.mark.parametrize("text,mode", [
    ("snap left", "left"), ("snap this to the right", "right"), ("snap it left", "left"),
    ("move this to the left half", "left"), ("split screen", "split"),
    ("split screen these two", "split"), ("put these two side by side", "split"),
])
def test_window_snap(router, text, mode):
    check(router, text, "window_snap", mode=mode)


def test_snap_named_app(router):
    check(router, "snap chrome to the left", "window_snap", mode="left", app="Google Chrome")


@pytest.mark.parametrize("text", ["close this", "close it", "close the window", "close this window"])
def test_close_active(router, text):
    check(router, text, "close", window="active")


def test_close_named_app(router):
    check(router, "close chrome", "close", window="app", app="Google Chrome")
    check(router, "quit spotify", "close", app="Spotify")


@pytest.mark.parametrize("text", ["close all windows", "close everything"])
def test_close_bulk_or_tabs_goes_to_claude(router, text):
    handoff(router, text)


# ---------------------------------------------------------------- layouts
def test_layouts(router):
    check(router, "study mode", "layout", action="restore", name="study")
    check(router, "load my work layout", "layout", action="restore", name="work")
    check(router, "save this layout as gaming", "layout", action="save", name="gaming")
    check(router, "remember this setup as coding mode", "layout", action="save", name="coding")
    r = handoff(router, "gaming mode")
    assert "no saved layout" in r.reason


# ---------------------------------------------------------------- search
def test_quick_search(router):
    check(router, "search best pizza in oxford", "quick_search", query="best pizza in oxford")
    check(router, "google rust lifetimes", "quick_search", query="rust lifetimes")
    check(router, "look up the weather", "quick_search", query="the weather")
    handoff(router, "search for cat videos on youtube")


# ---------------------------------------------------------------- timers
@pytest.mark.parametrize("text,seconds", [
    ("timer 10 minutes", 600), ("set a timer for ten minutes", 600), ("10 minute timer", 600),
    ("remind me in 20 mins", 1200), ("set a timer for an hour and a half", 5400),
    ("timer for half an hour", 1800), ("set a timer for 90 seconds", 90),
    ("timer for 1 hour 15 minutes", 4500), ("set a timer for twenty five minutes", 1500),
])
def test_timer(router, text, seconds):
    check(router, text, "timer", seconds=seconds)


def test_reminder_label(router):
    check(router, "remind me in 20 minutes to take the pizza out", "timer", seconds=1200,
          label="take the pizza out")
    check(router, "remind me to check in with tom in 10 minutes", "timer", seconds=600,
          label="check in with tom")


def test_reminder_with_clock_time_goes_to_claude(router):
    handoff(router, "remind me at 5pm to call mum")
    handoff(router, "remind me tomorrow")


# ---------------------------------------------------------------- system
@pytest.mark.parametrize("text,slots", [
    ("lock pc", {"action": "lock"}), ("lock my computer", {"action": "lock"}), ("lock", {"action": "lock"}),
    ("bluetooth on", {"action": "radio", "radio": "bluetooth", "on": True}),
    ("turn off wifi", {"action": "radio", "radio": "wifi", "on": False}),
    ("wi-fi off", {"action": "radio", "radio": "wifi", "on": False}),
    ("turn the blue tooth off", {"action": "radio", "radio": "bluetooth", "on": False}),
    ("disable bluetooth", {"action": "radio", "radio": "bluetooth", "on": False}),
    ("brightness 50", {"action": "brightness_set", "level": 50}),
    ("set brightness to seventy", {"action": "brightness_set", "level": 70}),
    ("brightness up", {"action": "brightness_step", "delta": 10}),
    ("dim the screen", {"action": "brightness_step", "delta": -10}),
    ("make the screen brighter", {"action": "brightness_step", "delta": 10}),
])
def test_system(router, text, slots):
    check(router, text, "system", **slots)


# ---------------------------------------------------------------- screenshot
@pytest.mark.parametrize("text,slots", [
    ("screenshot this", {"target": "window"}), ("take a screenshot", {"target": "window"}),
    ("screen shot this", {"target": "window"}),
    ("screenshot main monitor", {"target": "monitor", "monitor": "main"}),
    ("screenshot the other screen", {"target": "monitor", "monitor": "other"}),
    ("screenshot everything", {"target": "all"}),
    ("screenshot my screen", {"target": "monitor", "monitor": "current"}),
])
def test_screenshot(router, text, slots):
    check(router, text, "screenshot", **slots)


# ---------------------------------------------------------------- persona
def test_persona(router):
    check(router, "talk faster", "persona_simple", key="voice.speed", delta=0.1)
    check(router, "speak a bit slower", "persona_simple", key="voice.speed", delta=-0.1)
    check(router, "be purple", "persona_simple", key="orb.resting_colour", value="#A47CFF")
    check(router, "change your colour to green", "persona_simple", key="orb.resting_colour")
    handoff(router, "be nicer to me")


# ---------------------------------------------------------------- undo
@pytest.mark.parametrize("text", ["undo", "undo that", "undo it", "take that back", "undo what you just did"])
def test_undo(router, text):
    check(router, text, "undo")


# ---------------------------------------------------------------- always to Claude
@pytest.mark.parametrize("text", [
    "what's this error", "how old is yone", "what's on my other monitor?",
    "email my lecturer saying i'll be late", "delete my downloads folder",
    "fill in the society sign up form", "order the same phone charger again on amazon",
    "send this to tom", "uninstall steam", "type my password", "summarise what i copied",
    "make this formal", "", "   ",
])
def test_goes_to_claude(router, text):
    handoff(router, text)


def test_low_confidence_goes_to_claude(router):
    r = handoff(router, "open spaghetti")
    assert r.reason


def test_ambiguous_app_goes_to_claude(router):
    # "microsoft" is part of both "Microsoft Edge" and "Microsoft Teams"
    r = handoff(router, "open microsoft")
    assert "ambiguous" in r.reason


# ---------------------------------------------------------------- parsers
def test_normalise_strips_politeness_and_flags_questions():
    assert normalise("Could you please open Spotify for me?")[0] == "open spotify"
    assert normalise("what time is it")[1] is True
    assert normalise("open spotify")[1] is False


@pytest.mark.parametrize("phrase,value", [
    ("30", 30), ("thirty", 30), ("thirty five", 35), ("twenty-five", 25), ("a hundred", 100),
    ("2.5", 2.5), ("banana", None),
])
def test_parse_number(phrase, value):
    assert parse_number(phrase) == value


def test_parse_percent_bounds():
    assert parse_percent("150") is None
    assert parse_percent("to 30%") == 30


def test_parse_duration_rejects_junk():
    assert parse_duration("ten bananas") is None
    assert parse_duration("tomorrow") is None
    assert parse_duration("10m") == 600


# ---------------------------------------------------------------- window states (keyboard & mouse reach)
@pytest.mark.parametrize("text,state", [
    ("minimise this", "minimise"), ("minimize the window", "minimise"), ("minimise", "minimise"),
    ("hide this", "minimise"), ("maximise it", "maximise"), ("make it bigger", "maximise"),
    ("make this full screen", "maximise"), ("restore this", "restore"), ("make it smaller", "restore"),
    ("shrink it down", "restore"), ("unmaximise this", "restore"), ("show desktop", "show_desktop"),
    ("minimise everything", "show_desktop"), ("show the desktop", "show_desktop"),
])
def test_window_state(router, text, state):
    check(router, text, "window_state", state=state)


def test_window_state_named_app(router):
    check(router, "minimise spotify", "window_state", state="minimise", window="app", app="Spotify")
    check(router, "maximise vs code", "window_state", state="maximise", app="Visual Studio Code")


@pytest.mark.parametrize("text,mode", [
    ("put it in the left", "left"), ("put this on the right side", "right"),
    ("snap it to the top left", "top-left"), ("put this in the bottom right corner", "bottom-right"),
    ("move this to the upper right quarter", "top-right"), ("snap to the top", "top"),
    ("left half", "left"), ("put it on the bottom half of the screen", "bottom"),
])
def test_snap_positions(router, text, mode):
    check(router, text, "window_snap", mode=mode)


def test_move_to_the_left_still_means_left_monitor(router):
    check(router, "move it to the left", "window_move", monitor="left")


# ---------------------------------------------------------------- keyboard & mouse input
@pytest.mark.parametrize("text,keys", [
    ("press control c", ["ctrl", "c"]), ("press ctrl+shift+t", ["ctrl", "shift", "t"]),
    ("press alt f4", ["alt", "f4"]), ("hit enter", ["enter"]), ("press the escape key", ["esc"]),
    ("press the windows key", ["win"]), ("press page down", ["pagedown"]), ("press f 5", ["f5"]),
    ("press control and z", ["ctrl", "z"]), ("press delete", ["delete"]),
    ("copy that", ["ctrl", "c"]), ("paste", ["ctrl", "v"]), ("select all", ["ctrl", "a"]),
    ("save", ["ctrl", "s"]), ("new tab", ["ctrl", "t"]), ("close this tab", ["ctrl", "w"]),
    ("reopen the last tab", ["ctrl", "shift", "t"]), ("refresh the page", ["f5"]),
    ("go back", ["alt", "left"]), ("alt tab", ["alt", "tab"]), ("switch windows", ["alt", "tab"]),
    ("zoom in", ["ctrl", "plus"]), ("redo", ["ctrl", "y"]),
])
def test_key_presses(router, text, keys):
    check(router, text, "input", action="keys", keys=keys)


def test_go_back_a_song_is_still_media(router):
    check(router, "go back a song", "media", action="previous")


def test_save_layout_is_not_ctrl_s(router):
    check(router, "save this layout as gaming", "layout", action="save")


def test_typing(router):
    check(router, "type hello world", "input", action="type", text="hello world")
    check(router, "type out see you at 5", "input", action="type", text="see you at 5")
    handoff(router, "type my address")
    handoff(router, "type my password")


def test_unknown_key_goes_to_claude(router):
    handoff(router, "press the big red button")
    handoff(router, "press control c v")


@pytest.mark.parametrize("text,slots", [
    ("scroll down", {"action": "scroll", "direction": "down", "amount": 5}),
    ("scroll up a bit", {"action": "scroll", "direction": "up", "amount": 3}),
    ("scroll down a lot", {"action": "scroll", "direction": "down", "amount": 15}),
    ("scroll down ten", {"action": "scroll", "direction": "down", "amount": 10}),
    ("click", {"action": "click", "button": "left", "double": False}),
    ("double click", {"action": "click", "double": True}),
    ("right click here", {"action": "click", "button": "right"}),
])
def test_scroll_and_click(router, text, slots):
    check(router, text, "input", **slots)


def test_click_on_named_thing_goes_to_claude(router):
    handoff(router, "click the blue submit button")


# ---------------------------------------------------------------- sequences
def test_minimise_and_put_on_left(router):
    r = check(router, "minimise the screen and put it in the left so i can have partial view", "sequence")
    steps = r.slots["steps"]
    assert [s["intent"] for s in steps] == ["window_state", "window_snap"]
    assert steps[0]["slots"]["state"] == "restore"   # un-maximise, don't hide it
    assert steps[1]["slots"]["mode"] == "left"


def test_open_two_things(router):
    r = check(router, "open chrome and spotify", "sequence")
    assert [s["slots"].get("app") for s in r.slots["steps"]] == ["Google Chrome", "Spotify"]


def test_sequence_of_three(router):
    r = check(router, "open spotify, move it to the other monitor and then maximise it", "sequence")
    assert [s["intent"] for s in r.slots["steps"]] == ["open_app", "window_move", "window_state"]


def test_play_then_other_action(router):
    r = check(router, "play lofi on youtube and then dim the screen", "sequence")
    assert r.slots["steps"][0]["intent"] == "play_youtube"


def test_sequence_with_unknown_part_goes_to_claude(router):
    handoff(router, "open spotify and make me a sandwich")
    handoff(router, "minimise this and email tom")


# ---- loose spoken phrasing found in voice testing ----

@pytest.mark.parametrize("text,level", [
    ("turn the volume down to thirty", 30), ("turn it down to half", 50), ("lower the volume to 10", 10),
    ("turn it up to eighty", 80), ("set the volume to half", 50), ("volume max", 100),
])
def test_volume_down_to_sets_the_level(router, text, level):
    check(router, text, "media", action="volume_set", level=level)


@pytest.mark.parametrize("text,delta", [
    ("make it a bit louder", 5), ("a little quieter", -5), ("even louder", 10), ("turn it down a bit", -5),
    ("turn up the volume a lot", 20), ("make the music quieter", -10), ("make the volume lower", -10),
])
def test_volume_loose_steps(router, text, delta):
    check(router, text, "media", action="volume_step", delta=delta)


def test_make_it_lower_is_ambiguous(router):
    assert not router.route("make it lower").is_action      # volume? brightness? a window? Claude decides


@pytest.mark.parametrize("text,action,value", [
    ("lower the brightness", "brightness_step", -10), ("raise the brightness a bit", "brightness_step", 5),
    ("turn the brightness down to 30", "brightness_set", 30), ("set brightness to max", "brightness_set", 100),
    ("make it brighter", "brightness_step", 10), ("make the screen darker", "brightness_step", -10),
])
def test_brightness_loose(router, text, action, value):
    r = router.route(text)
    assert r.intent == "system" and r.slots["action"] == action
    assert r.slots.get("delta", r.slots.get("level")) == value


@pytest.mark.parametrize("text", ["And do that.", "and do it", "Undo that."])
def test_misheard_undo(router, text):
    check(router, text, "undo")


@pytest.mark.parametrize("text,intent", [
    ("and then open notepad", "open_app"), ("then close it", "close"), ("also mute it", "media"),
])
def test_follow_up_openers(router, text, intent):
    assert router.route(text).intent == intent


# ---- complex, multi-part commands: every part understood, in order, or nothing runs ----

def steps_of(router, said):
    r = router.route(said)
    assert r.is_action, f"{said!r} was handed off: {r.reason} {r.slots}"
    steps = r.slots["steps"] if r.intent == "sequence" else [{"intent": r.intent, "slots": r.slots}]
    return [(s["intent"], s["slots"]) for s in steps]


def intents(router, said):
    return [i for i, _ in steps_of(router, said)]


@pytest.mark.parametrize("said, expected", [
    ("open spotify and play some lofi hip hop then snap it to the left", ["play_spotify", "window_snap"]),
    ("put vs code on the left screen and chrome on the right screen", ["window_move", "window_move"]),
    ("set the volume to thirty, open discord and minimise everything else",
     ["media", "open_app", "window_state"]),
    ("open notepad, maximise it and type hello world", ["open_app", "window_state", "input"]),
    ("open excel then open word and split the screen between them", ["open_app", "open_app", "window_snap"]),
    ("minimise discord, bring up steam and turn the volume up a bit", ["window_state", "open_app", "media"]),
    ("open file explorer on my laptop screen and maximise it", ["open_app", "window_move", "window_state"]),
    ("open chrome then go to youtube and play lofi hip hop", ["open_app", "play_youtube"]),
    ("open spotify and discord and steam", ["open_app", "open_app", "open_app"]),
    ("open spotify, then open chrome, then snap chrome left and spotify right",
     ["open_app", "open_app", "window_snap", "window_snap"]),
    ("first open spotify then play some jazz", ["play_spotify"]),
    ("open spotify and after that play some jazz", ["play_spotify"]),
    ("open spotify and also open discord", ["open_app", "open_app"]),
    ("open spotify and play drake then turn it up to 80", ["play_spotify", "media"]),
    ("open notepad and chrome side by side", ["open_app", "open_app", "window_snap"]),
    ("pause the music, set a timer for 10 minutes and lock the screen", ["media", "timer", "system"]),
    ("open terminal, type git status and press enter", ["open_app", "input", "input"]),
    ("open spotify play lofi snap it left", ["play_spotify", "window_snap"]),
    ("Open Spotify. Play some lofi. Snap it to the left.", ["play_spotify", "window_snap"]),
    ("next song and turn it up", ["media", "media"]),
    ("open the study layout and start a timer for twenty five minutes", ["layout", "timer"]),
    ("open spotify, discord, steam, notepad, chrome, word, excel and teams", ["open_app"] * 8),
])
def test_complex_commands(router, said, expected):
    assert intents(router, said) == expected


def test_complex_command_slots(router):
    s = steps_of(router, "put spotify on the right half and vs code on the left half")
    assert s == [("window_snap", {"mode": "right", "window": "app", "app": "Spotify"}),
                 ("window_snap", {"mode": "left", "window": "app", "app": "Visual Studio Code"})]
    s = steps_of(router, "open file explorer on my laptop screen and maximise it")
    assert s[1] == ("window_move", {"monitor": "alias:laptop", "window": "active"})
    s = steps_of(router, "minimise everything except chrome")
    assert s == [("window_state", {"state": "minimise_others", "window": "app", "app": "Google Chrome"})]
    s = steps_of(router, "open youtube and search for cat videos")
    assert s[0][1]["url"] == "https://www.youtube.com/results?search_query=cat+videos"


def test_typed_text_stays_whole_and_keeps_its_case(router):
    s = steps_of(router, "Open Notepad and type My shopping list is eggs, milk and Bread.")
    assert s[-1] == ("input", {"action": "type", "text": "My shopping list is eggs, milk and Bread."})
    s = steps_of(router, "type Hello World")
    assert s[0][1]["text"] == "Hello World"


def test_part_not_understood_names_the_part(router):
    r = handoff(router, "open spotify, make me a sandwich and snap it left")
    assert r.reason == "part not understood" and r.slots["unknown"] == "make me a sandwich"


def test_too_many_steps_go_to_claude(router):
    r = handoff(router, "open spotify then open discord then open steam then open notepad then open chrome "
                        "then open word then open excel then open teams then open edge")
    assert r.reason == "too many steps"


def test_minimise_everything_still_shows_the_desktop(router):
    check(router, "minimise everything", "window_state", state="show_desktop")


@pytest.mark.parametrize("said, expected", [
    ("Play Bohemian Rhapsody on Spotify and set the volume to 60.", ["play_spotify", "media"]),
    ("play lofi and then snap it left", ["play_default", "window_snap"]),
    ("search for cheap flights and open spotify", ["quick_search", "open_app"]),
])
def test_a_song_or_search_doesnt_swallow_the_next_command(router, said, expected):
    assert intents(router, said) == expected


@pytest.mark.parametrize("said, query", [
    ("play salt and pepper", "salt and pepper"), ("play rock and roll", "rock and roll"),
    ("search for fish and chips near me", "fish and chips near me"),
])
def test_and_inside_a_song_or_search_stays(router, said, query):
    r = router.route(said)
    assert r.is_action and r.intent != "sequence" and r.slots["query"] == query


def test_the_right_one_means_the_right_screen(router):
    s = steps_of(router, "put vs code on the left screen and chrome on the right one")
    assert [x[1]["monitor"] for x in s] == ["left", "right"]
    check(router, "move this to monitor one", "window_move", monitor="1")
    check(router, "move it to the other one", "window_move", monitor="other")


# ---------------------------------------------------------------- pointing by description (no tokens)
@pytest.mark.parametrize("text,target,extra", [
    ("click the third one", {"index": 3}, {}),
    ("Click on the 2nd result", {"index": 2, "kind": "item"}, {}),
    ("I like the one on the second row, third place, click it", {"row": 2, "col": 3}, {}),
    ("click the second row third one", {"row": 2, "col": 3}, {}),
    ("click row 2 item 3", {"row": 2, "col": 3}, {}),
    ("click the last one on the top row", {"row": 1, "col": -1}, {}),
    ("no, the one before it", {"from": "last", "dir": "before"}, {}),
    ("click the one next to it", {"from": "last", "dir": "right"}, {}),
    ("click the one under that", {"from": "last", "dir": "below"}, {}),
    ("click the next one", {"from": "last", "dir": "after"}, {}),
    ("open the cheapest one", {"pick": "cheapest"}, {}),
    ("click the best rated one", {"pick": "best_rated"}, {}),
    ("click the third icon in the toolbar", {"index": 3, "in": "toolbar"}, {}),
    ("click the second result", {"index": 2, "kind": "item"}, {}),
    ("hover over the last icon in the toolbar", {"index": -1, "in": "toolbar"}, {"action": "hover"}),
    ("right click the second file", {"index": 2, "kind": "item"}, {"button": "right"}),
    ("double click the first one", {"index": 1}, {"double": True}),
    ("click the red one", {"colour": "red"}, {}),
    ("highlight the fourth one", {"index": 4}, {"action": "highlight"}),
])
def test_pointing_is_handled_locally(router, text, target, extra):
    r = router.route(text)
    assert r.kind == "action" and r.intent == "point", (text, r)
    assert r.slots["target"] == target
    for k, v in extra.items():
        assert r.slots[k] == v


@pytest.mark.parametrize("text", ["click it", "select all", "open spotify", "press enter"])
def test_pointing_doesnt_take_over_other_commands(router, text):
    assert router.route(text).intent != "point"


def test_pointing_and_then_asking_about_it_goes_to_claude(router):
    assert router.route("click the second row third one and tell me about it").kind == "handoff"


# ---------------------------------------------------------------- reply mode by voice
@pytest.mark.parametrize("said, mode", [
    ("just text me", "text"), ("Just text me from now on.", "text"), ("text me instead", "text"),
    ("go quiet", "text"), ("text only", "text"), ("don't talk to me anymore", "text"),
    ("talk to me again", "voice"), ("you can talk again", "voice"), ("use your voice again", "voice"),
    ("text and voice", "both"), ("voice and text please", "both"), ("use both", "both"),
])
def test_reply_mode_by_voice_runs_locally(router, said, mode):
    r = router.route(said)
    assert r.kind == "action" and r.intent == "persona_simple"
    assert r.slots["key"] == "voice.reply" and r.slots["value"] == mode


@pytest.mark.parametrize("said", ["text mum", "text me the address", "send a text to dad"])
def test_texting_someone_is_still_a_message_for_claude(router, said):
    r = router.route(said)
    assert r.kind == "handoff" and r.reason == "sensitive request"


@pytest.mark.parametrize("text,typed,keys", [
    ("type hello world and press enter", "hello world", ["enter"]),
    ("type Hello World then press enter", "Hello World", ["enter"]),
    ("type git status and hit enter", "git status", ["enter"]),
    ("type see you at 5 and press the tab key", "see you at 5", ["tab"]),
    ("type hello and press control s", "hello", ["ctrl", "s"]),
])
def test_type_then_press(router, text, typed, keys):
    s = steps_of(router, text)
    assert [x[0] for x in s] == ["input", "input"]
    assert s[0][1] == {"action": "type", "text": typed}
    assert s[1][1]["keys"] == keys


@pytest.mark.parametrize("text", ["type eggs and milk", "type stop and press on", "type salt and pepper then stir"])
def test_typing_keeps_ands_that_are_not_key_presses(router, text):
    check(router, text, "input", action="type", text=text[5:])

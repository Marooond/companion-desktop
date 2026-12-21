"""Claude as the brain (Phase 5): reply parsing, early speech, plans through the executor and its
confirmation gate, escalation, the monthly cap, recovery rounds, screen looks and API errors.

Claude itself is a fake here: no network, no real key, no spend.
"""

import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from fakes import MAIN, FakePlatform

from companion import keychain
from companion.brain import context as ctxmod
from companion.brain.claude import FALLBACK_BETA, QUESTION, ClaudeBrain
from companion.brain.claude import check_key as real_check_key
from companion.brain.prompt import system_prompt, tools_reference
from companion.brain.reply import ReplyError, SpeakWatcher, parse, plain_block
from companion.brain.usage import GBP_PER_USD, Usage, cost_usd
from companion.executor import Executor
from companion.executor.action_log import ActionLog
from companion.executor.outcome import DONE, FAILED, NEEDS_CLAUDE, REFUSED
from companion.executor.executor import ClaudeNotConnected
from companion.settings import Settings

TEST_KEY = "test-key-not-real"


# ---------------------------------------------------------------- a fake Anthropic client
class FakeStream:
    """One streamed reply. `before` are blocks that come ahead of the text (a web search and its
    results); `citations` go on the text block."""

    def __init__(self, text, stop_reason="end_turn", usage=None, error=None, chunk=7, before=(), citations=()):
        self.text, self.stop, self.error, self.chunk = text, stop_reason, error, chunk
        self.before, self.citations = list(before), list(citations)
        self.usage = usage or SimpleNamespace(input_tokens=1000, output_tokens=100,
                                              cache_read_input_tokens=0, cache_creation_input_tokens=0)

    def __enter__(self):
        if self.error:
            raise self.error
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        for b in self.before:
            yield SimpleNamespace(type="content_block_start", content_block=b)
        if self.text:
            yield SimpleNamespace(type="content_block_start", content_block=SimpleNamespace(type="text", text=""))
        for i in range(0, len(self.text), self.chunk):
            yield SimpleNamespace(type="content_block_delta",
                                  delta=SimpleNamespace(type="text_delta", text=self.text[i:i + self.chunk]))

    def get_final_message(self):
        text = [SimpleNamespace(type="text", text=self.text, citations=self.citations)] if self.text else []
        return SimpleNamespace(content=self.before + text, stop_reason=self.stop, usage=self.usage)


class FakeClient:
    """Answers each request with the next scripted reply, and records what was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(stream=lambda **kw: self._next(False, kw))
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: self._next(True, kw)))

    def _next(self, beta, kw):
        self.calls.append({"beta": beta, **json.loads(json.dumps(kw, default=repr))})
        r = self.replies.pop(0)
        if isinstance(r, FakeStream):
            return r
        return FakeStream(r if isinstance(r, str) else json.dumps(r))


def reply(speak="", status="done", plan=(), display="", escalate=False):
    return {"speak": speak, "display": display, "status": status,
            "plan": [{"tool": t, "args": a} for t, a in plan], "escalate": escalate}


@pytest.fixture
def plat(tmp_path):
    return FakePlatform(tmp_path)


@pytest.fixture
def settings(isolated_app_data):
    s = Settings()
    s.update({"assistant.name": "Nova", "personality.address_as": "Sam"}, source="settings_ui")
    return s


@pytest.fixture
def usage(tmp_path):
    return Usage(tmp_path / "usage.json")


@pytest.fixture
def make(plat, settings, usage, tmp_path, catalog):
    """make(replies) -> (executor, client, events). The API key is a fake in the test keyring."""
    keychain.set_api_key(TEST_KEY)

    def build(replies):
        client = FakeClient(replies)
        events = []
        brain = ClaudeBrain(settings, usage=usage, client_factory=lambda key: client,
                            on_event=lambda kind, data: events.append((kind, data)))
        ex = Executor(plat, settings, action_log=ActionLog(tmp_path), brain=brain,
                      on_event=lambda kind, data: events.append((kind, data)))
        ex.catalog = lambda: catalog
        return ex, client, events
    return build


def ask(ex, router, said, spoken=None, meta=None):
    route = router.route(said)
    assert not route.is_action, f"the router handled {said!r} itself"
    return ex.handle(route, meta or {"input_mode": "text"}, on_speak=(spoken.append if spoken is not None else None),
                     extra={"vault_keys": ["home_address", "email"], "default_browser": "Chrome"})


Q = "tell me something interesting about lemurs please"


# ---------------------------------------------------------------- parsing
def test_parse_reads_the_reply_object():
    r = parse(json.dumps(reply("Opening it.", plan=[("app.launch", {"name": "Spotify"})])))
    assert r.speak == "Opening it." and r.status == "done"
    assert [(s.tool, s.args) for s in r.plan] == [("app.launch", {"name": "Spotify"})]


def test_parse_tolerates_code_fences_and_prose():
    assert parse("```json\n" + json.dumps(reply("Hi.")) + "\n```").speak == "Hi."
    r = parse("Lemurs live in **Madagascar**.\nMore text.")
    assert r.speak == "Lemurs live in Madagascar." and r.plan == [] and r.status == "done"


def test_parse_rejects_cut_off_or_broken_json():
    with pytest.raises(ReplyError):
        parse('{"speak": "Opening')
    with pytest.raises(ReplyError):
        parse('{"speak": "x", }')
    with pytest.raises(ReplyError):
        parse("")


def test_parse_drops_bad_steps_and_caps_the_plan():
    data = reply("x", plan=[("media.control", {"action": "pause"})] * 15)
    data["plan"].insert(0, {"tool": "", "args": {}})
    data["plan"].insert(1, {"tool": "media.control", "args": "pause"})
    data["status"] = "not-a-status"
    r = parse(json.dumps(data))
    assert len(r.plan) == 12 and r.dropped_steps == 5 and r.status == "done"


def test_parse_caps_speech_length():
    assert len(parse(json.dumps(reply("a" * 1000))).speak) == 300


def test_speak_watcher_finds_speak_while_streaming():
    w = SpeakWatcher()
    text = json.dumps(reply('She said "hi".'))
    got = [w.feed(text[i:i + 3]) for i in range(0, len(text), 3)]
    assert [g for g in got if g] == ['She said "hi".']        # once, with the escape undone


def test_speak_watcher_ignores_replies_without_speak_first():
    w = SpeakWatcher()
    assert w.feed('{"status": "done", "speak": "Hi."}') is None


def test_plain_block_turns_markdown_into_lines():
    assert plain_block("# Title\n- **one**\n- `two`\n\n[docs](https://x.org)") == \
        "Title\n• one\n• two\ndocs (https://x.org)"


# ---------------------------------------------------------------- usage and the monthly cap
def test_cost_uses_the_published_prices():
    u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert cost_usd("claude-haiku-5-5", u) == pytest.approx(0.60)
    assert cost_usd("claude-sonnet-5-5", u) == pytest.approx(12.0)
    assert cost_usd("some-new-model", u) == pytest.approx(24.0)     # unknown: assume the dearest


def test_usage_adds_up_and_warns_near_the_cap(usage):
    u = SimpleNamespace(input_tokens=1_000_000, output_tokens=0, cache_read_input_tokens=0,
                        cache_creation_input_tokens=0)
    usage.add("claude-sonnet-5-5", u)
    m = usage.month()
    assert m["requests"] == 1 and m["input_tokens"] == 1_000_000 and m["usd"] == pytest.approx(2.0) and m["gbp"] == pytest.approx(2 * GBP_PER_USD)
    assert usage.cap_state(10)[0] == "ok"
    assert usage.cap_state(1.9)[0] == "warn"
    assert usage.cap_state(1.5)[0] == "over"
    assert usage.cap_state(0)[0] == "ok"              # no cap
    assert "lemur" not in usage.path.read_text()      # totals only, never what was asked


def test_over_the_cap_refuses_without_calling_claude(make, router, usage, settings):
    settings.update({"brain.monthly_cap_gbp": 1}, source="settings_ui")
    usage.add("claude-sonnet-5-5", {"input_tokens": 1_000_000, "output_tokens": 0})
    ex, client, _ = make([reply("Hi.")])
    out = ask(ex, router, Q)
    assert out.status == REFUSED and "limit" in out.message and client.calls == []


# ---------------------------------------------------------------- one request end to end
def test_a_question_is_answered_and_spoken_early(make, router, usage):
    ex, client, _ = make([reply("Lemurs only live in Madagascar.", display="**Lemurs**\n- Madagascar only")])
    spoken = []
    out = ask(ex, router, Q, spoken)
    assert out.status == DONE and out.message == "Lemurs only live in Madagascar."
    assert out.chat and not out.verified           # an answer, not a verified action
    assert out.spoken and spoken == ["Lemurs only live in Madagascar."]
    assert out.detail == "Lemurs\n• Madagascar only"
    assert usage.month()["requests"] == 1


def test_the_request_is_built_for_caching_and_carries_the_context(make, router, settings):
    ex, client, _ = make([reply("Hi.")])
    ask(ex, router, Q, meta={"input_mode": "voice", "stt_confidence": 0.91})
    call = client.calls[0]
    assert call["model"] == "claude-haiku-5-5" and not call["beta"]       # Haiku: no server-side fallback
    assert call["output_config"] == {"effort": "low"}
    system = call["system"]
    assert system[-1]["cache_control"] == {"type": "ephemeral"}
    assert "Nova" in system[0]["text"] and "Sam" in system[0]["text"] and "{{ASSISTANT_NAME}}" not in system[0]["text"]
    user = call["messages"][0]["content"]
    assert f"<request>{Q}</request>" in user.replace("\n", "")
    assert "stt_confidence: 0.91" in user and "home_address" in user and "default_browser: Chrome" in user
    assert "Notepad" in user                                        # what's open


def test_the_context_carries_vault_names_and_redacts_the_clipboard(plat, settings):
    plat.clipboard_text = lambda: "card 4111 1111 1111 1111, mail me at sam@example.com"
    plat.add_window("Inbox - sam@example.com - Outlook", "C:\\x\\outlook.exe", "Outlook", MAIN)
    text = ctxmod.build(plat, settings, request="fill it", meta={}, last_actions=[],
                        vault_keys=["home_address"])
    assert "<vault_keys>home_address</vault_keys>" in text
    assert "clipboard_preview:" in text and "4111" not in text and "sam@example.com" not in text


def test_the_system_prompt_is_the_spec_prompt_with_its_values(settings):
    text = system_prompt(settings)
    assert "{{USER_NAME}}" not in text and "{{OS}}" not in text and "{{BULK_LIMIT" not in text
    assert "screen.look" in tools_reference()


def test_a_plan_runs_through_the_executor_and_can_be_undone(make, router, plat):
    ex, client, _ = make([reply("Turning it down.", plan=[("media.volume", {"level": 20})])])
    out = ask(ex, router, Q)
    assert out.status == DONE and out.verified and not out.chat and plat.volume == 20
    assert ex.handle(router.route("undo that")).ok and plat.volume == 50
    assert any("media.volume: done" in a for a in ex.recent)


def test_several_steps_undo_together(make, router, plat):
    ex, _, _ = make([reply("Done.", plan=[("media.volume", {"level": 20}), ("media.volume", {"change": 10})])])
    ask(ex, router, Q)
    assert plat.volume == 30
    ex.handle(router.route("undo"))
    assert plat.volume == 50


def test_a_sensitive_step_is_refused_by_the_executor_without_a_token(make, router, plat):
    ex, _, _ = make([reply("Sending it.", plan=[("email.send", {"to": "x@example.com"})]),
                     reply("I couldn't send it.", status="failed")])
    out = ask(ex, router, Q)
    assert out.status == REFUSED and "Review card" in out.message
    assert plat.calls == []


def test_needs_confirmation_does_nothing_yet(make, router, plat):
    ex, _, _ = make([reply("Here's the email.", status="needs_confirmation", plan=[("email.send", {})])])
    out = ask(ex, router, Q)
    assert out.status == REFUSED and "haven't done anything" in out.message and plat.calls == []


def test_a_clarifying_question_comes_back_as_a_question(make, router):
    ex, _, _ = make([reply("Which window: Chrome or Notepad?", status="needs_clarification")])
    out = ask(ex, router, Q)
    assert out.status == QUESTION and out.message == "Which window: Chrome or Notepad?" and out.chat


def test_locked_settings_are_refused(make, router, settings):
    ex, _, events = make([reply("Done.", plan=[("settings.update", {"changes": {"safety.bulk_limit": 99}})])])
    before = settings.get("safety.bulk_limit")
    out = ask(ex, router, Q)
    assert out.status == REFUSED and "locked" in out.message
    assert settings.get("safety.bulk_limit") == before and events == []


def test_non_writable_settings_are_refused(make, router, settings):
    ex, _, _ = make([reply("Done.", plan=[("settings.update", {"changes": {"brain.model": "claude-opus-5-5"}})])])
    out = ask(ex, router, Q)
    assert out.status == REFUSED and settings.get("brain.model") != "claude-opus-5-5"


def test_writable_settings_change_and_undo(make, router, settings):
    ex, _, events = make([reply("Calling you Alex.", plan=[("settings.update",
                                                              {"changes": {"personality.address_as": "Alex"}})])])
    out = ask(ex, router, Q)
    assert out.status == DONE and out.verified and settings.get("personality.address_as") == "Alex"
    assert events == [("settings_changes", {"personality.address_as": "Alex"})]
    ex.handle(router.route("undo"))
    assert settings.get("personality.address_as") == "Sam"


def test_escalation_reruns_on_the_stronger_model_with_fallbacks(make, router, plat):
    ex, client, _ = make([reply("Let me think.", escalate=True),
                          reply("Muting.", plan=[("media.control", {"action": "mute"})])])
    out = ask(ex, router, Q)
    assert out.status == DONE and plat.muted
    first, second = client.calls
    assert first["model"] == "claude-haiku-5-5"
    assert second["model"] == "claude-sonnet-5-5" and second["beta"]
    assert second["betas"] == [FALLBACK_BETA] and second["fallbacks"] == "default"
    assert second["output_config"] == {"effort": "medium"}
    assert len(second["messages"]) == 1                     # a fresh start, not Haiku's answer


def test_escalation_happens_once(make, router, settings):
    ex, client, _ = make([reply("1", escalate=True), reply("Sure.", escalate=True)])
    out = ask(ex, router, Q)
    assert out.message == "Sure." and len(client.calls) == 2


def test_escalation_can_be_switched_off(make, router, settings):
    settings.update({"brain.allow_escalation": False}, source="settings_ui")
    ex, client, _ = make([reply("Best guess.", escalate=True)])
    assert ask(ex, router, Q).message == "Best guess." and len(client.calls) == 1


def test_a_failed_step_gets_one_recovery_round(make, router, plat):
    ex, client, _ = make([reply("Opening it.", plan=[("app.launch", {"name": "Zzzz Unknown"})]),
                          reply("Opening Spotify instead.", plan=[("app.launch", {"name": "Spotify"})])])
    out = ask(ex, router, Q)
    assert out.status == DONE and ("launch", "Spotify") in plat.calls
    second = client.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    results = second[2]["content"][0]["text"]
    assert "app.launch → failed" in results and "try one other way" in results


def test_a_step_that_still_fails_says_what_went_wrong(make, router):
    ex, client, _ = make([reply("Opening it.", plan=[("app.launch", {"name": "Zzzz Unknown"})]),
                          reply("Trying again.", plan=[("app.launch", {"name": "Qqqq Unknown"})])])
    out = ask(ex, router, Q)
    assert out.status == FAILED and "couldn't find an app" in out.message
    assert len(client.calls) == 2                            # only one recovery round


def test_looking_at_the_screen_sends_an_image_back(make, router, plat):
    plat.capture_jpeg = lambda rect: b"\xff\xd8fake-jpeg"
    ex, client, _ = make([reply("Let me look.", status="needs_observation", plan=[("screen.look", {})]),
                          reply("It's a Notepad window.")])
    out = ask(ex, router, Q)
    assert out.message == "It's a Notepad window." and out.chat       # looking isn't an action
    content = client.calls[1]["messages"][2]["content"]
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/jpeg"


def test_rounds_are_limited(make, router, plat):
    plat.capture_jpeg = lambda rect: b"x"
    look = reply("Looking.", status="needs_observation", plan=[("screen.look", {})])
    ex, client, _ = make([look] * 10)
    ask(ex, router, Q)
    assert len(client.calls) == 4


def test_a_refusal_is_reported_plainly(make, router):
    ex, _, _ = make([FakeStream("", stop_reason="refusal")])
    out = ask(ex, router, Q)
    assert out.status == FAILED and out.message == "I can't help with that one."


def test_garbled_and_cut_off_replies(make, router):
    ex, _, _ = make([FakeStream('{"speak": "x", "plan": [')])
    assert "garbled" in ask(ex, router, Q).message
    ex, _, _ = make([FakeStream('{"speak": "x", "plan": [', stop_reason="max_tokens")])
    assert "cut off" in ask(ex, router, Q).message


def _response(code):
    return httpx2.Response(code, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"),
                           headers={"request-id": "req_test"})


@pytest.mark.parametrize("error, words", [
    (lambda: anthropic.AuthenticationError("bad key", response=_response(401), body=None), "API key"),
    (lambda: anthropic.RateLimitError("slow down", response=_response(429), body=None), "busy"),
    (lambda: anthropic.BadRequestError("Your credit balance is too low", response=_response(400), body=None),
     "out of credit"),
    (lambda: anthropic.InternalServerError("oops", response=_response(500), body=None), "trouble"),
    (lambda: anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")),
     "internet"),
])
def test_api_errors_become_plain_messages(make, router, error, words):
    ex, _, _ = make([FakeStream("", error=error())])
    out = ask(ex, router, Q)
    assert out.status == FAILED and words in out.message
    assert TEST_KEY not in out.message + out.detail


def test_without_a_key_claude_says_how_to_add_one(router, plat, settings, tmp_path):
    ex = Executor(plat, settings, action_log=ActionLog(tmp_path))
    out = ex.handle(router.route(Q))
    assert out.status == NEEDS_CLAUDE and "Add your API key" in out.message


def test_with_a_key_but_switched_off(router, settings):
    keychain.set_api_key(TEST_KEY)
    settings.update({"brain.mode": "router-only"}, source="settings_ui")
    out = ClaudeNotConnected().handle(router.route(Q))
    assert "switched off" in out.message


def test_the_brain_turns_on_once_a_key_is_saved(router, plat, settings, tmp_path):
    ex = Executor(plat, settings, action_log=ActionLog(tmp_path))
    assert isinstance(ex.brain, ClaudeNotConnected)
    keychain.set_api_key(TEST_KEY)
    settings.update({"brain.mode": "router+claude"}, source="settings_ui")
    assert isinstance(ex.brain, ClaudeBrain)


# ---------------------------------------------------------------- plan tools
@pytest.fixture
def tools(plat, settings, tmp_path, catalog):
    ex = Executor(plat, settings, action_log=ActionLog(tmp_path))
    ex.catalog = lambda: catalog
    ex.events = []
    ex.on_event = lambda kind, data: ex.events.append((kind, data))
    return ex


def test_hotkey_names_are_normalised(tools, plat):
    out = tools.run_tool("input.hotkey", {"keys": ["Control", "Shift", "Escape"]})
    assert out.ok and ("keys", ("ctrl", "shift", "esc"), plat.active_window().hwnd) in plat.calls
    assert tools.run_tool("input.hotkey", {"keys": "ctrl+t"}).ok
    assert not tools.run_tool("input.hotkey", {"keys": ["ctrl", "notakey"]}).ok


def test_typing_saved_details_is_only_for_web_forms(tools, plat):
    out = tools.run_tool("input.type", {"text": "{{vault:home_address}}"})
    assert out.status == FAILED and "web forms" in out.message
    assert not any(c[0] == "type" for c in plat.calls)


@pytest.mark.parametrize("tool", ["email.draft", "calendar.create_event", "browser.get_dom", "browser.screenshot",
                                  "file.move", "clipboard.set"])
def test_tools_not_in_this_version_fail_clearly(tools, tool):
    out = tools.run_tool(tool, {})
    assert out.status == FAILED and "isn't available" in out.message


@pytest.mark.parametrize("tool", ["web.fetch", "web.capture_proof", "web_search"])
def test_server_side_tools_planned_as_steps_say_how_to_use_them(tools, tool):
    out = tools.run_tool(tool, {"url": "https://example.com"})
    assert out.status == FAILED and "isn't a plan step" in out.message


def test_unknown_tools_and_bad_args(tools):
    assert "don't have a tool" in tools.run_tool("teleport.now", {}).message
    out = tools.run_tool("window.snap", {"position": "diagonal"})
    assert out.status == FAILED and "position" in out.message


def test_opening_a_settings_section(tools):
    assert tools.run_tool("ui.open_settings", {"section": "voice"}).ok
    tools.run_tool("ui.open_settings", {"section": "../etc"})
    assert tools.events == [("open_settings", "voice"), ("open_settings", "")]


def test_monitor_aliases_and_unknown_monitors(tools, plat, settings):
    settings.update({"monitors.aliases": {"big screen": MAIN.device}}, source="settings_ui")
    assert tools.run_tool("window.move", {"monitor": "Big Screen"}).ok
    assert "don't know a monitor" in tools.run_tool("window.move", {"monitor": "fridge"}).message


def test_browser_open_needs_a_web_address(tools, plat):
    assert tools.run_tool("browser.open", {"url": "example.com"}).ok
    assert tools.run_tool("browser.open", {"url": "file:///c:/x"}).status == FAILED


def test_a_refused_step_ends_the_request_without_a_workaround(make, router):
    ex, client, _ = make([reply("Sending it.", plan=[("email.send", {"to": "x@example.com"}),
                                                     ("media.volume", {"level": 10})])])
    out = ask(ex, router, Q)
    assert out.status == REFUSED and len(client.calls) == 1      # Claude isn't asked to find another way


# ---------------------------------------------------------------- the key check and the 80% warning
class _Models:
    def __init__(self, exc):
        self.exc = exc

    def retrieve(self, model):
        if self.exc:
            raise self.exc
        return SimpleNamespace(id=model)


@pytest.mark.parametrize("exc, result", [
    (None, "ok"),
    (anthropic.AuthenticationError("bad", response=_response(401), body=None), "bad"),
    (anthropic.APIConnectionError(request=httpx2.Request("GET", "https://api.anthropic.com")), "unknown"),
])
def test_check_key(exc, result):
    assert real_check_key("k", factory=lambda k: SimpleNamespace(models=_Models(exc))) == result


def test_crossing_80_percent_of_the_cap_warns_once(make, router, settings, usage):
    settings.update({"brain.monthly_cap_gbp": 1}, source="settings_ui")
    usage.add("claude-haiku-5-5", {"input_tokens": 9_000_000, "output_tokens": 0})      # ~£0.71
    big = SimpleNamespace(input_tokens=1_000_000, output_tokens=0, cache_read_input_tokens=0,
                          cache_creation_input_tokens=0)
    ex, _, events = make([FakeStream(json.dumps(reply("Hi.")), usage=big)] * 2)
    ask(ex, router, Q)
    ask(ex, router, Q)
    notices = [d for k, d in events if k == "notice"]
    assert len(notices) == 1 and "£1 Claude limit" in notices[0]


# ---------------------------------------------------------------- web forms (Phase 6)
def test_claude_reads_a_form_fills_it_and_stops_at_the_card(make, router, plat):
    import fakes
    page = fakes.FakeBrowser(plat)
    ex, client, _ = make([
        reply("Reading the form.", status="needs_observation", plan=[("browser.get_form", {})]),
        reply("Filling it in.", status="needs_confirmation", plan=[
            ("browser.fill_field", {"field": "f1", "value": "{{vault:full_name}}"}),
            ("browser.fill_field", {"field": "f4", "value": "2", "source": "said"}),
            ("ui.review_card", {"submit": "Join"}),
            ("browser.submit", {}),                         # never reached: the card ends the plan
        ]),
    ])
    ex.actions.forms._vault = lambda: {"fields": {"full_name": "Sam Rivers"}, "custom": []}
    out = ask(ex, router, "sign me up to this society, I'm in second year")
    assert out.status == "needs_confirmation" and not out.verified
    assert page.field("f1").value == "Sam Rivers" and page.field("f4").value == "2"
    assert page.pressed == [] and ex.actions.forms.pending is not None
    sent = json.dumps(client.calls)
    assert "<page_data" in sent and "Sam Rivers" not in sent          # the saved value never goes to Claude
    assert len(client.calls) == 2


# ---------------------------------------------------------------- research (Phase 7)
def _search_blocks(*urls):
    return [SimpleNamespace(type="server_tool_use", name="web_search", input={"query": "q"}),
            SimpleNamespace(type="web_search_tool_result",
                            content=[SimpleNamespace(type="web_search_result", url=u, title="t") for u in urls])]


def _card(*sources):
    return {"kind": "research", "question": "how old is yone", "answer": "Not officially stated",
            "confidence": "high", "why": "official site is silent", "breakdown": ["Inference: older than Yasuo"],
            "sources": [{"url": u, "title": "t", "type": "official", "passage": "words", "seen": True}
                        for u in sources]}


def test_research_runs_web_tools_and_shows_an_honest_card(make, router, usage):
    official, made_up = "https://www.leagueoflegends.com/en-gb/champions/yone/", "https://invented.example/yone"
    text = json.dumps(reply("Not officially stated; low confidence.", plan=[("ui.show_card", _card(official, made_up))]))
    ex, client, events = make([FakeStream(text, before=_search_blocks(official))])
    cards = ex.actions.cards
    cards.capture = lambda sources, on_done: None            # no browser in tests
    out = ask(ex, router, "how old is yone from league of legends")
    assert out.status == DONE and out.message == "Not officially stated; low confidence."
    sent = client.calls[0]
    assert [t["name"] for t in sent["tools"]] == ["web_search", "web_fetch"]
    assert all(t.get("max_uses") for t in sent["tools"])
    card = cards.get()["card"]["research"]
    assert [s["seen"] for s in card["sources"]] == [True, False]     # Claude's "seen" is overwritten
    assert card["confidence"] == "medium"                             # one checked site isn't enough for high
    assert ("researching", "Searching the web…") in events and ("card_open", card["id"]) in events


def test_a_paused_search_is_resumed_without_an_extra_message(make, router, usage):
    url = "https://www.leagueoflegends.com/en-gb/champions/yone/"
    paused = FakeStream("", stop_reason="pause_turn", before=_search_blocks(url))
    final = json.dumps(reply("Not officially stated.", plan=[("ui.show_card", _card(url))]))
    ex, client, _ = make([paused, final])
    ex.actions.cards.capture = lambda sources, on_done: None
    out = ask(ex, router, "how old is yone from league of legends")
    assert out.status == DONE and len(client.calls) == 2
    resumed = client.calls[1]["messages"]
    assert [m["role"] for m in resumed] == ["user", "assistant"]     # the paused turn, sent back as it was
    assert ex.actions.cards.get()["card"]["research"]["sources"][0]["seen"] is True   # what the paused part found still counts
    assert usage.month()["requests"] == 2


def test_a_search_that_never_finishes_is_stopped(make, router, usage):
    url = "https://example.com/"
    ex, client, _ = make([FakeStream("", stop_reason="pause_turn", before=_search_blocks(url)) for _ in range(4)])
    out = ask(ex, router, "how old is yone from league of legends")
    assert out.status == FAILED and "taking too long" in out.message


def test_web_search_switched_off_for_the_org_is_explained(make, router):
    err = anthropic.BadRequestError("web search is not enabled for this organization",
                                    response=httpx2.Response(400, request=httpx2.Request("POST", "https://x")),
                                    body=None)
    ex, _, _ = make([FakeStream("", error=err)])
    out = ask(ex, router, "how old is yone from league of legends")
    assert out.status == FAILED and "Console" in out.message


# ---------------------------------------------------------------- pointing (Jarvis phase a)
def _shop(plat):
    from companion.executor.pointer import Pointer
    from test_perception import TALL, product_grid
    shop = plat.add_window("Results - Shop - Microsoft Edge", "C:\\Edge\\msedge.exe", "Edge", plat._monitors[1])
    plat.active_window = lambda: shop
    raw = product_grid()
    for i, e in enumerate(raw):
        e.ref = i
    plat.screen = (raw, TALL)
    Pointer.ring_ms = 0
    return shop


def test_claude_reads_the_screen_then_clicks_by_row_and_place(make, router, plat):
    _shop(plat)
    look = json.dumps(reply("", status="needs_observation", plan=[("screen.elements", {})]))
    click = json.dumps(reply("Opening the third one.", plan=[("ui.click_element", {"target": {"row": 2, "col": 3}})]))
    ex, client, _ = make([look, click])
    out = ask(ex, router, "that pair looks good, the one second row third along, take me to it")
    assert out.status == DONE
    results = client.calls[1]["messages"][2]["content"][0]["text"]
    assert "screen.elements → done" in results and "r2c3" in results and "£89.00" in results
    kinds = [c[0] for c in plat.calls if c[0] in ("ring", "click_at")]
    assert kinds == ["ring", "click_at"]
    # the next request knows what was pointed at, so "no, the one before it" can work
    ex2_text = ex._pointer_context()
    assert "last_target" in ex2_text and "Headphones model 7" in ex2_text


def test_a_click_that_would_buy_is_refused_even_if_claude_plans_it(make, router, plat):
    shop = _shop(plat)
    from test_perception import E, TALL
    plat.screen = ([E("button", "Buy now", 900, 400, 200, 40)], TALL)
    ex, client, _ = make([json.dumps(reply("Buying it.", plan=[("ui.click_element", {"target": {"text": "buy now"}})]))])
    ask(ex, router, "just buy the thing on this page for me")
    assert not [c for c in plat.calls if c[0] == "click_at"]
    assert any("won't press it" in line for line in ex.recent)


def test_pointing_tools_explain_bad_arguments(tools):
    out = tools.run_tool("ui.click_element", {})
    assert out.status == FAILED and "needs 'target'" in out.message
    assert "from' and 'to'" in tools.run_tool("input.drag", {"from": "e1"}).message


def test_looking_at_the_screen_lets_claude_click_a_spot_in_that_picture(tools, plat):
    plat.capture_jpeg = lambda rect: b"\xff\xd8jpeg"
    assert tools.run_tool("screen.look", {}).ok
    view = tools.actions.pointer.view
    assert view is not None and view.region == plat._monitors[1].rect

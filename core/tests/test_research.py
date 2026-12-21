"""Research mode (Phase 7): the research card's honesty rules, proof screenshots (with a stand-in
browser), how the brain tracks which pages Claude really opened, and the card window's protocol.
No network and no real browser here; the live check is done by hand (see README)."""

from __future__ import annotations

import json
import queue
import threading
from types import SimpleNamespace

import pytest

from companion.brain.claude import collect_sources, mark_sources, norm_url, reply_text
from companion.brain.usage import Usage, cost_usd
from companion.executor.outcome import DONE, FAILED, done
from companion.research import proof as proofmod
from companion.card.cards import Cards
from companion.research.cards import build_card
from companion.research.proof import Proof, capture_all, is_web_url, shot_clip
from companion.settings import Settings

OFFICIAL = {"url": "https://www.leagueoflegends.com/en-gb/champions/yone/", "title": "Yone",
            "type": "official", "passage": "Yone is the older brother of Yasuo", "seen": True}
WIKI = {"url": "https://leagueoflegends.fandom.com/wiki/Yone", "title": "Yone | LoL Wiki",
        "type": "reference", "passage": "His age is not stated", "seen": True}
FORUM = {"url": "https://www.reddit.com/r/yone/abc", "title": "thread", "type": "community",
         "passage": "he's 25 trust me", "seen": True}


def card_args(**kw):
    base = {"kind": "research", "question": "how old is yone", "answer": "Not officially stated",
            "confidence": "high", "why": "two sources agree", "breakdown": ["Inference: older than Yasuo"],
            "sources": [dict(OFFICIAL), dict(WIKI)]}
    base.update(kw)
    return base


@pytest.fixture
def settings(isolated_app_data):
    return Settings()


# ---------------------------------------------------------------- the card's rules
def test_a_well_sourced_card_keeps_its_confidence(settings):
    card = build_card(card_args(), settings, 1)
    assert card.confidence == "high" and card.notes == []
    assert [s.domain for s in card.sources] == ["leagueoflegends.com", "leagueoflegends.fandom.com"]
    assert all(s.seen and s.allowed for s in card.sources)


def test_high_confidence_needs_enough_checked_sites(settings):
    one = build_card(card_args(sources=[dict(OFFICIAL)]), settings, 1)
    assert one.confidence == "medium" and "needs 2" in one.notes[-1]
    same_site = dict(OFFICIAL, url="https://www.leagueoflegends.com/en-gb/news/yone-lore/")
    two_pages = build_card(card_args(sources=[dict(OFFICIAL), same_site]), settings, 1)
    assert two_pages.confidence == "medium"            # two pages of one site aren't independent
    settings.update({"research.min_sources": 1}, source="settings_ui")
    assert build_card(card_args(sources=[dict(OFFICIAL)]), settings, 1).confidence == "high"


def test_sources_claude_did_not_open_are_unchecked_and_cannot_carry_confidence(settings):
    card = build_card(card_args(sources=[dict(OFFICIAL, seen=False), dict(WIKI, seen=False)]), settings, 1)
    assert card.confidence == "low"
    assert any("weren’t opened" in n for n in card.notes) and any("no checked source" in n for n in card.notes)
    assert build_card(card_args(sources=[]), settings, 1).confidence == "low"


def test_community_sources_are_flagged_unless_settings_allow_them(settings):
    card = build_card(card_args(sources=[dict(OFFICIAL), dict(FORUM)]), settings, 1)
    assert [s.allowed for s in card.sources] == [True, False]
    assert any("community source" in n for n in card.notes) and card.confidence == "medium"
    settings.update({"research.strictness": "community"}, source="settings_ui")
    assert all(s.allowed for s in build_card(card_args(sources=[dict(FORUM)]), settings, 1).sources)
    settings.update({"research.strictness": "official"}, source="settings_ui")
    assert [s.allowed for s in build_card(card_args(), settings, 1).sources] == [True, False]


def test_bad_cards_are_refused_and_bad_sources_dropped(settings):
    from companion.research.cards import CardError
    with pytest.raises(CardError):
        build_card(card_args(answer=""), settings, 1)
    with pytest.raises(CardError):
        build_card(card_args(confidence="certain"), settings, 1)
    with pytest.raises(CardError):
        build_card(card_args(kind="shopping"), settings, 1)
    junk = [dict(OFFICIAL, url="javascript:alert(1)"), dict(OFFICIAL, url="file:///C:/x"), dict(OFFICIAL),
            dict(OFFICIAL), dict(WIKI, url="http://localhost:8080/x"), "nonsense"]
    card = build_card(card_args(sources=junk), settings, 1)
    assert [s.url for s in card.sources] == [OFFICIAL["url"]]
    many = [dict(OFFICIAL, url=f"https://site{i}.example/") for i in range(9)]
    assert len(build_card(card_args(sources=many), settings, 1).sources) == 4


# ---------------------------------------------------------------- the card service
class Captured:
    def __init__(self, results=None):
        self.asked = []
        self.results = results or {}

    def __call__(self, sources, on_done):
        self.asked.append(sources)
        for i, (url, passage) in enumerate(sources):
            on_done(i, self.results.get(url, Proof(image=b"\xff\xd8jpeg", found=True)))


@pytest.fixture
def cards(settings):
    events, opened = [], []
    cap = Captured()
    svc = Cards(settings, lambda k, d: events.append((k, d)), lambda url: (opened.append(url), done("ok"))[1],
                capture=cap)
    svc.events, svc.opened, svc.cap = events, opened, cap
    return svc


def wait_proofs(svc, n, timeout=5):
    import time
    end = time.monotonic() + timeout
    while sum(1 for k, _ in svc.events if k == "card_proof") < n:
        assert time.monotonic() < end, "proofs never arrived"
        time.sleep(0.01)


def research(cards, card_id=None):
    got = cards.get(card_id)
    assert got is not None and got["card"]["kind"] == "research"
    return got["card"]["research"]


def test_showing_a_card_opens_its_window_and_screenshots_only_checked_sources(cards):
    out = cards.show(card_args(sources=[dict(OFFICIAL), dict(WIKI, seen=False), dict(FORUM)]))
    assert out.status == DONE
    assert cards.events[0] == ("card_open", 1)
    wait_proofs(cards, 1)
    assert cards.cap.asked == [[(OFFICIAL["url"], OFFICIAL["passage"])]]
    card = research(cards)
    assert [s["proof"] for s in card["sources"]] == ["done", "off", "off"]
    assert card["sources"][0]["image"].startswith("data:image/jpeg;base64,")
    ev = [d for k, d in cards.events if k == "card_proof"][0]
    assert ev["id"] == 1 and ev["index"] == 0 and ev["source"]["found"] is True


def test_a_missing_passage_or_a_failed_page_is_reported_not_hidden(cards):
    cards.cap.results = {OFFICIAL["url"]: Proof(image=b"\xff\xd8top", found=False),
                         WIKI["url"]: Proof(error="the page didn't load (net::ERR_NAME_NOT_RESOLVED)")}
    cards.show(card_args())
    wait_proofs(cards, 2)
    a, b = research(cards)["sources"]
    assert a["proof"] == "done" and a["found"] is False
    assert b["proof"] == "failed" and "didn't load" in b["error"] and b["image"] == ""


def test_proofs_can_be_turned_off(cards, settings):
    settings.update({"research.proof_screenshots": False}, source="settings_ui")
    cards.show(card_args())
    assert cards.cap.asked == [] and all(s["proof"] == "off" for s in research(cards)["sources"])


def test_earlier_cards_stay_in_the_history_and_their_late_proofs_still_land(cards):
    cards.show(card_args())
    cards.show(card_args(answer="Something else"))
    assert research(cards)["answer"] == "Something else"
    cards._set_proof(1, 0, Proof(image=b"x", found=True, partial=True))
    assert research(cards, 1)["sources"][0]["partial"] is True
    for _ in range(12):
        cards.show_text("Another answer.")
    cards._set_proof(1, 0, Proof(image=b"x", found=True))        # card 1 has left the history: dropped
    assert cards.get(1) is None


def test_opening_a_source_uses_the_cards_own_address(cards):
    cards.show(card_args())
    assert cards.open(1, source=1).status == DONE and cards.opened == [WIKI["url"]]
    assert cards.open(1, source=7).status == FAILED
    assert cards.open(99, source=0).status == FAILED


def test_an_unusable_card_is_a_failed_step(cards):
    out = cards.show({"kind": "research", "answer": "", "confidence": "high"})
    assert out.status == FAILED and "answer" in out.message and cards.get() is None


# ---------------------------------------------------------------- proof screenshots (stand-in browser)
def test_web_addresses_only():
    assert is_web_url("https://example.com/a?b=1")
    for bad in ("file:///C:/Windows", "javascript:alert(1)", "http://localhost/x", "http://127.0.0.1:9222/json",
                "https://printer.local/", "ftp://example.com", "not a url"):
        assert not is_web_url(bad)


def test_the_crop_keeps_the_passage_with_context():
    clip = shot_clip({"found": True, "x": 40, "y": 2000, "w": 500, "h": 60, "docW": 1400})
    assert clip["width"] == 1280 and clip["y"] == 2000 - proofmod.PAD and clip["height"] == 60 + 2 * proofmod.PAD
    tall = shot_clip({"found": True, "x": 0, "y": 50, "w": 900, "h": 3000, "docW": 1000})
    assert tall["y"] == 0 and tall["height"] == proofmod.MAX_SHOT_H and tall["width"] == 1000
    assert shot_clip({"found": False, "docW": 800}) == {"x": 0, "y": 0, "width": 800, "height": 640, "scale": 1}


class FakeBrowser:
    def __init__(self, delay=None):
        self.closed = False
        self.delay = delay or {}

    def capture(self, url, passage):
        import time
        time.sleep(self.delay.get(url, 0))
        if "boom" in url:
            raise RuntimeError("tab crashed")
        return Proof(image=b"img", found=True)

    def close(self):
        self.closed = True


def test_capture_all_reports_every_source_once_and_closes_the_browser(monkeypatch):
    monkeypatch.setattr(proofmod, "SOURCE_TIMEOUT", 0.5)
    browser = FakeBrowser(delay={"https://slow.example/": 3})
    got = {}
    lock = threading.Lock()

    def done_cb(i, p):
        with lock:
            assert i not in got
            got[i] = p
    capture_all([("https://a.example/", "x"), ("https://boom.example/", "x"), ("https://slow.example/", "x")],
                done_cb, browser_factory=lambda: browser)
    assert got[0].found and "crashed" in got[1].error and "too long" in got[2].error
    assert browser.closed


def test_no_browser_means_every_source_says_why():
    def nobrowser():
        raise proofmod.ProofError("I need Microsoft Edge or Google Chrome for proof screenshots")
    got = []
    capture_all([("https://a.example/", "x"), ("https://b.example/", "y")], lambda i, p: got.append((i, p.error)),
                browser_factory=nobrowser)
    assert [i for i, _ in got] == [0, 1] and all("Edge or Google Chrome" in e for _, e in got)


# ---------------------------------------------------------------- what the brain saw
def blk(**kw):
    return SimpleNamespace(**kw)


SEARCH = [blk(type="server_tool_use", name="web_search", input={"query": "yone age"}),
          blk(type="web_search_tool_result", content=[blk(type="web_search_result", url=OFFICIAL["url"], title="Yone"),
                                                      blk(type="web_search_result", url="https://example.org/x")])]
FETCH = [blk(type="server_tool_use", name="web_fetch", input={"url": WIKI["url"]}),
         blk(type="web_fetch_tool_result", content=blk(type="web_fetch_result", url=WIKI["url"]))]


def test_the_brain_records_every_page_searched_fetched_or_cited():
    seen = {}
    cite = blk(type="text", text="x", citations=[blk(type="web_search_result_location", url="https://www.example.org/x/",
                                                     cited_text="the quoted words")])
    collect_sources(SEARCH + FETCH + [cite], seen)
    assert set(seen) == {norm_url(OFFICIAL["url"]), norm_url(WIKI["url"]), "example.org/x"}
    assert seen["example.org/x"] == "the quoted words"
    errored = [blk(type="web_search_tool_result", content=blk(type="web_search_tool_result_error",
                                                              error_code="max_uses_exceeded"))]
    collect_sources(errored, seen)          # an error result adds nothing and doesn't crash


def test_claude_cannot_mark_its_own_sources_as_checked():
    seen = {norm_url(OFFICIAL["url"]): "cited words"}
    args = card_args(sources=[dict(OFFICIAL, passage=""), dict(WIKI, seen=True)])
    out = mark_sources(args, seen)
    assert [s["seen"] for s in out["sources"]] == [True, False]
    assert out["sources"][0]["passage"] == "cited words"            # filled from the citation
    assert args["sources"][1]["seen"] is True                      # the original isn't changed


def test_the_reply_is_the_text_after_the_last_search():
    blocks = [blk(type="text", text="Let me look that up."), *SEARCH,
              blk(type="text", text='{"speak": "Not officially stated.", '), blk(type="text", text='"status": "done"}')]
    assert reply_text(blocks) == '{"speak": "Not officially stated.", "status": "done"}'
    assert reply_text([blk(type="text", text='{"a": 1}'), *SEARCH, blk(type="text", text="no json here")]) \
        == '{"a": 1}no json here'
    assert norm_url("HTTPS://www.Example.com/a/#top") == "example.com/a"


def test_searches_are_counted_in_the_spend(tmp_path):
    u = SimpleNamespace(input_tokens=0, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0,
                        server_tool_use=SimpleNamespace(web_search_requests=3, web_fetch_requests=2))
    assert cost_usd("claude-haiku-5-5", u) == pytest.approx(0.03)
    usage = Usage(tmp_path / "usage.json")
    usage.add("claude-haiku-5-5", u)
    assert usage.month()["searches"] == 3


def test_the_request_carries_the_research_settings(isolated_app_data, tmp_path):
    from fakes import FakePlatform

    from companion.brain import context as ctxmod
    s = Settings()
    s.update({"research.strictness": "official", "research.min_sources": 3}, source="settings_ui")
    text = ctxmod.build(FakePlatform(tmp_path), s, request="yone age", meta={}, last_actions=[], vault_keys=[])
    block = text.split("<research>")[1].split("</research>")[0]
    assert "strictness: official" in block and "min_sources: 3" in block and "proof_screenshots: on" in block


# ---------------------------------------------------------------- the card window's protocol
@pytest.fixture
def bridge(tmp_path, isolated_app_data):
    from fakes import FakePlatform

    from companion.app import Companion
    from companion.shell_bridge import Bridge
    events: queue.Queue = queue.Queue()
    b = Bridge(Companion(platform=FakePlatform(tmp_path)), events.put, voice=False)
    b.c.executor.actions.cards.capture = Captured()
    b.start()
    b.events = events
    yield b
    b.shutdown()


def wait_for(b, ev, timeout=5):
    while True:
        msg = b.events.get(timeout=timeout)
        if msg["ev"] == ev:
            return msg


def test_the_card_window_and_only_it_can_read_the_card(bridge):
    wait_for(bridge, "ready")
    bridge.c.executor.actions.cards.show(card_args())
    assert wait_for(bridge, "card_open") == {"ev": "card_open", "id": 1}     # no contents broadcast
    proof = wait_for(bridge, "card_proof")
    assert proof["to"] == "card" and proof["id"] == 1
    for sender in ("main", "orb", "settings", "review", None):
        bridge.handle({"cmd": "card", "from": sender, "id": 3, "method": "get"})
        r = wait_for(bridge, "reply")
        assert not r["ok"] and "Only the card" in r["error"]["message"]
    bridge.handle({"cmd": "card", "from": "card", "id": 4, "method": "get"})
    r = wait_for(bridge, "reply")
    assert r["to"] == "card" and r["ok"] and r["result"]["card"]["research"]["answer"] == "Not officially stated"
    assert r["result"]["pos"] == 1 and r["result"]["total"] == 1 and "style" in r["result"]["look"]
    bridge.handle({"cmd": "card", "from": "card", "id": 5, "method": "open", "params": {"id": "1"}})
    assert not wait_for(bridge, "reply")["ok"]
    bridge.handle({"cmd": "card", "from": "card", "id": 6, "method": "get", "params": {"id": 42}})
    assert wait_for(bridge, "reply")["result"] is None


def test_searching_shows_on_the_overlay(bridge):
    wait_for(bridge, "ready")
    bridge.c.notify("researching", "Searching the web…")
    assert wait_for(bridge, "researching")["text"] == "Searching the web…"

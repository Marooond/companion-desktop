"""The card (Jarvis phase c): pictures made by the core, the info and compare kinds, the history,
the card's buttons, and answers on the card in the text and both reply modes."""

from __future__ import annotations

import base64
import io
import queue
import socket
import time

import pytest
from PIL import Image

from companion.card import images
from companion.card.cards import Cards, copy_text
from companion.executor.outcome import DONE, FAILED, done
from companion.perception.model import Element, Snapshot
from companion.platform.base import Rect
from companion.settings import Settings


# ---------------------------------------------------------------- pictures
def png(w=600, h=400, alpha=False) -> bytes:
    img = Image.new("RGBA" if alpha else "RGB", (w, h), (200, 30, 30, 128) if alpha else (200, 30, 30))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def resolver(table):
    def resolve(host, *_a):
        if host not in table:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in table[host]]
    return resolve


class Resp:
    def __init__(self, status=200, headers=None, body=b""):
        self.status, self.headers, self.body = status, headers or {}, body

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read(self, n):
        return self.body[:n]


class Net:
    """Stand-in connections: records where each request went and answers from a script."""

    def __init__(self, script):
        self.script, self.asked = list(script), []

    def __call__(self, scheme, host, ip, port):
        net = self

        class Conn:
            def request(self, method, path, headers):
                net.asked.append((scheme, host, ip, port, path, headers.get("Host")))

            def getresponse(self):
                return net.script.pop(0)

            def close(self):
                pass
        return Conn()


PUBLIC = resolver({"img.example": ["93.184.216.34"], "cdn.example": ["151.101.1.1"],
                   "inside.example": ["10.0.0.5"], "mixed.example": ["93.184.216.34", "127.0.0.1"],
                   "v6local.example": ["::1"], "mapped.example": ["::ffff:192.168.1.1"],
                   "meta.example": ["169.254.169.254"]})


def test_a_picture_is_fetched_from_the_address_that_was_checked():
    net = Net([Resp(200, {"Content-Type": "image/png"}, png())])
    raw = images.fetch("https://img.example/a/b.png?x=1", resolve=PUBLIC, connect=net)
    assert raw.startswith(b"\x89PNG")
    assert net.asked == [("https", "img.example", "93.184.216.34", 443, "/a/b.png?x=1", "img.example")]


@pytest.mark.parametrize("host", ["inside.example", "mixed.example", "v6local.example", "mapped.example",
                                  "meta.example"])
def test_private_and_local_addresses_are_refused(host):
    with pytest.raises(images.ImageError, match="private or local"):
        images.fetch(f"https://{host}/p.png", resolve=PUBLIC, connect=Net([]))


@pytest.mark.parametrize("url", ["file:///C:/secret.png", "ftp://img.example/a.png", "javascript:alert(1)",
                                 "https://user:pw@img.example/a.png", "data:image/png;base64,AAAA"])
def test_only_plain_web_addresses(url):
    with pytest.raises(images.ImageError):
        images.fetch(url, resolve=PUBLIC, connect=Net([]))


def test_redirects_are_checked_too_and_limited():
    net = Net([Resp(302, {"Location": "https://cdn.example/b.png"}), Resp(200, {"Content-Type": "image/png"}, png())])
    assert images.fetch("https://img.example/a.png", resolve=PUBLIC, connect=net)
    assert [a[2] for a in net.asked] == ["93.184.216.34", "151.101.1.1"]
    with pytest.raises(images.ImageError, match="private or local"):
        images.fetch("https://img.example/a.png", resolve=PUBLIC,
                     connect=Net([Resp(301, {"Location": "http://inside.example/x.png"})]))
    loop = Net([Resp(302, {"Location": "/again"}) for _ in range(5)])
    with pytest.raises(images.ImageError, match="too many"):
        images.fetch("https://img.example/a.png", resolve=PUBLIC, connect=loop)


@pytest.mark.parametrize("resp, why", [
    (Resp(404), "answered 404"),
    (Resp(200, {"Content-Type": "text/html"}, b"<html>"), "isn't a picture"),
    (Resp(200, {"Content-Type": "image/svg+xml"}, b"<svg/>"), "isn't a picture"),
    (Resp(200, {"Content-Type": "image/jpeg", "Content-Length": "9000000"}, b""), "too big"),
    (Resp(200, {"Content-Type": "image/jpeg"}, b"x" * (images.MAX_BYTES + 1)), "too big"),
])
def test_what_isnt_a_small_picture_is_refused(resp, why):
    with pytest.raises(images.ImageError, match=why):
        images.fetch("https://img.example/a", resolve=PUBLIC, connect=Net([resp]))


def test_pictures_are_decoded_and_re_encoded_small():
    url = images.data_url(png(1200, 800, alpha=True))
    assert url.startswith("data:image/jpeg;base64,")
    img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert img.format == "JPEG" and max(img.size) == images.MAX_SIDE


@pytest.mark.parametrize("raw", [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"not a picture at all",
                                 b"\x89PNG\r\n\x1a\n broken"])
def test_anything_pillow_cannot_safely_read_is_refused(raw):
    with pytest.raises(images.ImageError):
        images.data_url(raw)


def test_a_decompression_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(images, "MAX_PIXELS", 1000)
    with pytest.raises(images.ImageError, match="too big"):
        images.data_url(png(100, 100))


# ---------------------------------------------------------------- the card service
class Pointer:
    def __init__(self, els):
        self.seen = Snapshot(elements=els, groups=[], viewport=Rect(0, 0, 1000, 800), hwnd=1, title="Shop", app="chrome")


class Pages:
    def __init__(self):
        self.last_facts = {"title": "Sony", "image": "https://img.example/sony.jpg"}
        self.seen_images = {"https://img.example/sony.jpg", "https://img.example/bose.jpg"}


class Plat:
    def __init__(self):
        self.copied = []

    def grab(self, rect):
        return Image.new("RGB", (rect.width, rect.height), (0, 120, 255))

    def copy_text(self, text):
        self.copied.append(text)
        return True


@pytest.fixture
def svc():
    events, opened, fetched = [], [], []
    el = Element("image", "Photo of the Sony", Rect(100, 100, 300, 260))
    el.id = "e4"
    plat = Plat()

    def fetch(url):
        fetched.append(url)
        if "bose" in url:
            raise images.ImageError("couldn't download the picture")
        return "data:image/jpeg;base64,AAAA"
    c = Cards(Settings(), lambda k, d: events.append((k, d)), lambda url: (opened.append(url), done("ok"))[1],
              pointer=Pointer([el]), pages=Pages(), platform=plat, fetch_image=fetch)
    c.events, c.opened, c.fetched, c.plat = events, opened, fetched, plat
    return c


def wait_event(svc, kind, n=1, timeout=3):
    end = time.monotonic() + timeout
    while sum(1 for k, _ in svc.events if k == kind) < n:
        assert time.monotonic() < end, f"no {kind}"
        time.sleep(0.01)
    return [d for k, d in svc.events if k == kind]


INFO = {"kind": "info", "title": "Sony WH-CH720N", "image": "page", "link": "https://shop.example/p/720",
        "body": "Light noise-cancelling headphones with a **35-hour** battery.\n\nReviewers like the comfort.",
        "facts": [{"label": "Price", "value": "£79"}, "Rating: ★ 4.4 (2,310)", {"label": "", "value": "amazon.co.uk"},
                  "Battery: 35 h", "Weight: 192 g"]}


def test_an_info_card_shows_at_once_and_its_picture_follows(svc):
    out = svc.show(INFO)
    assert out.status == DONE and svc.events[0] == ("card_open", 1)
    card = svc.get()["card"]
    assert card["kind"] == "info" and card["title"] == "Sony WH-CH720N" and card["site"] == "shop.example"
    assert card["body"].startswith("Light noise-cancelling") and "\n\n" in card["body"]
    assert [f["label"] for f in card["facts"]] == ["Price", "Rating", "", "Battery"]      # at most 4
    ev = wait_event(svc, "card_image")[0]
    assert ev == {"id": 1, "item": -1, "image": "data:image/jpeg;base64,AAAA", "state": "done"}
    assert svc.get(1)["card"]["image_state"] == "done" and svc.fetched == ["https://img.example/sony.jpg"]


def test_a_picture_can_be_a_crop_of_what_was_pointed_at(svc):
    svc.show(dict(INFO, image="e4"))
    card = svc.get()["card"]
    assert card["image"].startswith("data:image/jpeg;base64,") and card["image_state"] == "done"
    assert svc.fetched == []
    svc.show(dict(INFO, image="e99"))                     # not in the last list: no picture, still a card
    assert svc.get()["card"]["image_state"] == "failed"


def test_only_pictures_that_appeared_in_page_data_are_fetched(svc):
    svc.show(dict(INFO, image="https://tracker.example/pixel.gif"))
    assert svc.get()["card"]["image_state"] == "failed" and svc.fetched == []
    svc.show(dict(INFO, image="http://127.0.0.1:8080/admin.png"))
    assert svc.fetched == []


def test_a_compare_card_has_two_to_four_items(svc):
    out = svc.show({"kind": "compare", "title": "Three headphones", "body": "The Sony is the best value.",
                    "items": [{"title": "Sony", "image": "https://img.example/sony.jpg", "facts": ["£79", "★ 4.4"],
                               "link": "https://shop.example/sony"},
                              {"title": "Bose", "image": "https://img.example/bose.jpg", "facts": ["£249"]},
                              {"title": "JBL", "facts": ["£59"], "link": "javascript:alert(1)"}]})
    assert out.status == DONE
    items = svc.get()["card"]["items"]
    assert [i["title"] for i in items] == ["Sony", "Bose", "JBL"] and items[2]["link"] == ""
    got = wait_event(svc, "card_image", 2)
    assert {(e["item"], e["state"]) for e in got} == {(0, "done"), (1, "failed")}
    assert svc.show({"kind": "compare", "items": [{"title": "Only one"}]}).status == FAILED
    assert svc.show({"kind": "compare", "items": [{"title": "A"}, {"facts": ["no title"]}]}).status == FAILED


@pytest.mark.parametrize("args, why", [({"kind": "info"}, "title"), ({"kind": "poster", "title": "x"}, "kind")])
def test_unusable_cards_are_a_failed_step(svc, args, why):
    out = svc.show(args)
    assert out.status == FAILED and why in out.message and svc.get() is None


def test_the_last_ten_cards_are_kept_for_back_and_forward(svc):
    for n in range(12):
        svc.show_text(f"Answer {n}. With more after it.")
    got = svc.get()
    assert got["total"] == 10 and got["pos"] == 10 and got["card"]["title"] == "Answer 11."
    assert svc.get(got["card"]["id"], -1)["card"]["title"] == "Answer 10."
    assert svc.get(got["card"]["id"], -50)["pos"] == 1 and svc.get(got["card"]["id"], -50)["card"]["title"] == "Answer 2."
    assert svc.get(1) is None                                # gone from the history


def test_open_and_copy_use_the_cards_own_text_and_address(svc):
    svc.show(INFO)
    assert svc.open(1).status == DONE and svc.opened == ["https://shop.example/p/720"]
    assert svc.copy(1).status == DONE
    text = svc.plat.copied[0]
    assert text.startswith("Sony WH-CH720N\n") and "Price: £79" in text and text.endswith("https://shop.example/p/720")
    svc.show_text("No link here.")
    assert svc.open(2).status == FAILED and svc.copy(99).status == FAILED


def test_copy_text_of_a_compare_card():
    card = {"kind": "compare", "title": "Comparison", "body": "", "facts": [], "link": "",
            "items": [{"title": "A", "facts": [{"label": "Price", "value": "£1"}], "link": "https://a.example/"},
                      {"title": "B", "facts": [], "link": ""}]}
    assert copy_text(card) == "Comparison\n\nA\nPrice: £1\nhttps://a.example/\n\nB"


# ---------------------------------------------------------------- answers on the card (reply modes)
@pytest.fixture
def bridge(tmp_path, isolated_app_data):
    from fakes import FakePlatform

    from companion.app import Companion
    from companion.shell_bridge import Bridge
    events: queue.Queue = queue.Queue()
    b = Bridge(Companion(platform=FakePlatform(tmp_path)), events.put, voice=False)
    b.start()
    b.events = events
    yield b
    b.shutdown()


def answer(text, detail=""):
    from companion.executor.outcome import Outcome
    from companion.router import RouteResult
    route = RouteResult(kind="handoff", intent=None, slots={}, confidence=0.0, reason="question", text="q",
                        normalised="q")
    return route, Outcome(DONE, text, True, detail, chat=True)


LONG = ("The Sony is the better buy for most people. It costs £79, lasts 35 hours and reviewers rate it 4.4. "
        "The Bose cancels more noise but costs three times as much, and the JBL is lighter but quieter.")


@pytest.mark.parametrize("mode, text, on_card", [
    ("voice", LONG, False), ("text", "Paris.", False), ("text", LONG, True), ("both", "Paris.", True),
])
def test_answers_go_on_the_card_by_reply_mode(bridge, mode, text, on_card):
    bridge.c.settings.update({"voice.reply": mode}, source="test")
    route, out = answer(text)
    meta = {"input_mode": "voice", "card_before": bridge._cards().latest_id()}
    assert bridge._answer_card(route, out, meta) is on_card
    got = bridge._cards().get()
    assert (got is not None) is on_card
    if on_card:
        card = got["card"]
        assert card["title"] == text.split(". ")[0].rstrip(".") + "." and (card["body"] == text or len(text) < 20)


def test_a_card_claude_showed_this_turn_counts_and_actions_never_make_one(bridge):
    from companion.router import RouteResult
    bridge.c.settings.update({"voice.reply": "both"}, source="test")
    before = bridge._cards().latest_id()
    bridge._cards().show(INFO | {"image": ""})
    route, out = answer("Here it is.")
    assert bridge._answer_card(route, out, {"card_before": before}) is True
    assert bridge._cards().get()["total"] == 1                      # no second card for the same answer
    action = RouteResult(kind="action", intent="media", slots={}, confidence=1.0, reason="", text="pause",
                         normalised="pause")
    assert bridge._answer_card(action, done("Paused."), {"card_before": bridge._cards().latest_id()}) is False


def test_the_spoken_line_is_short_when_the_rest_is_on_the_card():
    from companion.shell_bridge import short_line
    assert short_line(LONG) == "The Sony is the better buy for most people."
    long_first = "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen."
    assert short_line(long_first) == "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen…"

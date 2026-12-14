"""Pointing and clicking by description (Jarvis phase a): the ring comes before the click, risky
clicks are refused in code, stale lists are read again, and "no, the one before it" still works
after the page changes and comes back."""

from __future__ import annotations

import pytest

from companion.executor.outcome import DONE, FAILED, REFUSED
from companion.executor.pointer import Pointer
from companion.perception.model import Element
from companion.platform.base import Rect
from companion.settings import Settings
from fakes import FakePlatform
from test_perception import E, TALL, product_grid


@pytest.fixture
def setup(tmp_path, isolated_app_data):
    p = FakePlatform(tmp_path)
    shop = p.add_window("Results - Shop - Microsoft Edge", "C:\\Program Files\\Microsoft\\Edge\\msedge.exe", "Edge",
                        p._monitors[1])
    p.order.insert(0, shop.hwnd)
    p.active_window = lambda: shop
    raw = product_grid()
    for i, e in enumerate(raw):
        e.ref = i
    p.screen = (raw, TALL)
    events = []
    locked = {"hwnd": None}
    ptr = Pointer(p, Settings(), lambda k, d: events.append((k, d)), locked_window=lambda: locked["hwnd"])
    ptr.ring_ms = 0
    return p, ptr, shop, events, locked


def clicks(p):
    return [c for c in p.calls if c[0] in ("ring", "click_at", "move", "wheel_at", "drag")]


def test_reading_the_screen_gives_claude_a_numbered_list(setup):
    p, ptr, shop, events, _ = setup
    out, text = ptr.look()
    assert out.status == DONE and "group" in text and "r2c3" in text and "£89.00" in text
    assert ptr.seen is not None and ptr.seen.browser


def test_second_row_third_place_is_ringed_then_clicked(setup):
    p, ptr, shop, events, _ = setup
    out = ptr.click({"row": 2, "col": 3})
    assert out.status == DONE and "Headphones model 7" in out.message and "row 2, place 3" in out.message
    steps = clicks(p)
    assert [s[0] for s in steps] == ["ring", "click_at"]
    picture = Rect(800, 480, 1000, 660)                       # tile 7's picture link
    assert steps[1][1:3] == picture.center
    assert events[0][0] == "ring"


def test_no_the_one_before_it_after_the_page_changed_and_came_back(setup):
    p, ptr, shop, events, _ = setup
    ptr.click({"row": 2, "col": 3})
    shop.title = "Headphones model 7 - Shop - Microsoft Edge"      # the product page
    p.screen = ([E("button", "Add to Basket", 900, 400, 200, 40)], TALL)
    ptr.look()
    shop.title = "Results - Shop - Microsoft Edge"                 # back to the results
    raw = product_grid()
    for i, e in enumerate(raw):
        e.ref = 1000 + i
    p.screen = (raw, TALL)
    p.calls.clear()
    out = ptr.click({"from": "last", "dir": "before"})
    assert out.status == DONE and "Headphones model 6" in out.message


def test_an_id_from_the_list_still_works_after_scrolling(setup):
    p, ptr, shop, events, _ = setup
    _, text = ptr.look()
    tile = ptr.seen.main_group().at(3, 1)
    ptr.scroll({"row": 1, "col": 1}, "down", 3)
    raw = product_grid(top=20)                                    # everything moved up
    for i, e in enumerate(raw):
        e.ref = 2000 + i
    p.screen = (raw, TALL)
    p.calls.clear()
    out = ptr.click(tile.id)
    assert out.status == DONE and "Headphones model 9" in out.message
    assert clicks(p)[-1][1:3] == Rect(300, 680, 500, 860).center


def test_risky_clicks_are_refused_whatever_aims_them(setup):
    p, ptr, shop, events, _ = setup
    p.screen = ([E("button", "Buy now", 900, 400, 200, 40), E("button", "Add to Basket", 900, 460, 200, 40)], TALL)
    out = ptr.click({"text": "buy now"})
    assert out.status == REFUSED and "Review card" in out.message
    assert ptr.click({"text": "add to basket"}).status == DONE
    # by a point: judged by what's under it
    ptr.remember_view(Rect(0, 0, 1920, 1080), 1.0)
    p.under = Element("button", "Place your order", Rect(900, 400, 1100, 440))
    assert ptr.click_at({"x": 950, "y": 420}).status == REFUSED
    p.under = None                                                # unknown spot in a web page: not blind
    assert ptr.click_at({"x": 950, "y": 420}).status == REFUSED
    assert not [c for c in p.calls if c[0] == "click_at" and c[1] == 950]


def test_nothing_is_clicked_in_a_page_whose_review_card_is_waiting(setup):
    p, ptr, shop, events, locked = setup
    locked["hwnd"] = shop.hwnd
    out = ptr.click({"row": 1, "col": 1})
    assert out.status == REFUSED and "Review card is waiting" in out.message and not clicks(p)


def test_it_checks_the_target_is_still_there(setup):
    p, ptr, shop, events, _ = setup
    ptr.look()
    tile = ptr.seen.main_group().at(1, 2)
    p.moved[tile.target().ref] = Rect(560, 200, 760, 380)          # an image loaded above it
    assert ptr.click(tile.id).status == DONE
    assert clicks(p)[-1][1:3] == Rect(560, 200, 760, 380).center
    tile2 = ptr.seen.main_group().at(1, 3)
    p.gone.add(tile2.target().ref)
    ptr.dirty = False
    out = ptr.click(tile2.id)
    assert out.status == FAILED and "isn't on screen" in out.message


def test_something_in_the_way_is_reported(setup):
    p, ptr, shop, events, _ = setup
    p.blocker = "My orb or message box is over that spot. Move the orb, or click it yourself."
    out = ptr.click({"row": 1, "col": 1})
    assert out.status == FAILED and "orb" in out.message and not [c for c in p.calls if c[0] == "click_at"]


def test_points_come_from_the_last_picture(setup):
    p, ptr, shop, events, _ = setup
    assert ptr.click_at({"x": 10, "y": 10}).status == FAILED          # no picture yet
    ptr.remember_view(Rect(0, 0, 1920, 1080), 0.5)                    # Claude saw it at half size
    p.under = Element("link", "Headphones model 1", Rect(300, 150, 500, 330))
    assert ptr.click_at({"x": 200, "y": 120}).status == DONE
    assert [c for c in p.calls if c[0] == "click_at"][-1][1:3] == (400, 240)
    assert "outside" in ptr.click_at({"x": 5000, "y": 10}).message


def test_hover_scroll_and_drag(setup):
    p, ptr, shop, events, _ = setup
    assert ptr.hover({"row": 1, "col": 4}).status == DONE
    assert ptr.scroll({"row": 2, "col": 1}, "down", 4).status == DONE
    assert ptr.drag({"row": 1, "col": 1}, {"row": 1, "col": 2}).status == DONE
    kinds = [c[0] for c in clicks(p)]
    assert kinds == ["ring", "move", "ring", "wheel_at", "ring", "drag"]
    p.screen = ([E("item", "notes.txt", 100, 100, 200, 24), E("item", "Recycle Bin", 100, 400, 80, 80)], TALL)
    ptr.dirty = True
    out = ptr.drag({"text": "notes.txt"}, {"text": "recycle bin"})
    assert out.status == REFUSED and "delete" in out.message


def test_marks_when_nothing_reports_its_parts(setup):
    p, ptr, shop, events, _ = setup
    p.screen = ([], TALL)
    p.active_window = lambda: shop
    p.where[shop.hwnd] = p._monitors[1]
    out, jpeg, text = ptr.marks_picture()
    assert out.status == DONE and jpeg[:2] == b"\xff\xd8" and "m48" in text and "grid" in text
    p.under = Element("button", "", Rect(0, 0, 10, 10))
    assert ptr.click("m10").status == DONE
    out, jpeg, text = ptr.marks_picture(zoom="m10")
    assert out.status == DONE and "m16" in text
    assert ptr.click("m99").status == FAILED


def test_the_next_request_knows_what_was_pointed_at(setup):
    p, ptr, shop, events, _ = setup
    ptr.look()
    ptr.click({"row": 2, "col": 3})
    ctx = ptr.context()
    assert "last_target:" in ctx and "row 2 place 3" in ctx and "Headphones model 7" in ctx
    ptr.dirty = False
    assert "last_elements" in ptr.context()
    shop.title = "Something else"
    assert "last_elements" not in ptr.context() and "last_target" in ptr.context()


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="the ring is a Windows window")
def test_the_ring_sits_just_outside_the_target():
    from companion.platform.windows.ring import colour_ref, geometry
    outer, thick, radius = geometry(Rect(100, 100, 200, 150), 1.5)
    assert (outer, thick, radius) == (Rect(90, 90, 210, 160), 4, 15)
    assert geometry(Rect(0, 0, 10, 10), 1.0) == (Rect(-7, -7, 17, 17), 3, 10)
    assert colour_ref("#38E1FF") == 0xFFE138 and colour_ref("nonsense") == 0xFFE138


def test_a_window_with_a_dialog_open_is_not_clicked(monkeypatch):
    """A modal dialog disables its owner and Windows drops clicks on it: say so instead of 'Clicked'."""
    from companion.platform.windows import win32
    monkeypatch.setattr(win32.win32gui, "WindowFromPoint", lambda pt: 11)
    monkeypatch.setattr(win32.win32gui, "GetAncestor", lambda h, flag: 10)
    monkeypatch.setattr(win32.win32gui, "GetWindowText", lambda h: "Shop results")
    monkeypatch.setattr(win32, "_pid", lambda h: 4242)
    enabled = {"on": False}
    monkeypatch.setattr(win32.win32gui, "IsWindowEnabled", lambda h: enabled["on"])
    msg = win32.covered(5, 5, 10, 4242)
    assert "dialog open" in msg and "Shop results" in msg
    enabled["on"] = True
    assert win32.covered(5, 5, 10, 4242) == ""


def test_said_out_loud_it_runs_without_claude(setup, router):
    """The router reads "click the third icon in the toolbar"; the executor reads the screen and counts."""
    from companion.executor.executor import Executor
    from companion.executor.action_log import ActionLog
    p, ptr, shop, events, _ = setup
    raw = [E("button", n, 10 + i * 40, 60, 32, 32) for i, n in enumerate(["Back", "Forward", "Up", "Refresh"])]
    raw += [E("item", f"file{i}.txt", 10, 120 + i * 28, 180, 24) for i in range(5)]
    for i, e in enumerate(raw):
        e.ref = 500 + i
    p.screen = (raw, TALL)
    ex = Executor(p, Settings(), action_log=ActionLog(p.tmp))
    ex.actions.pointer.ring_ms = 0
    out = ex.handle(router.route("click the third icon in the toolbar"))
    assert out.status == DONE and "“Up”" in out.message
    out = ex.handle(router.route("no, the one before it"))
    assert out.status == DONE and "“Forward”" in out.message
    out = ex.handle(router.route("right click the second file"))
    assert out.status == DONE and "file1.txt" in out.message
    assert [c for c in p.calls if c[0] == "click_at"][-1][3] == "right"

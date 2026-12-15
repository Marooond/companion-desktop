"""Seeing the screen the way the user describes it (Jarvis phase a): grouping, counting rows and
places the way a person does, resolving selectors, and which clicks need a Review card."""

from __future__ import annotations

import pytest

from companion.perception import layout, marks, safety
from companion.perception.model import Element, parse_price, parse_rating, parse_reviews
from companion.perception.select import NoMatch, colour_of, resolve
from companion.platform.base import Rect

VIEW = Rect(0, 0, 1920, 1032)


def E(role, name, x, y, w, h, value=""):
    return Element(role, name, Rect(x, y, x + w, y + h), value=value)


PRICES = [[39.99, 79.0, 24.5, 129.0], [59.99, 19.99, 89.0, 45.0], [99.0, 15.0, 65.0, 35.0]]
RATINGS = [[4.5, 4.4, 3.9, 4.8], [4.1, 4.6, 4.2, 3.5], [4.0, 4.9, 3.8, 4.3]]


def product_grid(rows=3, cols=4, top=150, left=300, pitch_y=330, pitch_x=250, extra=()):
    """A results page: a nav bar, then tiles of image link + title link + price + rating text."""
    raw = [E("link", "Home", 20, 20, 60, 30), E("link", "Deals", 100, 20, 60, 30), E("link", "Basket", 180, 20, 70, 30),
           E("input", "Search", 300, 20, 600, 32)]
    for r in range(rows):
        for c in range(cols):
            x, y = left + c * pitch_x, top + r * pitch_y
            n = r * cols + c + 1
            raw += [E("link", "", x, y, 200, 180),                                        # the picture
                    E("image", f"Photo of item {n}", x, y, 200, 180),
                    E("link", f"Headphones model {n} wireless noise cancelling", x, y + 190, 200, 40),
                    E("text", f"£{PRICES[r % 3][c % 4]:.2f}", x, y + 236, 70, 20),
                    E("text", f"{RATINGS[r % 3][c % 4]} out of 5 stars", x, y + 260, 120, 18),
                    E("text", f"({(n * 137):,})", x + 125, y + 260, 50, 18)]
    return raw + list(extra)


def snap_of(raw, view=VIEW, **kw):
    return layout.build(raw, view, title="Results", app="Edge", browser=True, **kw)


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize("text,value", [("£39.99", 39.99), ("Now $1,299.00 was $1,499", 1299.0), ("19,99 €", 19.99), ("1.299,00 €", 1299.0),
                                        ("12 €", 12.0), ("EUR 15", 15.0), ("no price", None), ("Model 2024", None)])
def test_prices(text, value):
    assert parse_price(text)[0] == value


def test_ratings_and_review_counts():
    assert parse_rating("4.5 out of 5 stars") == 4.5 and parse_rating("★ 4,2") == 4.2 and parse_rating("9 stars") is None
    assert parse_reviews("2,310 ratings") == 2310 and parse_reviews("(85)") == 85


# ---------------------------------------------------------------- groups, rows, places
def test_a_product_grid_is_counted_like_a_person_would():
    snap = snap_of(product_grid(), TALL)
    g = snap.main_group()
    assert (g.kind, g.rows, g.cols, len(g.members)) == ("grid", 3, 4, 12)
    tile = g.at(2, 3)
    assert tile.name == "Headphones model 7 wireless noise cancelling"
    assert (tile.price, tile.rating, tile.reviews) == (89.0, 4.2, 7 * 137)
    assert tile.target().role == "link"
    # the titles were folded into their tiles, not listed again
    assert sum(1 for e in snap.elements if "Headphones model 7" in e.name) == 1
    # ids follow reading order: the nav bar first, then the grid row by row
    assert snap.elements[0].name == "Home"
    assert [m.id for m in g.row_members(1)] == sorted([m.id for m in g.row_members(1)], key=lambda i: int(i[1:]))


def test_only_what_is_mostly_visible_counts():
    raw = product_grid(rows=4)
    view = Rect(0, 0, 1920, 150 + 3 * 330 + 60)        # the fourth row shows only its top 60 px
    g = snap_of(raw, view).main_group()
    assert g.rows == 3 and len(g.members) == 12
    # a tile cut in half at the right edge doesn't count either
    g = snap_of(product_grid(), Rect(0, 0, 300 + 3 * 250 + 90, 1032)).main_group()
    assert g.cols == 3


def test_ragged_rows_still_line_up():
    raw = [E("link", f"Item {i}", 100 + i * 220, 200, 200, 140 + (i % 3) * 45) for i in range(4)]
    raw += [E("link", f"Item {4 + i}", 100 + i * 220, 450, 200, 140 + (i % 2) * 70) for i in range(4)]
    g = snap_of(raw).main_group()
    assert (g.rows, g.cols) == (2, 4) and g.at(2, 1).name == "Item 4"


def test_masonry_columns_count_rows_by_where_items_start():
    heights = [[300, 180, 240], [200, 320, 150], [260, 200, 280]]
    raw = []
    for c in range(3):
        y = 100
        for r in range(3):
            raw.append(E("link", f"pin c{c} r{r}", 100 + c * 260, y, 240, heights[c][r]))
            y += heights[c][r] + 16
    g = snap_of(raw, Rect(0, 0, 1920, 2000)).main_group()
    assert g.at(1, 1).name == "pin c0 r0" and g.at(1, 3).name == "pin c2 r0"
    assert len(g.row_members(1)) == 3
    assert all(m.col <= 3 for m in g.members) and len(g.members) == 9


def test_a_results_list_takes_its_snippets_along():
    raw = []
    for i, w in enumerate((420, 610, 300, 520)):
        y = 200 + i * 130
        raw += [E("link", f"Result {i + 1} title", 200, y, w, 30),
                E("text", f"Snippet for result {i + 1} with some words", 200, y + 36, 640, 40)]
    snap = snap_of(raw)
    g = snap.main_group()
    assert (g.kind, g.rows) == ("list", 4)
    assert g.at(3, 1).name == "Result 3 title" and any("Snippet for result 3" in p.name for p in g.at(3, 1).parts)


def test_a_toolbar_and_a_side_list_are_separate_groups():
    raw = [E("button", n, 10 + i * 40, 60, 32, 32) for i, n in enumerate(["Back", "Forward", "Up", "Refresh", "New"])]
    raw += [E("item", f"Folder {i}", 10, 120 + i * 28, 180, 24) for i in range(6)]
    snap = snap_of(raw)
    bar = next(g for g in snap.groups if g.kind == "row")
    side = next(g for g in snap.groups if g.kind == "list")
    assert bar.at(1, 3).name == "Up" and side.at(4, 1).name == "Folder 3"


def test_two_grids_far_apart_stay_apart():
    main = [E("link", f"Main {i}", 300 + (i % 3) * 220, 200 + (i // 3) * 220, 200, 200) for i in range(6)]
    side = [E("link", f"Side {i}", 1500, 200 + i * 240, 200, 200) for i in range(3)]
    snap = snap_of(main + side)
    assert len(snap.groups) == 2 and snap.main_group().members[0].name == "Main 0"


def test_a_link_and_its_picture_are_one_thing():
    snap = snap_of([E("link", "", 100, 100, 200, 150), E("image", "Red trainers", 100, 100, 200, 150)])
    assert len(snap.elements) == 1 and snap.elements[0].role == "link" and snap.elements[0].name == "Red trainers"


def test_the_list_for_claude_is_compact_and_marks_the_main_group():
    snap = snap_of(product_grid(), TALL)
    text = layout.describe(snap)
    assert "group" in text and "(main)" in text and "r2c3" in text and "£89.00" in text and "★4.2" in text
    assert "Headphones model 7" in text
    found = layout.describe(snap, find="model 11")
    assert "model 11" in found and "model 7 " not in found
    assert "nothing usable" in layout.describe(snap_of([]))


# ---------------------------------------------------------------- which one?
TALL = Rect(0, 0, 1920, 1200)       # every row of the grid fully on screen


@pytest.fixture
def grid():
    return snap_of(product_grid(), TALL)


def test_rows_and_places(grid):
    assert resolve(grid, {"row": 2, "col": 3}).name.startswith("Headphones model 7 ")
    assert resolve(grid, {"row": 1, "col": -1}).name.startswith("Headphones model 4 ")      # last on the top row
    assert resolve(grid, {"row": -1, "col": 1}).name.startswith("Headphones model 9 ")
    with pytest.raises(NoMatch, match="only 3 rows"):
        resolve(grid, {"row": 5, "col": 1})
    with pytest.raises(NoMatch, match="Which one in row 2"):
        resolve(grid, {"row": 2})


def test_relative_to_the_last_one(grid):
    last = resolve(grid, {"row": 2, "col": 3})
    assert resolve(grid, {"from": "last", "dir": "before"}, last).name.startswith("Headphones model 6 ")
    assert resolve(grid, {"from": "last", "dir": "right"}, last).name.startswith("Headphones model 8 ")
    assert resolve(grid, {"from": "last", "dir": "below"}, last).name.startswith("Headphones model 11 ")
    assert resolve(grid, {"from": "last", "dir": "above"}, last).name.startswith("Headphones model 3 ")
    assert resolve(grid, {"from": "last", "dir": "after", "steps": 2}, last).name.startswith("Headphones model 9 ")
    first = resolve(grid, {"row": 1, "col": 1})
    with pytest.raises(NoMatch, match="first one"):
        resolve(grid, {"from": "last", "dir": "before"}, first)
    with pytest.raises(NoMatch, match="haven't picked"):
        resolve(grid, {"from": "last", "dir": "before"})


def test_picks_and_reading_order(grid):
    assert resolve(grid, {"pick": "cheapest"}).price == 15.0
    # only prices you can see count: with the bottom row's prices cut off, 19.99 is the cheapest
    assert resolve(snap_of(product_grid()), {"pick": "cheapest"}).price == 19.99
    assert resolve(grid, {"pick": "dearest"}).price == 129.0
    assert resolve(grid, {"pick": "best_rated"}).rating == 4.9
    assert resolve(grid, {"pick": "most_reviews"}).name.startswith("Headphones model 12 ")
    assert resolve(grid, {"index": 5}).name.startswith("Headphones model 5 ")
    assert resolve(grid, {"index": -1}).name.startswith("Headphones model 12 ")
    no_prices = snap_of([E("link", f"Thing {i}", 100 + i * 220, 100, 200, 200) for i in range(3)])
    with pytest.raises(NoMatch, match="prices"):
        resolve(no_prices, {"pick": "cheapest"})


def test_by_text_and_by_id(grid):
    assert resolve(grid, {"text": "model 10"}).name.startswith("Headphones model 10 ")
    tile = resolve(grid, {"row": 3, "col": 1})
    assert resolve(grid, tile.id) is tile and resolve(grid, {"id": tile.id}) is tile
    with pytest.raises(NoMatch, match="no e999"):
        resolve(grid, "e999")
    with pytest.raises(NoMatch, match="matching"):
        resolve(grid, {"text": "toaster"})


def test_by_colour(grid):
    g = grid.main_group()
    red = g.at(2, 2)
    pic = next(p for p in [red] + red.parts if p.role in ("image", "link"))

    def crop(rect):
        from PIL import Image
        inside = pic.box.left <= rect.left and rect.right <= pic.box.right and pic.box.top <= rect.top
        return Image.new("RGB", (10, 10), (210, 30, 40) if inside else (245, 245, 245))
    assert resolve(grid, {"colour": "red"}, crop=crop) is red
    assert resolve(grid, {"color": "crimson"}, crop=crop) is red
    with pytest.raises(NoMatch, match="looks green"):
        resolve(grid, {"colour": "green"}, crop=crop)
    assert colour_of(20, 60, 200) == "blue" and colour_of(250, 250, 250) == "white" and colour_of(10, 10, 10) == "black"


def test_the_group_defaults_to_the_last_ones(grid):
    bar_items = [e for e in grid.elements if e.group and grid.group(e.group).kind == "row"]
    nav = grid.group(bar_items[0].group)
    assert resolve(grid, {"col": 2}, last=nav.members[0]).name == "Deals"
    assert resolve(grid, {"row": 1, "col": 2}).name.startswith("Headphones model 2 ")      # main group otherwise


# ---------------------------------------------------------------- which clicks need a Review card
@pytest.mark.parametrize("name,role,browser,kind", [
    ("Buy now", "button", True, "buy"), ("Add to Basket", "button", True, ""), ("Proceed to checkout", "button", True, "buy"),
    ("Place your order", "button", True, "buy"), ("Book now", "link", True, "book"), ("Send", "button", False, "send"),
    ("Post", "button", True, "send"), ("Delete", "menuitem", False, "delete"), ("Remove from basket", "link", True, ""),
    ("Empty Recycle Bin", "menuitem", False, "delete"), ("Continue", "button", True, "send"), ("Continue", "button", False, ""),
    ("Next", "button", True, ""), ("Sign in", "button", True, ""), ("Rename", "menuitem", False, ""),
    ("Headphones model 7", "link", True, ""), ("Search", "input", True, "")])
def test_risky_clicks(name, role, browser, kind):
    assert safety.risk(name, role, in_browser=browser) == kind


def test_a_download_link_to_a_program_is_risky():
    assert safety.risk("Download", "link", "https://example.com/setup.exe") == "program"
    assert safety.risk("Example", "link", "https://example.com") == ""
    assert "won't press it" in safety.refusal("Buy now", "buy")


# ---------------------------------------------------------------- marks
def test_marks_map_back_to_the_screen():
    cells = marks.grid(Rect(0, 0, 1600, 1200), 8, 6)
    assert len(cells) == 48 and cells[9] == Rect(200, 200, 400, 400)
    v = marks.View(Rect(-2560, 0, 0, 1600), marks.scale_for(Rect(-2560, 0, 0, 1600)))
    assert v.to_screen(784, 490) == (-1280, 800)


def test_marks_are_drawn_on_the_picture():
    from io import BytesIO

    from PIL import Image
    region = Rect(0, 0, 800, 600)
    jpeg = marks.draw(Image.new("RGB", (800, 600), (30, 30, 30)), region, [("m1", Rect(10, 10, 110, 60))], 1.0)
    pic = Image.open(BytesIO(jpeg))
    assert pic.size == (800, 600) and pic.getpixel((50, 10)) != (30, 30, 30)


def test_a_tile_opens_through_its_link_not_its_basket_button():
    from companion.perception.model import Element
    from companion.platform.base import Rect
    tile = Element("image", "Photo 7", Rect(0, 0, 200, 160))
    tile.parts = [Element("button", "Add to basket", Rect(0, 170, 100, 190)),
                  Element("link", "Headphones model 7", Rect(0, 200, 200, 230))]
    assert tile.target().name == "Headphones model 7"
    tile.parts = [Element("button", "Add to basket", Rect(0, 170, 100, 190))]
    assert tile.target().name == "Add to basket"

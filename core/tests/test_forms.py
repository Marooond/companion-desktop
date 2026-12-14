"""Form filling and the Review & Confirm card (Phase 6): what each field asks for, which saved detail
answers it, filling locally, the card, and submitting only after a click on the card.

The browser is a fake: a form in memory that behaves like the page (see fake_forms.py)."""

import json

import pytest
from fakes import FakeBrowser, FakePlatform, signup_form

from companion.executor import Executor
from companion.executor.action_log import ActionLog
from companion.executor.outcome import DONE, FAILED, NEEDS_ATTENTION, NEEDS_CONFIRMATION, REFUSED
from companion.forms.model import Button, Field, Form, classify, mask, match_saved
from companion.settings import Settings

SAVED = {"fields": {"full_name": "Sam Rivers", "email": "sam.rivers@uni.example.ac.uk", "student_id": "100274417",
                    "phone": "07700 900123"},
         "custom": [{"label": "Year of study", "value": "3"}]}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


@pytest.fixture
def plat(tmp_path):
    return FakePlatform(tmp_path)


@pytest.fixture
def settings(isolated_app_data):
    return Settings()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def ex(plat, settings, tmp_path, clock):
    events = []
    ex = Executor(plat, settings, action_log=ActionLog(tmp_path), on_event=lambda k, d: events.append((k, d)))
    forms = ex.actions.forms
    forms._vault = lambda: json.loads(json.dumps(SAVED))
    forms.clock, forms.sleep = clock, clock.sleep
    ex.events = events
    return ex


@pytest.fixture
def page(plat):
    return FakeBrowser(plat)


def fill_form(ex, router):
    return ex.handle(router.route("fill in this form with my details"))


def confirm(ex, clock, held=False):
    card = ex.actions.forms.card()
    clock.t += 1.5
    return ex.review("confirm", {"id": card["id"], "version": card["version"], "held": held})


# ---------------------------------------------------------------- what a field asks for
@pytest.mark.parametrize("label,kind,expected", [
    ("Password", "password", "password"),
    ("Confirm your PIN", "text", "password"),
    ("Card number", "text", "payment"),
    ("CVV", "text", "payment"),
    ("Sort code", "text", "payment"),
    ("Passport number", "text", "gov_id"),
    ("National Insurance number", "text", "gov_id"),
    ("I agree to the terms and conditions", "checkbox", "consent"),
    ("Keep me updated with news and offers", "checkbox", "marketing"),
    ("Remember me", "checkbox", ""),
    ("Full name", "text", ""),
])
def test_classify(label, kind, expected):
    assert classify(label, kind) == expected


@pytest.mark.parametrize("label,key,value", [
    ("Full name *", "full_name", "Sam Rivers"),
    ("First name", "full_name", "Sam"),
    ("Surname", "full_name", "Rivers"),
    ("Email address", "email", "sam.rivers@uni.example.ac.uk"),
    ("Confirm email", "email", "sam.rivers@uni.example.ac.uk"),
    ("Mobile number", "phone", "07700 900123"),
    ("Student number", "student_id", "100274417"),
    ("Year of study", "Year of study", "3"),
])
def test_saved_details_answer_the_right_fields(label, key, value):
    m = match_saved(Field("f1", label), SAVED["fields"], SAVED["custom"])
    assert m is not None and (m.key, m.value) == (key, value)


@pytest.mark.parametrize("label", ["Company name", "Emergency contact name", "Username", "Card number",
                                   "Favourite colour", "Postcode"])
def test_no_guessing_for_fields_nothing_saved_answers(label):
    assert match_saved(Field("f1", label), SAVED["fields"], []) is None


def test_passwords_and_boxes_are_never_matched():
    assert match_saved(Field("f1", "Email", "password"), SAVED["fields"]) is None
    assert match_saved(Field("f1", "Email me", "checkbox"), SAVED["fields"]) is None


def test_masking():
    assert mask("sam.rivers@uni.example.ac.uk") == "s•••@uni.example.ac.uk"
    assert mask("100274417", "gov_id") == "••••4417"
    assert mask("07700 900123") == "••••0123"
    assert mask("Sam Rivers") == "S••••••"
    assert mask("hunter2", "password") == "••••••••"
    assert mask("") == ""


def test_finding_fields_and_the_submit_button():
    form = signup_form()
    assert form.field("f2").label == "Email address"
    assert form.field("email address").id == "f2"
    assert form.field("year").id == "f4"
    assert form.field("nothing like it") is None
    assert form.submit_button().label == "Join"          # the last one: "Save draft" comes first
    assert form.button("save draft").id == "b1"
    assert form.site == "society.example.org"
    assert Form("t", "", [], [Button("b1", "Show more")]).submit_button() is None


# ---------------------------------------------------------------- "fill in this form"
def test_fill_form_fills_saved_details_and_shows_the_card(ex, router, plat, page):
    out = fill_form(ex, router)
    assert out.status == NEEDS_CONFIRMATION and "filled in 4 fields" in out.message
    assert page.field("f1").value == "Sam Rivers"
    assert page.field("f3").value == "100274417"
    assert page.field("f4").value == "3"                  # a dropdown: your saved answer is one of its choices
    assert not page.field("f6").checked                    # marketing: unticked
    assert not page.field("f7").checked                    # consent: never ticked for you
    assert not any(c[0] == "form_press" for c in plat.calls)
    assert ("review_open", None) in ex.events


def test_a_saved_answer_that_isnt_a_choice_is_left_for_you(ex, router, page):
    page.field("f4").options = ["First year", "Second year"]
    out = fill_form(ex, router)
    assert page.field("f4").value == "" and "couldn't fill Year of study" in out.message


def test_the_card_shows_every_field_masked_with_its_source(ex, router, page):
    fill_form(ex, router)
    card = ex.actions.forms.card()
    rows = {r["label"]: r for r in card["rows"]}
    assert card["site"] == "society.example.org" and card["submit"] == "Join"
    assert rows["Full name"]["value"] == "S••••••" and rows["Full name"]["source"] == "saved"
    assert rows["Email address"]["value"] == "s•••@uni.example.ac.uk"
    assert rows["Password"]["value"] == "" and "password" in rows["Password"]["flag"].lower()
    assert not rows["Password"]["editable"]
    boxes = {b["label"]: b for b in card["boxes"]}
    assert boxes["I agree to the terms and conditions"]["flag"] == "You need to tick this"
    assert boxes["Send me marketing emails and offers"]["flag"] == "Left unticked"
    assert card["image"]                                    # a picture of the filled form
    assert "Sam Rivers" not in json.dumps(card) and "100274417" not in json.dumps(card)


def test_required_fields_left_empty_block_confirm(ex, router, page, clock):
    fill_form(ex, router)
    card = ex.actions.forms.card()
    assert card["missing"] == ["I agree to the terms and conditions"]
    assert next(r for r in card["rows"] if r["id"] == "f4")["value"] == "3"     # a choice isn't masked
    ok, data, out = confirm(ex, clock)
    assert not ok and data["message"].startswith("Fill in") and out is None
    assert page.pressed == []


def test_nothing_saved_says_where_to_add_details(ex, router, page):
    ex.actions.forms._vault = lambda: {"fields": {}, "custom": []}
    out = fill_form(ex, router)
    assert out.status == FAILED and "Settings → Personal details" in out.message


def test_no_browser_or_no_form(ex, router, plat):
    out = fill_form(ex, router)
    assert out.status == FAILED and "Chrome or Edge" in out.message
    plat.add_window("Mozilla Firefox", "C:\\Firefox\\firefox.exe", "Firefox", plat.where[101])
    assert "Firefox" in fill_form(ex, router).message


# ---------------------------------------------------------------- the card: edit, confirm, cancel
def ready(ex, router, page):
    """A filled form with the year chosen and the terms ticked on the card."""
    page.field("f4").options = ["1", "2", "3", "4"]
    fill_form(ex, router)
    card = ex.actions.forms.card()
    ok, card2, _ = ex.review("apply", {"id": card["id"], "version": card["version"], "ticks": {"f7": True}})
    assert ok and card2["version"] == card["version"] + 1
    return card2


def test_your_tick_on_the_card_ticks_consent_and_reshows_it(ex, router, page):
    card = ready(ex, router, page)
    assert page.field("f7").checked and card["missing"] == []
    assert next(b for b in card["boxes"] if b["id"] == "f7")["flag"] == ""


def test_edits_on_the_card_go_into_the_page_as_yours(ex, router, page):
    card = ready(ex, router, page)
    ok, card2, _ = ex.review("apply", {"id": card["id"], "version": card["version"], "edits": {"f1": "Samuel Rivers"}})
    assert ok and page.field("f1").value == "Samuel Rivers"
    assert next(r for r in card2["rows"] if r["id"] == "f1")["source"] == "you"


def test_confirm_is_refused_in_the_first_second(ex, router, page, clock):
    card = ready(ex, router, page)
    ok, data, _ = ex.review("confirm", {"id": card["id"], "version": card["version"]})
    assert not ok and "second" in data["message"] and page.pressed == []


def test_an_old_card_version_cant_be_confirmed(ex, router, page, clock):
    card = ready(ex, router, page)
    clock.t += 2
    ok, data, _ = ex.review("confirm", {"id": card["id"], "version": card["version"] - 1})
    assert not ok and "out of date" in data["message"] and page.pressed == []


def test_confirm_submits_saves_a_receipt_and_logs_the_masked_card(ex, router, page, clock, isolated_app_data):
    ready(ex, router, page)
    ok, data, out = confirm(ex, clock)
    assert ok and data["done"] and out.status == DONE and out.verified
    assert out.message == "Submitted. Receipt saved."
    assert page.pressed == ["b2"]
    receipts = list((isolated_app_data / "receipts").glob("*.jpg"))
    assert len(receipts) == 1 and "society.example.org" in receipts[0].name
    log = (isolated_app_data / "confirmations.jsonl").read_text(encoding="utf-8")
    entry = json.loads(log.splitlines()[-1])
    assert entry["result"] == DONE and entry["submit"] == "Join"
    assert "Sam Rivers" not in log and "100274417" not in log
    assert ex.actions.forms.pending is None


def test_if_the_page_changes_after_the_card_you_see_it_again(ex, router, page, clock):
    card = ready(ex, router, page)
    page.field("f3").value = "999"                       # someone typed in the page meanwhile
    clock.t += 2
    ok, data, out = ex.review("confirm", {"id": card["id"], "version": card["version"]})
    assert ok and data["changed"] and data["card"]["version"] == card["version"] + 1
    assert "changed" in data["card"]["warnings"][0]
    assert page.pressed == [] and out is None


def test_the_site_rejecting_a_field_is_reported(ex, router, page, clock):
    page.on_submit = "invalid"
    ready(ex, router, page)
    _, _, out = confirm(ex, clock)
    assert out.status == FAILED and "Email address" in out.message


def test_a_captcha_after_submit_hands_over(ex, router, page, clock):
    page.on_submit = "captcha"
    ready(ex, router, page)
    _, _, out = confirm(ex, clock)
    assert out.status == NEEDS_ATTENTION and "person" in out.message


def test_a_page_that_doesnt_react_is_reported(ex, router, page, clock):
    page.on_submit = "nothing"
    ready(ex, router, page)
    _, _, out = confirm(ex, clock)
    assert out.status == NEEDS_ATTENTION and "didn't change" in out.message


def test_money_over_the_limit_needs_a_hold(ex, router, page, clock):
    page.field("f4").options = ["1", "2", "3", "4"]
    fill_form(ex, router)
    forms = ex.actions.forms
    forms.show_card(total="£64.99")
    card = forms.card()
    ok, card, _ = ex.review("apply", {"id": card["id"], "version": card["version"], "ticks": {"f7": True}})
    assert card["hold"] and card["total"] == "£64.99"
    ok, data, _ = confirm(ex, clock)
    assert not ok and "Hold" in data["message"]
    ok, data, out = confirm(ex, clock, held=True)
    assert ok and out.status == DONE


def test_cancel_closes_the_card_and_sends_nothing(ex, router, page):
    fill_form(ex, router)
    card = ex.actions.forms.card()
    ok, _, out = ex.review("cancel", {"id": card["id"]})
    assert ok and "Nothing was sent" in out.message
    assert ex.actions.forms.pending is None and page.pressed == []
    assert ("review_closed", None) in ex.events


def test_reveal_shows_one_value_but_never_a_password(ex, router, page):
    fill_form(ex, router)
    card = ex.actions.forms.card()
    ok, data, _ = ex.review("reveal", {"id": card["id"], "field": "f1"})
    assert ok and data["value"] == "Sam Rivers"
    ok, _, _ = ex.review("reveal", {"id": card["id"], "field": "f5"})
    assert not ok


# ---------------------------------------------------------------- the gate
def test_submit_without_a_card_click_is_refused(ex, router, page):
    fill_form(ex, router)
    card = ex.actions.forms.pending
    args = {"window": page.window.hwnd, "url": page.form.url, "button": card.button, "card": card.id,
            "version": card.version, "snapshot": card.snapshot}
    out = ex.run_tool("browser.submit", args)
    assert out.status == REFUSED and page.pressed == []
    token = ex.gate.issue("browser.submit", {**args, "button": "b1"})     # a token for something else
    assert ex.run_tool("browser.submit", args, token).status == REFUSED and page.pressed == []


def test_enter_and_clicks_in_the_page_wait_for_the_card(ex, router, page, plat):
    fill_form(ex, router)
    plat.focus(page.window)
    assert ex.run_tool("input.hotkey", {"keys": ["enter"]}).status == REFUSED
    assert ex.run_tool("input.click", {}).status == REFUSED
    assert ex.run_tool("input.hotkey", {"keys": ["tab"]}).ok
    assert not any(c[0] in ("keys", "click") and "enter" in str(c) for c in plat.calls)


# ---------------------------------------------------------------- Claude's form tools
def test_get_form_describes_the_page_as_data_with_values_masked(ex, page):
    page.field("f2").value = "sam.rivers@uni.example.ac.uk"
    from companion.brain.tools import PlanTools
    res = ex._plan_tools().run("browser.get_form", {})
    assert res.outcome.ok and "<page_data" in res.observation
    assert "s•••@uni.example.ac.uk" in res.observation and "sam.rivers@" not in res.observation
    assert "f7 'I agree to the terms and conditions'" in res.observation and "only the user can tick" in res.observation
    assert "b2 'Join' (sends the form)" in res.observation
    assert PlanTools.not_available("browser.get_form") is False


def test_fill_field_puts_saved_details_in_locally(ex, page):
    out = ex.run_tool("browser.fill_field", {"field": "f2", "value": "{{vault:email}}"})
    assert out.ok and page.field("f2").value == "sam.rivers@uni.example.ac.uk"
    assert "sam" not in out.message and "saved email" in out.message
    out = ex.run_tool("browser.fill_field", {"field": "Year of study", "value": "{{vault:Year of study}}"})
    assert out.ok and page.field("f4").value == "3"
    out = ex.run_tool("browser.fill_field", {"field": "f3", "value": "{{vault:passport_number}}"})
    assert out.status == FAILED and "passport number" in out.message


@pytest.mark.parametrize("field,value,words", [
    ("f5", "hunter2", "password manager"),
    ("f7", True, "Only you can tick"),
    ("f6", True, "marketing"),
])
def test_fill_field_refuses_what_isnt_claudes_to_fill(ex, page, field, value, words):
    out = ex.run_tool("browser.fill_field", {"field": field, "value": value})
    assert out.status == REFUSED and words in out.message
    assert page.field(field).value in ("", None) or field != "f5"


def test_card_fields_are_refused_for_payment(ex, plat):
    form = Form("Checkout", "https://shop.example/checkout", [Field("f1", "Card number", required=True)],
                [Button("b1", "Pay now")])
    page = FakeBrowser(plat, form)
    out = ex.run_tool("browser.fill_field", {"field": "f1", "value": "4111111111111111"})
    assert out.status == REFUSED and page.field("f1").value == ""


def test_claude_cant_press_the_submit_button(ex, page):
    out = ex.run_tool("browser.click", {"button": "Join"})
    assert out.status == REFUSED and page.pressed == []


def test_review_card_tool_shows_the_card(ex, page):
    out = ex.run_tool("ui.review_card", {"submit": "Join", "notes": ["I guessed the year"]})
    assert out.ok and ex.actions.forms.card()["notes"] == ["I guessed the year"]


def test_a_new_fill_closes_an_open_card(ex, page):
    ex.run_tool("ui.review_card", {})
    assert ex.actions.forms.pending is not None
    ex.run_tool("browser.fill_field", {"field": "f1", "value": "Sam"})
    assert ex.actions.forms.pending is None and ("review_closed", None) in ex.events


# ---------------------------------------------------------------- router
@pytest.mark.parametrize("said", ["fill in this form", "fill this in", "autofill this", "fill it in for me",
                                  "fill out the form with my details", "complete this form", "put in my details"])
def test_router_fills_forms_locally(router, said):
    r = router.route(said)
    assert r.is_action and r.intent == "fill_form"


@pytest.mark.parametrize("said", ["fill in my password", "fill this form and put year 3", "fill the bath",
                                  "fill in the form and submit it", "fill"])
def test_router_leaves_anything_more_to_claude(router, said):
    r = router.route(said)
    assert not (r.is_action and r.intent == "fill_form")


@pytest.mark.parametrize("value,filled", [("Choose…", False), ("-- Select --", False), ("Please select", False),
                                          ("", False), ("3", True), ("Selection committee", True)])
def test_a_dropdown_on_its_prompt_is_empty(value, filled):
    f = Field("f1", "Year", "select", value=value)
    assert f.filled is filled and f.answer == (value if filled else "")


def test_a_field_already_wrong_before_submit_isnt_blamed_at_once(ex, router, page, clock):
    page.on_submit = "next"
    ready(ex, router, page)
    page.field("f3").invalid = True            # Chromium marks some fields invalid before you send
    card = ex.actions.forms.show_card()
    card = ex.actions.forms.card()
    clock.t += 2
    _, _, out = ex.review("confirm", {"id": card["id"], "version": card["version"]})
    assert out.status == DONE


def test_details_already_in_the_page_are_kept_and_the_card_still_shows(ex, router, page):
    for fid, v in (("f1", "Sam R."), ("f2", "other@example.com"), ("f3", "1"), ("f4", "2")):
        page.field(fid).value = v
    out = fill_form(ex, router)
    assert out.status == NEEDS_CONFIRMATION and "already in" in out.message
    assert page.field("f1").value == "Sam R." and page.field("f2").value == "other@example.com"


def test_another_tab_in_front_keeps_the_card_and_asks_you_to_switch_back(ex, router, page, clock):
    from companion.forms.model import Form as F
    card = ready(ex, router, page)
    form = page.form
    page.form = F("New tab", "https://news.example.com/", [Field("f1", "Search")], [])
    clock.t += 2
    ok, data, _ = ex.review("confirm", {"id": card["id"], "version": card["version"]})
    assert not ok and "Switch back" in data["message"] and page.pressed == []
    assert ex.actions.forms.pending is not None
    page.form = form                                     # back on the form's tab
    ok, data, out = ex.review("confirm", {"id": card["id"], "version": card["version"]})
    assert ok and out.status == DONE and page.pressed == ["b2"]

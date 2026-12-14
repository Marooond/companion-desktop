"""Web forms as the assistant sees them (SPEC Part C §5): fields, what kind of thing each one asks for,
and which saved detail answers it. Pure logic: the platform layer reads and fills the real page."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

KINDS = ("text", "password", "textarea", "select", "checkbox", "radio")

# what a field asks for, from its label (the page's words, lower-cased)
PAYMENT = re.compile(r"\b(card ?(number|no\b|num)|credit card|debit card|cvv|cvc|cv2|security code|expiry|expiration|"
                     r"exp\.? date|valid (thru|until)|sort ?code|account (number|no\b)|iban|bic|swift|name on (the )?card)")
GOV_ID = re.compile(r"\b(passport|national insurance|\bni (number|no)\b|nino|driving licen[cs]e|licen[cs]e number|"
                    r"social security|\bssn\b|tax (id|reference|code)|\butr\b|national id|identity card|"
                    r"\bvisa (number|no)\b|biometric residence|\bbrp\b)")
CONSENT = re.compile(r"\b(i agree|agree to|i accept|accept the|consent|terms( and| &) conditions|terms of (use|service)|"
                     r"privacy (policy|notice)|i declare|declaration|i confirm|confirm that|certify|i have read|"
                     r"i understand)\b")
MARKETING = re.compile(r"\b(marketing|newsletter|offers|promotion|promotional|special deals|news and updates|"
                       r"updates and news|partners|third[- ]part(y|ies)|keep me (informed|updated|posted)|"
                       r"send me (emails|news|updates|offers))\b")
# buttons that send the form somewhere (or move to the next page of it): never pressed without a card
SUBMIT_LIKE = re.compile(r"\b(submit|send|pay|place (my )?order|order now|buy|purchase|book|reserve|confirm|register|"
                         r"sign ?up|join|apply|complete|finish|checkout|check out|continue|next|proceed|save|"
                         r"create (an |my )?account|log ?in|sign ?in|donate|subscribe|enrol|enroll|request|go)\b")
# a dropdown still showing its prompt ("Choose…", "-- Select --") hasn't been answered
PLACEHOLDER_OPTION = re.compile(r"^\W*((please )?(choose|select|pick)\b.*|-+|—+|\.\.\.|…)?\W*$", re.I)
CAPTCHA = re.compile(r"captcha|i'?m not a robot|verify (that )?you('re| are) (a )?human|are you a robot|"
                     r"security check|press and hold", re.I)


@dataclass
class Field:
    id: str                       # "f3": stable for one reading of the form
    label: str
    kind: str = "text"            # one of KINDS
    required: bool = False
    value: str = ""               # text, the chosen option, or the radio option's label
    checked: bool | None = None   # checkboxes and radio options
    options: list[str] = field(default_factory=list)
    group: str = ""               # radio buttons: the question they answer
    invalid: bool = False         # the page says it isn't right yet

    @property
    def category(self) -> str:
        """'password', 'payment', 'gov_id', 'consent', 'marketing' or '' (an ordinary field)."""
        return classify(self.label, self.kind, self.group)

    @property
    def filled(self) -> bool:
        if self.kind in ("checkbox", "radio"):
            return bool(self.checked)
        if self.kind == "select":
            return not PLACEHOLDER_OPTION.fullmatch(self.value.strip())
        return bool(self.value.strip())

    @property
    def answer(self) -> str:
        """The value, or '' when there isn't one yet (a dropdown on its prompt counts as empty)."""
        return self.value if self.filled or self.kind == "password" else ""


@dataclass
class Button:
    id: str
    label: str

    @property
    def submits(self) -> bool:
        return bool(SUBMIT_LIKE.search(self.label.lower()))


@dataclass
class Form:
    title: str
    url: str
    fields: list[Field] = field(default_factory=list)
    buttons: list[Button] = field(default_factory=list)
    captcha: bool = False

    @property
    def site(self) -> str:
        m = re.match(r"https?://(?:www\.)?([^/:?#]+)", self.url or "")
        return m.group(1) if m else ("this page" if not self.url.startswith("file:") else "a file on this PC")

    def field(self, ref: str) -> Field | None:
        """By id ('f3'), or by label when Claude uses the words on the page."""
        ref = (ref or "").strip()
        for f in self.fields:
            if f.id == ref:
                return f
        low = _plain(ref)
        exact = [f for f in self.fields if _plain(f.label) == low]
        if len(exact) == 1:
            return exact[0]
        part = [f for f in self.fields if low and low in _plain(f.label)]
        return part[0] if len(part) == 1 else None

    def button(self, ref: str) -> Button | None:
        ref = (ref or "").strip()
        for b in self.buttons:
            if b.id == ref:
                return b
        low = _plain(ref)
        hits = [b for b in self.buttons if _plain(b.label) == low] or \
               [b for b in self.buttons if low and low in _plain(b.label)]
        return hits[0] if len(hits) == 1 else None

    def submit_button(self) -> Button | None:
        """The button that sends the form: the last submit-like one (pages put 'Save draft' first)."""
        sub = [b for b in self.buttons if b.submits]
        return sub[-1] if sub else None


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", (text or "").lower())).replace(" *", "").strip()


def classify(label: str, kind: str = "text", group: str = "") -> str:
    if kind == "password":
        return "password"
    text = f"{group} {label}".lower()
    if kind in ("checkbox", "radio"):
        if MARKETING.search(text):
            return "marketing"
        if CONSENT.search(text):
            return "consent"
        return ""
    if re.search(r"\bpassword\b|\bpasscode\b|\bpin\b", text):
        return "password"
    if PAYMENT.search(text):
        return "payment"
    if GOV_ID.search(text):
        return "gov_id"
    return ""


# ---------------------------------------------------------------------------- saved details
# vault key -> label patterns (checked against the lower-cased label), most specific first
VAULT_LABELS: list[tuple[str, re.Pattern]] = [
    ("email_alt", re.compile(r"\b(alternative|alternate|secondary|other|personal|backup) e-?mail")),
    ("email", re.compile(r"\be-?mail\b")),
    ("phone", re.compile(r"\b(phone|mobile|telephone|tel|contact number|cell)\b")),
    ("student_id", re.compile(r"\bstudent (id|number|no)\b|\bstudent card\b|\bmatriculation\b")),
    ("date_of_birth", re.compile(r"\b(date of birth|birth ?date|birthday|dob|d\.o\.b)\b")),
    ("address_line2", re.compile(r"\baddress( line)? ?(2|two)\b|\bflat\b|\bapartment\b|\bsuite\b")),
    ("address_line1", re.compile(r"\baddress( line)? ?(1|one)\b|\bstreet( address)?\b|^address\b|\bhome address\b|"
                                 r"\bhouse (number|name)\b|\baddress\b")),
    ("city", re.compile(r"\b(town|city|town or city|town/city|locality)\b")),
    ("postcode", re.compile(r"\b(post ?code|postal code|zip( code)?)\b")),
    ("country", re.compile(r"\bcountry\b")),
    ("preferred_name", re.compile(r"\b(preferred|known as|nickname|what should we call you)\b")),
    ("full_name", re.compile(r"\b(full name|your name|^name\b|name$|applicant name|contact name)\b")),
]
NOT_THE_PERSON = re.compile(r"\b(first|last|middle|given|family|sur|fore|maiden|user ?name|company|business|organi[sz]ation|school|university|card|account|"
                            r"emergency|next of kin|parent|guardian|referee|reference|team|pet|file|event|"
                            r"display|screen|group|society|club|course|street|city|town)\b")
FIRST_NAME = re.compile(r"\b(first|given|fore) ?names?\b")
LAST_NAME = re.compile(r"\b(last|family|sur) ?names?\b|\bsurname\b")


@dataclass
class Match:
    key: str                      # vault key, or a custom detail's label
    value: str
    note: str = ""                # e.g. "first word of your full name"


def match_saved(f: Field, saved: dict[str, str], custom: list[dict] | None = None) -> Match | None:
    """Which saved detail answers this field, if any. Never for passwords, payment or consent boxes."""
    if f.kind in ("password", "checkbox", "radio") or f.category in ("password", "payment", "consent", "marketing"):
        return None
    label = re.sub(r"\s*\*\s*$", "", f.label.strip().lower())
    label = re.sub(r"\s+", " ", label)
    for c in custom or []:                      # the user's own labels win: they chose the words
        if c.get("value") and _plain(c.get("label", "")) and _plain(c["label"]) in _plain(label):
            return Match(c["label"], c["value"])
    full = saved.get("full_name", "").split()
    if FIRST_NAME.search(label) and (saved.get("preferred_name") or full):
        if full:
            return Match("full_name", full[0], "the first word of your full name")
    if LAST_NAME.search(label) and len(full) >= 2:
        return Match("full_name", full[-1], "the last word of your full name")
    for key, pattern in VAULT_LABELS:
        if not pattern.search(label):
            continue
        if key in ("full_name", "preferred_name") and NOT_THE_PERSON.search(label):
            continue
        if key == "email" and re.search(r"\b(confirm|repeat|re-?enter|again)\b", label) and saved.get("email"):
            return Match("email", saved["email"], "repeated, as the form asks")
        if saved.get(key):
            return Match(key, saved[key])
        return None
    return None


def mask(value: str, category: str = "") -> str:
    """How a value shows on the card until you press reveal: enough to recognise, not to read."""
    v = value or ""
    if not v:
        return ""
    if category in ("password", "payment"):
        return "•" * 8
    if "@" in v:
        user, _, domain = v.partition("@")
        return (user[:1] + "•" * 3 + "@" + domain) if user else v
    digits = re.sub(r"\D", "", v)
    if category == "gov_id" or (len(digits) >= 5 and len(digits) >= len(v.replace(" ", "")) * 0.6):
        return "•" * 4 + v[-4:]
    return v[:1] + "•" * min(6, max(3, len(v) - 1))

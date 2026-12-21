"""The card (SPEC Part D, "The card"): one small window beside the orb for anything better read than
heard. Kinds:
- info: a picture, a title, 2–5 sentences, up to 4 facts and a link;
- compare: up to 4 items side by side, each with its picture, facts and link;
- research: Phase 7's ANSWER / CONFIDENCE / BREAKDOWN / PROOF (rules in research/cards.py).

The last 10 cards are kept in memory only, for ◀ ▶. Pictures are made by the core (images.py): a
crop of an element from the last screen.elements, the main picture of the page last read, or a
picture address that appeared in page data, never any other address. Downloads happen in the
background, so the card shows at once and its picture arrives a moment later.
"""

from __future__ import annotations

import base64
import itertools
import re
import threading
from collections import deque
from dataclasses import asdict
from typing import Any, Callable

from ..executor.outcome import Outcome, done, failed
from ..research.cards import CardError, build_card, domain_of
from ..research.proof import Proof, capture_all, is_web_url
from . import images

KINDS = ("info", "compare", "research")
HISTORY = 10
MAX_FACTS = 4
MAX_ITEMS = 4
MAX_BODY = 700
ELEMENT_ID = re.compile(r"^e\d{1,4}$")


def _text(v: Any, limit: int) -> str:
    if v is None or isinstance(v, (dict, list)):
        return ""
    s = " ".join(str(v).split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _body(v: Any) -> str:
    """Card body: a small markdown subset (paragraphs, **bold**, *italic*, "- " lists), drawn safely by
    the window. Line breaks are kept; everything else is plain text."""
    if not isinstance(v, str):
        return ""
    lines = [" ".join(line.split()) for line in v.replace("\r", "").split("\n")]
    out = "\n".join(lines).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out if len(out) <= MAX_BODY else out[: MAX_BODY - 1].rstrip() + "…"


def _facts(v: Any) -> list[dict]:
    """Up to 4 {label, value}: from objects, or from "Label: value" strings."""
    out: list[dict] = []
    for item in v if isinstance(v, list) else []:
        if isinstance(item, dict):
            label, value = _text(item.get("label"), 24), _text(item.get("value"), 80)
        else:
            label, _, value = str(item).partition(":")
            label, value = (_text(label, 24), _text(value, 80)) if value else ("", _text(label, 80))
        if value:
            out.append({"label": label, "value": value})
        if len(out) == MAX_FACTS:
            break
    return out


def _link(v: Any) -> str:
    url = _text(v, 600)
    return url if is_web_url(url) else ""


def copy_text(card: dict) -> str:
    """The card as plain text, for Copy."""
    lines: list[str] = []
    if card["kind"] == "research":
        r = card["research"]
        lines += [r.get("question") or "", r["answer"], f"Confidence: {r['confidence']}"]
        lines += [f"- {p}" for p in r.get("breakdown") or []]
        lines += [f"{s['title']}: {s['url']}" for s in r.get("sources") or []]
    else:
        lines += [card["title"]] + ([card["body"]] if card["body"] else [])
        lines += [f"{f['label']}: {f['value']}" if f["label"] else f["value"] for f in card["facts"]]
        for it in card.get("items") or []:
            lines.append("")
            lines.append(it["title"])
            lines += [f"{f['label']}: {f['value']}" if f["label"] else f["value"] for f in it["facts"]]
            if it["link"]:
                lines.append(it["link"])
        if card["link"]:
            lines.append(card["link"])
    return "\n".join(line for line in lines if line is not None).strip()


class Cards:
    def __init__(self, settings, on_event: Callable[[str, Any], None], open_url: Callable[[str], Outcome],
                 pointer=None, pages=None, platform=None, capture: Callable | None = None,
                 fetch_image: Callable[[str], str] = images.from_url):
        self.settings = settings
        self.on_event = on_event
        self.open_url = open_url
        self.pointer, self.pages, self.p = pointer, pages, platform
        # proofs open in the browser chosen in Settings › Apps (Chrome unless changed)
        self.capture = capture or (lambda sources, on_done: capture_all(
            sources, on_done, prefer=settings.get("apps.browser") or "chrome"))
        self.fetch_image = fetch_image
        self._lock = threading.Lock()
        self._cards: deque[dict] = deque(maxlen=HISTORY)
        self._ids = itertools.count(1)

    # ------------------------------------------------------------------ showing
    def show(self, args: dict) -> Outcome:
        kind = str(args.get("kind") or "info").strip().lower()
        if kind not in KINDS:
            return failed(f"ui.show_card 'kind' should be one of {', '.join(KINDS)}.")
        try:
            if kind == "research":
                return self._show_research(args)
            card, fetches = self._build(kind, args)
        except CardError as exc:
            return failed(f"ui.show_card {exc}.")
        self._add(card)
        for target, url in fetches:
            threading.Thread(target=self._fetch, args=(card["id"], target, url), name="card-image",
                             daemon=True).start()
        return done("The card is showing.", verified=True)

    def show_text(self, text: str, title: str = "") -> Outcome:
        """A reply as an info card (text and both reply modes put answers here)."""
        body = _body(text)
        if not body:
            return failed("Nothing to show.")
        first = re.split(r"(?<=[.!?])\s", body.split("\n", 1)[0], maxsplit=1)[0]
        card = self._blank("info", next(self._ids))
        card["title"] = _text(title, 120) or _text(first, 120)
        card["body"] = body if body != card["title"] else ""
        self._add(card)
        return done("The card is showing.", verified=True)

    def _blank(self, kind: str, card_id: int) -> dict:
        return {"id": card_id, "kind": kind, "title": "", "body": "", "facts": [], "link": "", "site": "",
                "image": "", "image_alt": "", "image_state": "none", "items": [], "research": None}

    def _build(self, kind: str, args: dict) -> tuple[dict, list[tuple[int, str]]]:
        card = self._blank(kind, next(self._ids))
        card["title"] = _text(args.get("title"), 120)
        card["body"] = _body(args.get("body"))
        card["link"] = _link(args.get("link"))
        card["site"] = domain_of(card["link"]) if card["link"] else ""
        fetches: list[tuple[int, str]] = []
        if kind == "info":
            if not card["title"]:
                raise CardError("needs a 'title'")
            card["facts"] = _facts(args.get("facts"))
            self._picture(card, args.get("image"), -1, fetches)
            card["image_alt"] = card["title"]
        else:
            raw = args.get("items")
            if not isinstance(raw, list) or len(raw) < 2:
                raise CardError("'items' should list 2 to 4 things to compare")
            card["title"] = card["title"] or "Comparison"
            for item in raw[:MAX_ITEMS]:
                if not isinstance(item, dict) or not _text(item.get("title"), 90):
                    raise CardError("each compared item needs a 'title'")
                link = _link(item.get("link"))
                it = {"title": _text(item.get("title"), 90), "facts": _facts(item.get("facts")), "link": link,
                      "site": domain_of(link) if link else "", "note": _text(item.get("note"), 140),
                      "image": "", "image_state": "none"}
                card["items"].append(it)
                self._picture(it, item.get("image"), len(card["items"]) - 1, fetches)
        return card, fetches

    def _picture(self, target: dict, spec: Any, index: int, fetches: list) -> None:
        """Fill in `target`'s picture now (a crop) or later (a download). Pictures are optional: one
        that can't be had leaves the card without it, and says why."""
        spec = _text(spec, 600)
        if not spec:
            return
        if ELEMENT_ID.match(spec):
            target["image"] = self._crop(spec)
            target["image_state"] = "done" if target["image"] else "failed"
            return
        url = spec
        if spec == "page":
            facts = getattr(self.pages, "last_facts", None) or {}
            url = str(facts.get("image") or "")
            if not url:
                target["image_state"] = "failed"
                return
        elif not self._seen_image(url):
            target["image_state"] = "failed"          # only pictures that appeared in page data
            return
        target["image_state"] = "loading"
        fetches.append((index, url))

    def _seen_image(self, url: str) -> bool:
        seen = getattr(self.pages, "seen_images", None) or set()
        return is_web_url(url) and url in seen

    def _crop(self, ident: str) -> str:
        snap = getattr(self.pointer, "seen", None)
        el = snap.get(ident) if snap is not None else None
        if el is None or self.p is None or snap.age() > 120:
            return ""
        try:
            return images.from_image(self.p.grab(el.box))
        except Exception:
            return ""

    def _fetch(self, card_id: int, index: int, url: str) -> None:
        try:
            picture, state = self.fetch_image(url), "done"
        except Exception:                      # images.ImageError, or anything else: no picture
            picture, state = "", "failed"
        with self._lock:
            card = self._find(card_id)
            if card is None:
                return
            target = card if index < 0 else card["items"][index]
            target["image"], target["image_state"] = picture, state
        self.on_event("card_image", {"id": card_id, "item": index, "image": picture, "state": state})

    # ------------------------------------------------------------------ research
    def _show_research(self, args: dict) -> Outcome:
        r = build_card(args, self.settings, next(self._ids))
        todo = []
        if self.settings.get("research.proof_screenshots", True):
            for i, s in enumerate(r.sources):
                if s.seen and s.allowed:
                    s.proof = "waiting"
                    todo.append((i, s.url, s.passage))
        card = self._blank("research", r.id)
        card["title"] = r.answer
        card["research"] = asdict(r)
        self._add(card)
        if todo:
            threading.Thread(target=self._proofs, args=(card["id"], todo), name="proofs", daemon=True).start()
        return done("The research card is showing.", verified=True)

    def _proofs(self, card_id: int, todo: list[tuple[int, str, str]]) -> None:
        index = [i for i, _, _ in todo]

        def finished(k: int, proof: Proof) -> None:
            self._set_proof(card_id, index[k], proof)
        self.capture([(url, passage) for _, url, passage in todo], finished)

    def _set_proof(self, card_id: int, i: int, proof: Proof) -> None:
        with self._lock:
            card = self._find(card_id)
            if card is None:
                return                        # that card has gone from the history
            s = card["research"]["sources"][i]
            s["found"], s["partial"], s["error"] = proof.found, proof.partial, proof.error
            s["image"] = ("data:image/jpeg;base64," + base64.b64encode(proof.image).decode()) if proof.image else ""
            s["proof"] = "done" if proof.image else "failed"
            data = {"id": card_id, "index": i, "source": dict(s)}
        self.on_event("card_proof", data)

    # ------------------------------------------------------------------ history
    def _add(self, card: dict) -> None:
        with self._lock:
            self._cards.append(card)
        self.on_event("card_open", card["id"])

    def _find(self, card_id: Any) -> dict | None:
        return next((c for c in self._cards if c["id"] == card_id), None)

    def get(self, card_id: Any = None, step: int = 0) -> dict | None:
        """{card, pos, total}: the card asked for (the newest by default), or the one `step` from it."""
        with self._lock:
            cards = list(self._cards)
            if not cards:
                return None
            pos = len(cards) - 1
            if card_id is not None:
                found = next((k for k, c in enumerate(cards) if c["id"] == card_id), None)
                if found is None:
                    return None
                pos = found
            pos = max(0, min(len(cards) - 1, pos + (step if isinstance(step, int) else 0)))
            return {"card": cards[pos], "pos": pos + 1, "total": len(cards)}

    def latest_id(self) -> int | None:
        with self._lock:
            return self._cards[-1]["id"] if self._cards else None

    # ------------------------------------------------------------------ the card's buttons
    def link_of(self, card_id: Any, item: Any = None, source: Any = None) -> str:
        with self._lock:
            card = self._find(card_id)
            if card is None:
                return ""
            if isinstance(source, int) and card["research"]:
                srcs = card["research"]["sources"]
                return srcs[source]["url"] if 0 <= source < len(srcs) else ""
            if isinstance(item, int):
                return card["items"][item]["link"] if 0 <= item < len(card["items"]) else ""
            return card["link"]

    def open(self, card_id: Any, item: Any = None, source: Any = None) -> Outcome:
        url = self.link_of(card_id, item, source)
        if not url:
            return failed("That card has no link to open.")
        return self.open_url(url)

    def copy(self, card_id: Any) -> Outcome:
        with self._lock:
            card = self._find(card_id)
            text = copy_text(card) if card else ""
        if not text:
            return failed("That card has gone.")
        if self.p is None or not self.p.copy_text(text):
            return failed("Couldn't copy it.")
        return done("Copied.")

    def forget(self) -> None:
        with self._lock:
            self._cards.clear()


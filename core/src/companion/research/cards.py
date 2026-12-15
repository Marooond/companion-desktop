"""The research card (SPEC Part C §7): ANSWER, CONFIDENCE, BREAKDOWN and PROOF in a window of its own.

Claude fills the card with `ui.show_card`; this file checks it against what actually happened and
against your research settings before it's shown, so the card is honest even when the plan isn't:
- a source Claude didn't open in this search is marked unchecked and gets no screenshot;
- a source of a kind your settings don't accept (community, say) is flagged;
- "high" confidence needs at least `research.min_sources` checked sources on different sites, and
  with none at all the confidence is "low", whatever Claude said.
Proof screenshots are taken in the background and arrive on the card as they finish.
"""

from __future__ import annotations

import base64
import itertools
import threading
from dataclasses import asdict, dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

from ..executor.outcome import Outcome, done, failed
from .proof import Proof, capture_all, is_web_url

TYPES = ("official", "reference", "community")
CONFIDENCE = ("high", "medium", "low")
STRICTNESS = {"official": ("official",), "official+reference": ("official", "reference"),
              "community": TYPES}
STRICTNESS_WORDS = {"official": "official sources only", "official+reference": "official and reference sources only"}
MAX_SOURCES = 4
MAX_BREAKDOWN = 6


class CardError(ValueError):
    pass


@dataclass
class Source:
    url: str
    title: str
    type: str
    passage: str
    domain: str
    seen: bool                       # opened during this search (or cited from it)
    allowed: bool                    # a kind of source your settings accept
    proof: str = "off"               # off | waiting | done | failed
    found: bool = False              # the passage is on the page (highlighted in the image)
    partial: bool = False
    image: str = ""                  # data: URL of the JPEG
    error: str = ""


@dataclass
class Card:
    id: int
    question: str
    answer: str
    confidence: str
    why: str
    breakdown: list[str]
    conflicts: str
    sources: list[Source]
    notes: list[str] = field(default_factory=list)


def _text(v: Any, limit: int, what: str, required: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, (str, int, float)):
        raise CardError(f"'{what}' should be text")
    s = " ".join(str(v).split())
    if required and not s:
        raise CardError(f"needs '{what}'")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def build_card(args: dict, settings, card_id: int) -> Card:
    """Claude's ui.show_card arguments -> a checked card. Raises CardError on unusable input."""
    if str(args.get("kind") or "research").lower() != "research":
        raise CardError("only research cards can be shown")
    answer = _text(args.get("answer"), 300, "answer", required=True)
    confidence = str(args.get("confidence") or "").strip().lower()
    if confidence not in CONFIDENCE:
        raise CardError("'confidence' should be high, medium or low")
    raw_points = args.get("breakdown") or []
    if not isinstance(raw_points, list):
        raise CardError("'breakdown' should be a list of short lines")
    points = [p for p in (_text(x, 300, "breakdown") for x in raw_points[:MAX_BREAKDOWN]) if p]
    raw_sources = args.get("sources") or []
    if not isinstance(raw_sources, list):
        raise CardError("'sources' should be a list")

    accepted = STRICTNESS.get(settings.get("research.strictness") or "official+reference", STRICTNESS["community"])
    sources: list[Source] = []
    for item in raw_sources:
        if not isinstance(item, dict):
            continue
        url = _text(item.get("url"), 600, "url")
        if not is_web_url(url) or any(s.url == url for s in sources):
            continue
        kind = str(item.get("type") or "reference").strip().lower()
        kind = kind if kind in TYPES else "reference"
        sources.append(Source(url=url, title=_text(item.get("title"), 150, "title") or domain_of(url),
                              type=kind, passage=_text(item.get("passage"), 400, "passage"), domain=domain_of(url),
                              seen=item.get("seen") is True, allowed=kind in accepted))
        if len(sources) == MAX_SOURCES:
            break

    notes: list[str] = []
    unseen = [s for s in sources if not s.seen]
    if unseen:
        n = len(unseen)
        notes.append(f"{n} source{'s' if n > 1 else ''} {'weren’t' if n > 1 else 'wasn’t'} opened in this "
                     f"search, so {'they’re' if n > 1 else 'it’s'} unchecked.")
    refused = [s for s in sources if not s.allowed]
    if refused:
        strict = settings.get("research.strictness") or "official+reference"
        notes.append(f"Includes {len(refused)} {refused[0].type} source{'s' if len(refused) > 1 else ''}; "
                     f"your research settings ask for {STRICTNESS_WORDS.get(strict, 'other sources')}.")
    checked_sites = {s.domain for s in sources if s.seen and s.allowed}
    need = max(1, int(settings.get("research.min_sources") or 2))
    if not checked_sites and confidence != "low":
        confidence = "low"
        notes.append("Confidence lowered: no checked source supports it.")
    elif confidence == "high" and len(checked_sites) < need:
        confidence = "medium"
        notes.append(f"Confidence lowered: high needs {need} independent checked sources, and there "
                     f"{'is' if len(checked_sites) == 1 else 'are'} {len(checked_sites)}.")

    return Card(id=card_id, question=_text(args.get("question"), 200, "question"), answer=answer,
                confidence=confidence, why=_text(args.get("why"), 120, "why"), breakdown=points,
                conflicts=_text(args.get("conflicts"), 400, "conflicts"), sources=sources, notes=notes)


class ResearchCards:
    """The card on show (one at a time) and its proof screenshots."""

    def __init__(self, settings, on_event: Callable[[str, Any], None], open_url: Callable[[str], Outcome],
                 capture: Callable | None = None):
        self.settings = settings
        self.on_event = on_event
        self.open_url = open_url
        # proofs open in the browser chosen in Settings › Apps (Chrome unless changed)
        self.capture = capture or (lambda sources, on_done: capture_all(
            sources, on_done, prefer=settings.get("apps.browser") or "chrome"))
        self._lock = threading.Lock()
        self._card: Card | None = None
        self._ids = itertools.count(1)

    def show(self, args: dict) -> Outcome:
        try:
            card = build_card(args, self.settings, next(self._ids))
        except CardError as exc:
            return failed(f"ui.show_card {exc}.")
        todo = []
        if self.settings.get("research.proof_screenshots", True):
            for i, s in enumerate(card.sources):
                if s.seen and s.allowed:
                    s.proof = "waiting"
                    todo.append((i, s.url, s.passage))
        with self._lock:
            self._card = card
        self.on_event("research_open", card.id)
        if todo:
            threading.Thread(target=self._proofs, args=(card.id, todo), name="proofs", daemon=True).start()
        return done("The research card is showing.", verified=True)

    def _proofs(self, card_id: int, todo: list[tuple[int, str, str]]) -> None:
        index = [i for i, _, _ in todo]

        def finished(k: int, proof: Proof) -> None:
            self._set_proof(card_id, index[k], proof)
        self.capture([(url, passage) for _, url, passage in todo], finished)

    def _set_proof(self, card_id: int, i: int, proof: Proof) -> None:
        with self._lock:
            card = self._card
            if card is None or card.id != card_id:
                return                        # that card has gone
            s = card.sources[i]
            s.found, s.partial, s.error = proof.found, proof.partial, proof.error
            s.image = ("data:image/jpeg;base64," + base64.b64encode(proof.image).decode()) if proof.image else ""
            s.proof = "done" if proof.image else "failed"
            data = {"card": card_id, "index": i, "source": asdict(s)}
        self.on_event("research_proof", data)

    def get(self) -> dict | None:
        with self._lock:
            return asdict(self._card) if self._card else None

    def open_source(self, card_id: int, index: int) -> Outcome:
        with self._lock:
            card = self._card
            if card is None or card.id != card_id or not 0 <= index < len(card.sources):
                return failed("That card has closed.")
            url = card.sources[index].url
        return self.open_url(url)

    def close(self, card_id: int | None = None) -> None:
        with self._lock:
            if self._card is not None and (card_id is None or self._card.id == card_id):
                self._card = None

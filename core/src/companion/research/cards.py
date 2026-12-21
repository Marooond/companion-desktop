"""The research card's rules (SPEC Part C §7): ANSWER, CONFIDENCE, BREAKDOWN and PROOF. It shows in the
card window (card/cards.py, kind "research").

Claude fills the card with `ui.show_card`; this file checks it against what actually happened and
against your research settings before it's shown, so the card is honest even when the plan isn't:
- a source Claude didn't open in this search is marked unchecked and gets no screenshot;
- a source of a kind your settings don't accept (community, say) is flagged;
- "high" confidence needs at least `research.min_sources` checked sources on different sites, and
  with none at all the confidence is "low", whatever Claude said.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from .proof import is_web_url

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

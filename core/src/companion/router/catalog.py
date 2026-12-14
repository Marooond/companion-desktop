"""What the router can match names against: installed apps, known sites, saved layouts, monitors."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .aliases import NAME_ALIASES, SITES, Site


@dataclass(frozen=True)
class AppEntry:
    name: str                 # display name from the Start menu, e.g. "Visual Studio Code"
    app_id: str = ""          # AppsFolder id used to launch it
    exe: str = ""             # full exe path if known (desktop apps)

    @property
    def key(self) -> str:
        return self.name.lower()


@dataclass(frozen=True)
class Target:
    kind: str                 # "app" | "site" | "url"
    key: str                  # canonical lower-case key
    score: float
    app: AppEntry | None = None
    site: Site | None = None
    url: str = ""


@dataclass
class Catalog:
    apps: dict[str, AppEntry] = field(default_factory=dict)       # key -> entry
    sites: dict[str, Site] = field(default_factory=lambda: dict(SITES))
    layouts: set[str] = field(default_factory=set)
    monitor_aliases: set[str] = field(default_factory=set)
    user_aliases: dict[str, str] = field(default_factory=dict)    # from settings.router.*_aliases

    @classmethod
    def from_apps(cls, apps: list[AppEntry], **kw) -> "Catalog":
        return cls(apps={a.key: a for a in apps}, **kw)


_FILLER = re.compile(r"^(the|my|a|an)\s+|\s+(app|application|program|window|windows)$")
_URL = re.compile(r"^(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?$")


def clean_name(slot: str) -> str:
    s = slot.strip().lower()
    prev = None
    while prev != s:
        prev = s
        s = _FILLER.sub("", s).strip()
    return s


def name_score(query: str, candidate: str) -> float:
    """0..1 similarity between a spoken name and a known name."""
    if query == candidate:
        return 1.0
    s1 = fuzz.ratio(query, candidate) / 100
    s2 = fuzz.ratio(query.replace(" ", ""), candidate.replace(" ", "")) / 100
    s3 = 0.0
    q_tokens, c_tokens = query.split(), candidate.split()
    n = len(q_tokens)
    if len(query) >= 3 and n < len(c_tokens):
        for i in range(len(c_tokens) - n + 1):
            if c_tokens[i:i + n] == q_tokens:
                # whole-word part of the name ("chrome" in "google chrome"): strong but below exact
                s3 = 0.85 + 0.14 * (len(query) / len(candidate))
                break
    return max(s1, s2, s3)


def resolve_target(slot: str, catalog: Catalog, prefer: str = "app") -> list[Target]:
    """Rank apps and sites that the spoken slot could mean. Best first."""
    raw = slot.strip().lower()
    wants_site = any(w in raw for w in ("website", " site", " web", "in the browser", "in my browser", "online"))
    name = clean_name(re.sub(r"\b(website|web site|site|in the browser|in my browser|online|on the web)\b", "", raw))
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return []

    if _URL.match(name) and "." in name:
        url = name if name.startswith("http") else "https://" + name
        return [Target("url", name, 1.0, url=url)]

    alias = catalog.user_aliases.get(name) or NAME_ALIASES.get(name)
    query = alias or name

    out: list[Target] = []
    for key, app in catalog.apps.items():
        sc = name_score(query, key)
        if sc >= 0.6:
            out.append(Target("app", key, sc, app=app))
    for key, site in catalog.sites.items():
        sc = name_score(query, key)
        if sc >= 0.6:
            out.append(Target("site", key, sc, site=site))

    if wants_site or prefer == "site":
        bias = {"site": 0.001, "app": 0.0}
    else:
        bias = {"app": 0.001, "site": 0.0}
    out.sort(key=lambda t: t.score + bias[t.kind], reverse=True)
    return out


def resolve_simple(slot: str, names: set[str] | list[str]) -> list[tuple[str, float]]:
    name = clean_name(slot)
    ranked = sorted(((n, name_score(name, n.lower())) for n in names), key=lambda x: x[1], reverse=True)
    return [r for r in ranked if r[1] >= 0.6]

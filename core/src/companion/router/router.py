"""Fast-path router (SPEC Part B): turns a transcript into a known intent, or hands it to Claude.

No network, no tokens. Anything ambiguous, conditional, a question, or below the confidence
threshold becomes a "handoff" with a reason.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Callable

from .aliases import COLOURS, NAME_ALIASES
from .catalog import Catalog, Target, clean_name, resolve_simple, resolve_target
from .text import normalise, parse_duration, parse_percent

ACTION = "action"
HANDOFF = "handoff"

# Words in a free-text slot that mean "there's more to this than a simple command".
CONDITION_PATTERNS = re.compile(
    r"\b(and then|then|unless|otherwise|but only|after that|and also|as well as)\b"
)
# Clearly sensitive requests always go to Claude (and later a Review card), never the fast path.
SENSITIVE_START = re.compile(
    r"^(delete|remove|erase|wipe|uninstall|install|format|send|email|message|text|reply|forward|"
    r"pay|buy|order|purchase|checkout|book|submit|sign up|register|transfer|share|rename|fill)\b"
)
SENSITIVE_ANYWHERE = re.compile(r"\b(password|passwords|card number|payment|checkout|bank details)\b")


@dataclass
class RouteResult:
    kind: str                      # "action" | "handoff"
    intent: str | None = None
    slots: dict = field(default_factory=dict)
    confidence: float = 0.0
    reason: str = ""
    text: str = ""
    normalised: str = ""

    @property
    def is_action(self) -> bool:
        return self.kind == ACTION

    def to_dict(self) -> dict:
        d = asdict(self)
        for k, v in list(d["slots"].items()):
            if not isinstance(v, (str, int, float, bool, type(None), list, dict)):
                d["slots"][k] = str(v)
        return d


def _act(intent: str, confidence: float = 1.0, **slots) -> RouteResult:
    return RouteResult(ACTION, intent, slots, confidence)


def _handoff(reason: str, intent: str | None = None, confidence: float = 0.0, **slots) -> RouteResult:
    return RouteResult(HANDOFF, intent, slots, confidence, reason)


def _fm(pattern: str, text: str) -> re.Match | None:
    return re.fullmatch(pattern, text)


THIS = r"(?:this|it|that|this window|the window|this app|current window)"
MONITOR_WORDS = r"(?:monitor|screen|display)"


class Router:
    def __init__(self, catalog: Catalog | None = None, threshold: float = 0.85):
        self.catalog = catalog or Catalog()
        self.threshold = threshold
        self._matchers: list[Callable[[str], RouteResult | None]] = [
            self._undo, self._media, self._timer, self._screenshot, self._system, self._persona,
            self._snap, self._move, self._close, self._layout, self._play, self._search, self._open,
        ]

    # ------------------------------------------------------------------ public
    def route(self, text: str) -> RouteResult:
        clean, is_question = normalise(text)
        result = self._route_clean(clean, is_question)
        result.text, result.normalised = text, clean
        if result.kind == ACTION and result.confidence < self.threshold:
            result.kind = HANDOFF
            result.reason = result.reason or f"low confidence ({result.confidence:.2f})"
        return result

    def _route_clean(self, t: str, is_question: bool) -> RouteResult:
        if not t:
            return _handoff("empty")
        if is_question:
            return _handoff("question")
        if SENSITIVE_START.search(t) or SENSITIVE_ANYWHERE.search(t):
            # "send this to my other screen" is a window move, not a message
            moved = self._move(t) if t.startswith("send ") and not SENSITIVE_ANYWHERE.search(t) else None
            if moved is not None and moved.kind == ACTION:
                return moved
            return _handoff("sensitive request")
        for matcher in self._matchers:
            r = matcher(t)
            if r is not None:
                return r
        return _handoff("no matching command")

    # ------------------------------------------------------------------ helpers
    def _pick(self, targets: list[Target], what: str) -> RouteResult | Target:
        if not targets:
            return _handoff(f"unknown {what}")
        best = targets[0]
        rivals = [t for t in targets[1:] if t.key != best.key and best.score - t.score < 0.03
                  and t.score >= self.threshold]
        if rivals:
            names = ", ".join(sorted({best.key} | {r.key for r in rivals}))
            return _handoff(f"ambiguous {what}: {names}", confidence=best.score)
        return best

    @staticmethod
    def _has_conditions(*slots: str) -> bool:
        return any(s and CONDITION_PATTERNS.search(s) for s in slots)

    # ------------------------------------------------------------------ intents
    def _undo(self, t: str):
        if _fm(r"(undo|reverse|take back|cancel)( (that|it|this|the last (thing|action|one|command)|"
               r"what you (just )?did))?|take (that|it) back", t):
            return _act("undo")
        return None

    def _media(self, t: str):
        if _fm(r"(pause|stop)( (the )?(music|song|video|playback|audio|track|it|this|that))?", t):
            return _act("media", action="pause")
        if _fm(r"(resume|unpause|continue|play)( (the )?(music|song|video|playback|audio|it|this))?"
               r"( again)?", t):
            return _act("media", action="play")
        if _fm(r"(next|skip)( (this|the))?( (song|track|video|one))?|play (the )?next (song|track|video|one)", t):
            return _act("media", action="next")
        if _fm(r"(previous|last|go back)( (a|one))?( (song|track|video|one))?|"
               r"play (the )?(previous|last) (song|track|video|one)", t):
            if t in ("last", "go back"):
                return None
            return _act("media", action="previous")
        if _fm(r"mute( (the )?(sound|audio|volume|pc|computer|laptop|it|this))?|be quiet|shut up|silence", t):
            return _act("media", action="mute")
        if _fm(r"unmute( (the )?(sound|audio|volume|pc|computer|laptop|it|this))?", t):
            return _act("media", action="unmute")

        m = (_fm(r"(turn |crank )?(it|the volume|the sound|the music|volume|sound) (?P<dir>up|down)"
                 r"( (by )?(?P<n>.+))?", t)
             or _fm(r"(turn|crank) (?P<dir>up|down) (it|the volume|the sound|the music|volume)"
                    r"( (by )?(?P<n>.+))?", t))
        if m:
            step = parse_percent(m["n"]) if m["n"] else 10
            if step is None:
                return _handoff("unclear volume step")
            return _act("media", action="volume_step", delta=step if m["dir"] == "up" else -step)
        m = _fm(r"(make it |a bit |a little )?(?P<dir>louder|quieter|softer)( please)?", t)
        if m:
            return _act("media", action="volume_step", delta=10 if m["dir"] == "louder" else -10)
        m = _fm(r"(increase|raise|lower|decrease|reduce) (the )?volume( (by )?(?P<n>.+))?", t)
        if m:
            step = parse_percent(m["n"]) if m["n"] else 10
            if step is None:
                return _handoff("unclear volume step")
            up = t.startswith(("increase", "raise"))
            return _act("media", action="volume_step", delta=step if up else -step)
        m = _fm(r"(set |turn |put )?(the )?(volume|sound)( (to|at))? (?P<n>.+)", t) or \
            _fm(r"(?P<n>.+?) volume", t)
        if m:
            words = {"max": 100, "maximum": 100, "full": 100, "half": 50, "zero": 0, "min": 0, "minimum": 0}
            level = words.get(m["n"].strip()) if m["n"].strip() in words else parse_percent(m["n"])
            if level is None:
                if t.startswith(("set", "turn", "put", "volume", "sound")):
                    return _handoff("unclear volume level")
                return None
            return _act("media", action="volume_set", level=level)
        return None

    def _timer(self, t: str):
        m = (_fm(r"(set |start )?(a |an )?timer (for |of )?(?P<dur>.+)", t)
             or _fm(r"(set |start )?(a |an )?(?P<dur>.+?) timer", t))
        if m:
            secs = parse_duration(m["dur"])
            if secs is None:
                return _handoff("unclear timer length")
            return _act("timer", seconds=secs, label="Timer")
        m = (_fm(r"remind me (in|after) (?P<dur>.+?)( (to|that|about) (?P<what>.+))?", t)
             or _fm(r"remind me (to|that|about) (?P<what>.+) in (?P<dur>.+?)", t))
        if m:
            secs = parse_duration(m["dur"])
            if secs is None:
                return _handoff("reminder time isn't a simple duration")
            what = (m["what"] or "").strip()
            if self._has_conditions(what):
                return _handoff("extra conditions")
            return _act("timer", seconds=secs, label=what or "Reminder")
        if t.startswith(("remind me", "set a reminder", "set a timer", "timer")):
            return _handoff("reminder needs a date or time")
        return None

    def _screenshot(self, t: str):
        m = _fm(r"(take (a )?|grab (a )?)?screenshot( (of )?(?P<target>.+))?", t)
        if not m:
            return None
        target = (m["target"] or "").strip()
        if not target or _fm(THIS, target) or target in ("this window", "the window", "the app"):
            return _act("screenshot", target="window")
        if target in ("everything", "all screens", "all monitors", "all my screens", "all my monitors",
                      "both screens", "both monitors", "everything on screen"):
            return _act("screenshot", target="all")
        if target in ("my screen", "the screen", "screen", "the whole screen", "whole screen", "this screen",
                      "this monitor", "my whole screen"):
            return _act("screenshot", target="monitor", monitor="current")
        mon = self._monitor_ref(target)
        if mon:
            return _act("screenshot", target="monitor", monitor=mon)
        return _handoff("unclear screenshot target")

    def _system(self, t: str):
        if _fm(r"lock( (my|the|this))?( (pc|computer|screen|laptop|windows|it|device))?", t):
            return _act("system", action="lock")
        m = (_fm(r"(turn |switch )?(the )?(?P<radio>wifi|bluetooth) (?P<state>on|off)", t)
             or _fm(r"(turn|switch) (?P<state>on|off) (the )?(?P<radio>wifi|bluetooth)", t))
        if m:
            return _act("system", action="radio", radio=m["radio"], on=m["state"] == "on")
        m = _fm(r"(?P<verb>enable|disable) (the )?(?P<radio>wifi|bluetooth)", t)
        if m:
            return _act("system", action="radio", radio=m["radio"], on=m["verb"] == "enable")
        m = _fm(r"(set |turn |put )?(the )?(screen )?brightness( (to|at))? (?P<n>.+)", t)
        if m:
            if m["n"] in ("up", "down"):
                return _act("system", action="brightness_step", delta=10 if m["n"] == "up" else -10)
            level = parse_percent(m["n"])
            if level is None:
                return _handoff("unclear brightness level")
            return _act("system", action="brightness_set", level=level)
        m = _fm(r"(turn |make )?(the )?(screen |brightness )?(?P<dir>brighter|dimmer|up the brightness|"
                r"down the brightness)( the screen)?|dim the screen", t)
        if m:
            up = "bright" in t and "dim" not in t and "down" not in t
            return _act("system", action="brightness_step", delta=10 if up else -10)
        return None

    def _persona(self, t: str):
        m = _fm(r"(talk|speak) (a (bit|little) )?(?P<dir>faster|quicker|slower)( please)?", t)
        if m:
            return _act("persona_simple", key="voice.speed", delta=-0.1 if m["dir"] == "slower" else 0.1)
        if _fm(r"slow down( your (voice|speech|talking))?|you're talking too fast", t):
            return _act("persona_simple", key="voice.speed", delta=-0.1)
        m = _fm(r"(be|turn|go|make yourself|change (your )?(orb )?colou?r( to)?|"
                r"set (your )?(orb )?colou?r( to)?|change to) (?P<colour>[a-z ]+?)( please)?", t)
        if m and m["colour"] in COLOURS:
            return _act("persona_simple", key="orb.resting_colour", value=COLOURS[m["colour"]],
                        colour_name=m["colour"])
        return None

    def _snap(self, t: str):
        if _fm(r"split( the)? screen( (these|those|the|my)( last)? two( windows)?)?|split (these|those) two"
               r"( windows)?|(put )?(these|those) two side by side|side by side", t):
            return _act("window_snap", mode="split")
        m = (_fm(rf"snap( {THIS})?( to)?( the)? (?P<side>left|right)( half| side)?", t)
             or _fm(rf"(move|put) {THIS} (to|on) the (?P<side>left|right) (half|side)( of the screen)?", t))
        if m:
            return _act("window_snap", mode=m["side"], window="active")
        m = _fm(r"snap (?P<app>.+?)( to)?( the)? (?P<side>left|right)( half| side)?", t)
        if m:
            picked = self._pick(resolve_target(m["app"], self.catalog), "app")
            if isinstance(picked, RouteResult):
                return picked
            if picked.kind != "app":
                return _handoff("can only snap app windows")
            return _act("window_snap", picked.score, mode=m["side"], window="app", app=picked.app.name)
        return None

    def _monitor_ref(self, phrase: str) -> str | None:
        p = clean_name(re.sub(rf"\s*{MONITOR_WORDS}$", "", phrase.strip()))
        p = re.sub(r"^(my|the)\s+", "", p)
        p = re.sub(rf"^{MONITOR_WORDS}\s+", "", p)  # "monitor 2"
        words = {
            "main": "main", "primary": "main", "left": "left", "right": "right", "other": "other",
            "next": "other", "second": "2", "first": "1", "third": "3", "1": "1", "2": "2", "3": "3",
            "one": "1", "two": "2", "three": "3", "leftmost": "left", "rightmost": "right",
        }
        if p in words:
            return words[p]
        if self.catalog.monitor_aliases:
            hits = resolve_simple(p, self.catalog.monitor_aliases)
            if hits and hits[0][1] >= self.threshold:
                return "alias:" + hits[0][0]
        return None

    def _move(self, t: str):
        m = _fm(rf"(move|send|put|throw|chuck|shift|drag) (?P<what>.+?)( over)? (to|on|onto) (?P<target>.+)", t)
        if not m:
            return None
        target = m["target"].strip()
        mon = self._monitor_ref(target)
        if not mon:
            return _handoff("unknown monitor")
        what = m["what"].strip()
        if _fm(THIS, what):
            return _act("window_move", monitor=mon, window="active")
        picked = self._pick(resolve_target(what, self.catalog), "app")
        if isinstance(picked, RouteResult):
            return picked
        if picked.kind != "app":
            return _handoff("can only move app windows")
        return _act("window_move", picked.score, monitor=mon, window="app", app=picked.app.name)

    def _close(self, t: str):
        m = _fm(r"close (?P<what>.+?)", t) or _fm(r"(quit|exit|shut) (?P<what>.+?)( down)?", t)
        if not m:
            return None
        what = m["what"].strip()
        if re.search(r"\b(all|everything|every)\b", what):
            return _handoff("bulk close")
        if re.search(r"\btabs?\b", what):
            return _handoff("tab handling")
        if _fm(THIS, what):
            return _act("close", window="active")
        picked = self._pick(resolve_target(what, self.catalog), "app")
        if isinstance(picked, RouteResult):
            return picked
        if picked.kind != "app":
            return _handoff("can only close apps")
        return _act("close", picked.score, window="app", app=picked.app.name)

    def _layout(self, t: str):
        m = (_fm(r"(save|remember|store) (this|the current|my current|current)( window)? "
                 r"(layout|setup|arrangement) as (?P<name>.+)", t)
             or _fm(r"(save|remember) (this )?(layout|setup) as (?P<name>.+)", t))
        if m:
            name = re.sub(r"\s+(mode|layout|setup)$", "", m["name"].strip())
            return _act("layout", action="save", name=name)

        m = (_fm(r"(load |open |switch to |go to |start |use |restore |enter |activate )?(my |the )?"
                 r"(?P<name>.+?) (mode|layout|setup)", t)
             or _fm(r"(load|switch to|restore|activate|use) (my |the )?(?P<name>.+?)", t))
        if not m:
            return None
        name = m["name"].strip()
        hits = resolve_simple(name, self.catalog.layouts)
        if hits and hits[0][1] >= self.threshold:
            return _act("layout", hits[0][1], action="restore", name=hits[0][0])
        if re.search(r"\b(mode|layout|setup)$", t):
            return _handoff(f"no saved layout called '{name}'", intent="layout", name=name)
        return None

    def _platform(self, phrase: str) -> tuple[str | None, float]:
        p = clean_name(phrase)
        p = NAME_ALIASES.get(p, p)
        hits = resolve_simple(p, ["youtube", "spotify"])
        return (hits[0][0], hits[0][1]) if hits else (None, 0.0)

    def _play(self, t: str):
        m = _fm(r"play (?P<q>.+) on (?P<platform>[a-z ]+)", t)
        if not m:
            m = _fm(r"(open|go to|launch|start|load|pull up|put on|bring up) (?P<platform>.+?) and "
                    r"(then )?play (?P<q>.+)", t)
        if m:
            platform, score = self._platform(m["platform"])
            if platform is None:
                return _handoff("unknown place to play from")
            q = m["q"].strip()
            if self._has_conditions(q):
                return _handoff("extra conditions")
            return _act(f"play_{platform}", score, query=q)

        m = _fm(r"play (?P<q>.+)", t)
        if m:
            q = m["q"].strip()
            if self._has_conditions(q):
                return _handoff("extra conditions")
            # no platform named: default music app (settings.apps.music) - decided by the executor
            return _act("play_default", 0.9, query=q)
        return None

    def _search(self, t: str):
        m = _fm(r"(search|google|look up|search up|search for|search the web for|search google for|"
                r"google search) (?P<q>.+)", t)
        if not m:
            return None
        q = re.sub(r"^for\s+", "", m["q"].strip())
        if re.search(r"\b(on|in) (youtube|you tube|spotify|amazon|reddit|my files|my computer|this page|"
                     r"this|files|outlook|gmail)\b$", q) or re.match(r"^(youtube|spotify|amazon) for\b", q):
            return _handoff("search somewhere other than the web")
        if self._has_conditions(q):
            return _handoff("extra conditions")
        return _act("quick_search", query=q)

    def _open(self, t: str):
        m = _fm(r"(open( up)?|launch|start( up)?|run|fire up|load( up)?|bring up|pull up|show( me)?|"
                r"switch to|go to|goto|visit|navigate to|take me to|get me|focus( on)?) (?P<target>.+)", t)
        if not m:
            return None
        target = m["target"].strip()
        if re.search(r"\band\b", target) and not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}\S*", target):
            return _handoff("more than one thing to open")
        site_verbs = ("go to", "goto", "visit", "navigate to", "take me to")
        prefer = "site" if t.startswith(site_verbs) else "app"
        picked = self._pick(resolve_target(target, self.catalog, prefer=prefer), "app or site")
        if isinstance(picked, RouteResult):
            return picked
        if picked.kind == "app":
            return _act("open_app", picked.score, app=picked.app.name)
        if picked.kind == "url":
            return _act("open_site", picked.score, url=picked.url, site=picked.key, title_hint="")
        return _act("open_site", picked.score, url=picked.site.url, site=picked.key,
                    title_hint=picked.site.title_hint)

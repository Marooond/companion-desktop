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
from .text import normalise, parse_duration, parse_number, parse_percent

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
# "fill in this form (with my details)": saved details only. Anything more ("…and put year 3") is Claude's.
FILL_FORM = re.compile(
    r"(auto ?fill|fill( in| out)?|complete)( (this|the|that|it)( (web ?)?(form|page|application|sign ?up( form)?))?"
    r"|( (web ?)?(form|page|application)))?( in| out)?( for me)?"
    r"( (with|using) (all )?(my )?(saved |usual )?(details|info|information|data))?( for me)?"
    r"|(fill|put) in my (saved |usual )?(details|info|information)( (here|on this (form|page)))?( for me)?"
)
FILL_OBJECT = re.compile(r"^auto ?fill|\b(this|that|it|form|page|application|details|info|information)\b")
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


LEVEL_WORDS = {"max": 100, "maximum": 100, "full": 100, "full blast": 100, "half": 50, "halfway": 50,
               "zero": 0, "min": 0, "minimum": 0, "nothing": 0}


def _level(phrase: str | None) -> int | None:
    """'30', 'thirty percent', 'half', 'max' -> 0..100, or None."""
    p = (phrase or "").strip()
    return LEVEL_WORDS[p] if p in LEVEL_WORDS else parse_percent(p)


def _fm(pattern: str, text: str) -> re.Match | None:
    return re.fullmatch(pattern, text)


THIS = r"(?:this|it|that|this window|the window|this app|current window)"

PERSONAL = re.compile(r"\bmy (address|email|e-mail|name|full name|phone|number|postcode|password|card|details|"
                      r"student id|date of birth|dob|passport)\b")

# spoken shortcut -> keys (full-sentence match)
SHORTCUTS: list[tuple[str, list[str]]] = [
    (r"copy( (that|this|it|the text))?", ["ctrl", "c"]),
    (r"paste( (it|that|this|here))?", ["ctrl", "v"]),
    (r"cut( (that|this|it))?", ["ctrl", "x"]),
    (r"select (all|everything)( the text)?", ["ctrl", "a"]),
    (r"save( (it|this|that|the file|my work|the document))?", ["ctrl", "s"]),
    (r"redo( (that|it))?", ["ctrl", "y"]),
    (r"(open )?(a )?new tab", ["ctrl", "t"]),
    (r"(open )?(a )?new window", ["ctrl", "n"]),
    (r"close (this|the|that|current) tab", ["ctrl", "w"]),
    (r"(reopen|restore|bring back) (the |that )?(last |closed |last closed )?tab", ["ctrl", "shift", "t"]),
    (r"(refresh|reload)( (the page|this page|this|it|the tab))?", ["f5"]),
    (r"go back( a page| one page)?|back a page|previous page", ["alt", "left"]),
    (r"go forward( a page| one page)?|forward a page|next page", ["alt", "right"]),
    (r"(next|switch) tab|go to the next tab", ["ctrl", "tab"]),
    (r"(previous|last) tab|go to the previous tab", ["ctrl", "shift", "tab"]),
    (r"(switch|change) (window|windows|apps?)|alt tab|next window|"
     r"(switch|go) (back )?to the (last|other|previous) (window|app)", ["alt", "tab"]),
    (r"zoom in", ["ctrl", "plus"]),
    (r"zoom out", ["ctrl", "minus"]),
    (r"reset (the )?zoom", ["ctrl", "0"]),
    (r"find( (on|in) (the |this )?page)?", ["ctrl", "f"]),
    (r"print( (this|it|the page))?", ["ctrl", "p"]),
]

_MULTI_KEYS = {
    "page up": "pageup", "page down": "pagedown", "print screen": "printscreen", "caps lock": "capslock",
    "space bar": "space", "back space": "backspace", "up arrow": "up", "down arrow": "down",
    "left arrow": "left", "right arrow": "right", "arrow up": "up", "arrow down": "down",
    "arrow left": "left", "arrow right": "right", "windows key": "win", "full stop": "period",
}
_KEYS = {
    "control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "windows": "win", "window": "win",
    "win": "win", "super": "win", "enter": "enter", "return": "enter", "escape": "esc", "esc": "esc",
    "tab": "tab", "space": "space", "spacebar": "space", "backspace": "backspace", "delete": "delete",
    "del": "delete", "insert": "insert", "home": "home", "end": "end", "pageup": "pageup",
    "pagedown": "pagedown", "up": "up", "down": "down", "left": "left", "right": "right",
    "printscreen": "printscreen", "screenshot": "printscreen", "capslock": "capslock", "plus": "plus",
    "minus": "minus", "comma": "comma", "period": "period", "dot": "period", "slash": "slash",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9",
}
MODIFIERS = {"ctrl", "shift", "alt", "win"}


def parse_keys(phrase: str) -> list[str] | None:
    """'control shift t', 'ctrl+c', 'alt f4', 'the windows key' -> ['ctrl','shift','t'] ... or None."""
    p = " " + phrase.lower().replace("+", " ").replace("-", " ") + " "
    p = re.sub(r"\b(and|the|key|keys|button)\b", " ", p)
    p = re.sub(r"\bf (\d{1,2})\b", r"f\1", p)
    for multi, single in _MULTI_KEYS.items():
        p = re.sub(rf"\b{multi}\b", single, p)
    keys: list[str] = []
    for tok in p.split():
        if tok in _KEYS:
            keys.append(_KEYS[tok])
        elif re.fullmatch(r"[a-z0-9]", tok) or re.fullmatch(r"f([1-9]|1[0-2])", tok):
            keys.append(tok)
        else:
            return None
    if not keys or len(keys) > 4:
        return None
    mains = [k for k in keys if k not in MODIFIERS]
    if len(mains) > 1:
        return None
    return keys
MONITOR_WORDS = r"(?:monitor|screen|display)"



# ---------------------------------------------------------------------------- pointing by description
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
            "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "last": -1, "second last": -2,
            "second to last": -2, "last but one": -2, "penultimate": -2}
ORD = (r"(?:\d{1,2}(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|"
       r"twelfth|second (?:to )?last|last but one|penultimate|last)")
POINT_VERB = (r"(?P<verb>click on|click|press|open|select|choose|pick|tap on|tap|right click on|right click|"
              r"double click on|double click|hover over|hover on|mouse over|point at|point to|highlight|show me)")
THING = (r"(?: (?P<thing>one|item|result|link|icon|button|tile|tab|option|entry|product|thing|video|card|image|"
         r"picture|file|folder|song|track|photo))?")
# what the noun says about where to look: icons and buttons sit in bars; files and results in lists and grids
THING_KIND = {"icon": "button", "button": "button", "tab": "button", "result": "item", "link": "item", "tile": "item",
              "entry": "item", "product": "item", "video": "item", "card": "item", "image": "item",
              "picture": "item", "file": "item", "folder": "item", "song": "item", "track": "item", "photo": "item"}
WHERE = (r"(?: (?:in|on|from|at) the (?P<where>toolbar|tool bar|list|grid|results|menu|sidebar|side bar|"
         r"top row|bottom row))?")
LEAD = r"(?:(?:no|nope|actually|sorry|i like|i want|i'd like|i would like|go with|try|now|ok|okay) )*"
TAIL = r"(?: please| for me)?"
PICKS = {"cheapest": "cheapest", "least expensive": "cheapest", "lowest priced": "cheapest",
         "most expensive": "dearest", "priciest": "dearest", "dearest": "dearest", "best rated": "best_rated",
         "highest rated": "best_rated", "top rated": "best_rated", "best reviewed": "best_rated",
         "most reviewed": "most_reviews", "most popular": "most_reviews"}
RELATIVE = {"before": "before", "after": "after", "next to": "right", "beside": "right", "to the left of": "left",
            "left of": "left", "to the right of": "right", "right of": "right", "under": "below", "below": "below",
            "underneath": "below", "above": "above", "over": "above"}
POINT_COLOURS = ("red", "orange", "yellow", "green", "blue", "purple", "pink", "brown", "black", "white", "grey",
                 "gray")


def ordinal(word: str | None) -> int | None:
    if not word:
        return None
    w = word.strip()
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", w)
    if m:
        return int(m.group(1))
    if w in ORDINALS:
        return ORDINALS[w]
    n = parse_number(w)
    return int(n) if n is not None and n == int(n) and 0 < n < 100 else None


def _point_action(verb: str | None) -> dict:
    v = (verb or "click").strip()
    if v.startswith(("hover", "mouse", "point")):
        return {"action": "hover"}
    if v in ("highlight", "show me"):
        return {"action": "highlight"}
    if v.startswith("right"):
        return {"action": "click", "button": "right"}
    if v.startswith("double"):
        return {"action": "click", "double": True}
    return {"action": "click"}


def _where(selector: dict, where: str | None) -> dict:
    if not where:
        return selector
    where = where.replace("tool bar", "toolbar").replace("side bar", "sidebar")
    if where == "top row":
        selector.setdefault("row", 1)
    elif where == "bottom row":
        selector.setdefault("row", -1)
    else:
        selector["in"] = {"results": "list", "sidebar": "list"}.get(where, where)
    return selector


class Router:
    def __init__(self, catalog: Catalog | None = None, threshold: float = 0.85):
        self.catalog = catalog or Catalog()
        self.threshold = threshold
        self._matchers: list[Callable[[str], RouteResult | None]] = [
            self._undo, self._browser, self._media, self._timer, self._screenshot, self._system, self._persona,
            self._layout, self._window_state, self._snap, self._move, self._close, self._point, self._input,
            self._play, self._search, self._open,
        ]

    # ------------------------------------------------------------------ public
    def route(self, text: str) -> RouteResult:
        clean, is_question = normalise(text)
        # "…so I can see both" explains why; it doesn't change what to do
        clean = re.sub(r"\s+so (that )?(i|we) (can|could)\b.*$", "", clean).strip()
        result = self._route_clean(clean, is_question)
        if not (result.kind == ACTION and result.confidence >= self.threshold):
            corrected = self._self_correction(clean)
            if corrected is not None:
                result = corrected
        # "play X on spotify and set the volume to 60": a free-text slot that swallowed more commands
        swallowed = (result.kind == ACTION and result.intent in FREE_TEXT_INTENTS
                     and re.search(r"\band (then )?" + VERB_SPLIT.pattern, " " + clean))
        if (result.kind == HANDOFF and result.reason not in ("question", "sensitive request", "empty")) or swallowed:
            before = result
            # commas and full stops separate steps too ("open spotify, move it left. maximise it")
            typed_at = re.search(r"\btype\b", text, re.I)   # text to type keeps its commas
            cut = typed_at.start() if typed_at else len(text)
            split_text = normalise(re.sub(r"[,;]|\.(?=\s|$)", " and then ", text[:cut]) + text[cut:])[0]
            split_text = re.sub(r"\s+so (that )?(i|we) (can|could)\b.*$", "", split_text).strip()
            seq = self._sequence(split_text)
            if seq is not None and (not swallowed or (seq.kind == ACTION and seq.intent == "sequence")):
                result = seq
            elif swallowed:
                result = before
        _keep_typed_case(result, text)
        result.text, result.normalised = text, clean
        if result.kind == ACTION and result.confidence < self.threshold:
            result.kind = HANDOFF
            result.reason = result.reason or f"low confidence ({result.confidence:.2f})"
        return result

    def _route_clean(self, t: str, is_question: bool) -> RouteResult:
        if not t:
            return _handoff("empty")
        if is_question:
            asked = self._point_question(t)          # "what's the cheapest one I can see?"
            return asked if asked is not None else _handoff("question")
        if FILL_FORM.fullmatch(t) and FILL_OBJECT.search(t):
            # filling is local and sends nothing: the Review card stands between it and the site
            return _act("fill_form")
        mode = _reply_mode(t)          # "text me from now on" is about how I reply, not a message to send
        if mode:
            return _act("persona_simple", key="voice.reply", value=mode, say=REPLY_SAID[mode])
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

    # ------------------------------------------------------------------ self-correction
    CORRECTION = re.compile(r"\b(?:no wait|no sorry|no no|sorry|i mean|i meant|actually|wait|scratch that|no)\b\s*")

    def _self_correction(self, t: str) -> RouteResult | None:
        """'open youtube no spotify' -> open spotify; 'close chrome actually close spotify' -> close spotify."""
        marks = [m for m in self.CORRECTION.finditer(t) if m.start() > 0]
        if not marks:
            return None
        last = marks[-1]
        head, tail = t[:last.start()].strip(), t[last.end():].strip()
        if not tail or not head:
            return None
        candidates = [tail]
        verb = re.match(r"^(open|launch|start|close|quit|play|go to|switch to|move \w+ to|snap \w+|"
                        r"set (the )?volume to|volume|brightness|timer( for)?|type|press|search( for)?)\b", head)
        if verb:
            candidates.append(f"{verb.group(0)} {tail}")
        for cand in candidates:
            r = self._route_clean(cand, False)
            if r.kind == ACTION and r.confidence >= self.threshold:
                return r
        return None

    # ------------------------------------------------------------------ sequences
    def _ok(self, r: RouteResult | None) -> bool:
        return r is not None and r.kind == ACTION and r.confidence >= self.threshold and r.intent != "undo"

    def _sequence(self, t: str) -> RouteResult | None:
        """'open spotify, play lofi and snap it left' -> ordered steps. Every part must be a confident
        match: if one isn't, nothing runs (a half-done sequence is worse than none), and the handoff
        says which part wasn't understood."""
        parts = split_steps(t)
        if len(parts) < 2 and not (parts and VERB_SPLIT.search(parts[0])):
            return None
        steps: list[RouteResult] = []
        last_verb = None
        for part in parts:
            got = self._part(part, last_verb)
            if got is None:
                if len(parts) >= 2 or steps:
                    return _handoff("part not understood", unknown=part)
                return None
            steps += got
            verb = BORROWABLE.match(part)
            if verb:
                last_verb = verb.group(0)
        steps = fuse_steps(steps)
        if len(steps) > MAX_STEPS:
            return _handoff("too many steps")
        if len(steps) == 1:                      # "go to youtube and search for X" is one thing
            return steps[0]
        # "minimise it and put it on the left" means un-maximise, not hide it
        for i, st in enumerate(steps[:-1]):
            nxt = steps[i + 1]
            if (st.intent == "window_state" and st.slots.get("state") == "minimise"
                    and nxt.intent in ("window_snap", "window_move")):
                st.slots["state"] = "restore"
        return _act("sequence", min(s.confidence for s in steps),
                    steps=[{"intent": s.intent, "slots": s.slots} for s in steps])

    def _part(self, part: str, last_verb: str | None) -> list[RouteResult] | None:
        """One part of a sequence -> its steps, or None if it isn't understood."""
        r = self._route_clean(part, False)
        if self._ok(r):
            return flatten(r)
        if last_verb and not BORROWABLE.match(part):
            # "open spotify, discord and steam" / "snap chrome left and spotify right"
            r = self._route_clean(f"{last_verb} {part}", False)
            if self._ok(r):
                return flatten(r)
        # no "and" between commands ("open spotify play lofi snap it left"): split before each verb
        cuts = [m.start() for m in VERB_SPLIT.finditer(part)]
        best: list[RouteResult] | None = None
        for n in range(1, 2 ** len(cuts)):            # every way to cut; the most pieces that all work wins
            chosen = [c for i, c in enumerate(cuts) if n >> i & 1]
            bounds = [0, *chosen, len(part)]
            pieces = [part[a:b].strip() for a, b in zip(bounds, bounds[1:])]
            routed = [self._route_clean(p, False) for p in pieces]
            if all(self._ok(x) for x in routed):
                flat = [s for x in routed for s in flatten(x)]
                if best is None or len(flat) > len(best):
                    best = flat
        return best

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
        if _fm(r"(undo|reverse|take back)( (that|it|this|the last (thing|action|one|command)|"
               r"what you (just )?did))?|take (that|it) back|cancel (that|it|the last (thing|one))", t):
            return _act("undo")
        if _fm(r"never ?mind|forget it|cancel|nothing|no thanks|no thank you|that's (all|it)|stop listening|"
               r"ignore (that|me)", t):
            return _act("dismiss", reply="Okay.")
        if _fm(r"thanks( a lot| so much| mate)?|thank you( so much| very much)?|cheers|ta|nice one", t):
            return _act("dismiss", reply="Any time.")
        if _fm(r"(hi|hello|hey|hiya|good (morning|afternoon|evening))( there| companion)?", t):
            return _act("dismiss", reply="Hi. What can I do?")
        if _fm(r"(good job|well done|nice|perfect|great|awesome|brilliant|lovely)( work| one)?", t):
            return _act("dismiss", reply="Glad that worked.")
        return None

    def _browser(self, t: str):
        """The page in front: cookies, finding, tabs by name, paging, and "keep going"."""
        if _fm(r"(please )?(reject|decline|refuse|deny|turn down|say no to|get rid of|dismiss|close|block|"
               r"no to|remove|deal with|sort out|handle) (all |the |these |those |any |this )?"
               r"(cookies?|cookie (banner|popup|pop-up|pop up|notice|consent|thing|message|box|prompt|request)s?)"
               r"( (banner|popup|pop up|notice|prompt|thing))?( (please|for me))?|no cookies( please)?", t):
            return _act("browser", action="cookies")
        m = (_fm(r"(find|search( for)?|look for|where('s| is)) (the (word|words|phrase|text) )?(?P<q>.+?) "
                 r"(on|in) (this|the) (page|site|article|website|web page)", t)
             or _fm(r"search (this|the) (page|site|article) for (?P<q>.+)", t))
        if m:
            return _act("browser", action="find", text=m["q"].strip("'\" "))
        m = (_fm(r"(switch|go|change|flip|jump|take me|move) (back )?to (the |my )?(?P<what>.+?) tab", t)
             or _fm(r"(open|show( me)?|bring up) (the |my )?(?P<what>.+?) tab( again)?", t))
        if m and not re.fullmatch(r"(a )?new|(last |previously )?closed|last closed|other|next|previous", m["what"]):
            what = m["what"]
            n = ordinal(what)
            if n is not None:
                return _act("browser", action="switch", tab=str(n))
            # "switch to the youtube tab" with no such tab open still gets you YouTube
            site = next((x for x in resolve_target(what, self.catalog, prefer="site")[:1]
                         if x.kind == "site" and x.score >= self.threshold), None)
            extra = {"url": site.site.url, "site": site.key, "title_hint": site.site.title_hint} if site else {}
            return _act("browser", action="switch", tab=what, **extra)
        m = _fm(r"close (the |my )?(?P<what>.+?) tab", t)
        if m and m["what"] not in ("this", "current", "that", "this current"):
            n = ordinal(m["what"])
            return _act("browser", action="close", tab=str(n) if n is not None else m["what"])
        m = _fm(r"page (?P<dir>up|down)|(go |scroll )?(?P<dir2>up|down) (a|one) page|next page down", t)
        if m:
            return _act("browser", action="scroll", direction=m["dir"] or m["dir2"] or "down", amount="page")
        m = _fm(r"(scroll |go |take me |jump )?(right |all the way )?(back )?(up |down )?to the (?P<end>top|bottom|end|start)"
                r"( of (the|this) (page|site|article))?", t)
        if m:
            end = "top" if m["end"] in ("top", "start") else "bottom"
            return _act("browser", action="scroll", direction="up" if end == "top" else "down", amount=end)
        if _fm(r"(keep (going|scrolling|going down)|carry on( scrolling)?|go on|continue scrolling|"
               r"scroll (some |a bit |a little )?(more|further)|(a (bit|little) )?more|further|"
               r"(and )?again|once more|(a (bit|little) )?further( down)?)( please)?", t):
            return _act("repeat_scroll")
        return None

    def _point_question(self, t: str):
        """"what's the cheapest one I can see?" points at it (the ring) and says what it is."""
        m = _fm(rf"(what's|what is|which('s| is)?( one)?( is)?|where's|where is|show me) the "
                rf"(?P<pick>{'|'.join(PICKS)})( one| item| product| thing| result| deal)?"
                r"( (that )?(i can see|on (the )?screen|here|of these|of them|of those|on (this|the) page|"
                r"shown|showing|you can see))?", t)
        if m:
            return _act("point", target={"pick": PICKS[m["pick"]]}, action="highlight", answer=True)
        return None

    def _media(self, t: str):
        if t == "stop":                            # straight after scrolling, this means stop scrolling
            return _act("media", action="pause", bare=True)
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

        sizes = {"a bit": 5, "a little": 5, "a little bit": 5, "slightly": 5, "a touch": 5, "a lot": 20, "loads": 20}
        target = r"(it|the volume|the sound|the music|volume|sound)"
        m = (_fm(rf"(turn |crank |put |bring )?{target} (?P<dir>up|down)( (?P<to>to )?(by )?(?P<n>.+))?", t)
             or _fm(rf"(turn|crank|put|bring) (?P<dir>up|down) {target}( (?P<to>to )?(by )?(?P<n>.+))?", t)
             or _fm(r"(?P<dir>increase|raise|lower|decrease|reduce) (the )?(volume|sound)( (?P<to>to )?(by )?(?P<n>.+))?", t))
        if m:
            n = (m["n"] or "").strip()
            up = m["dir"] in ("up", "increase", "raise")
            if m["to"]:                                   # "turn it down to 30" sets the level
                level = _level(n)
                return _act("media", action="volume_set", level=level) if level is not None \
                    else _handoff("unclear volume level")
            step = sizes.get(n) or (parse_percent(n) if n else 10)
            if step is None:
                return _handoff("unclear volume step")
            return _act("media", action="volume_step", delta=step if up else -step)
        m = _fm(r"((make|turn|get) (it|this|that|the (volume|sound|music)) )?(?P<size>a (little )?bit |a little |"
                r"slightly |a touch |a lot |much |way |even |bit |little )?(?P<dir>louder|quieter|softer|lower|higher)"
                r"( (still|again))?", t)
        if m and (m["dir"] in ("louder", "quieter", "softer") or re.search(r"\b(volume|sound|music)\b", t)):
            size = (m["size"] or "").strip()
            step = 20 if size in ("a lot", "much", "way") else 5 if size in ("a bit", "a little bit", "a little",
                                                                             "slightly", "a touch", "bit", "little") else 10
            return _act("media", action="volume_step", delta=step if m["dir"] in ("louder", "higher") else -step)
        m = _fm(r"(set |turn |put )?(the )?(volume|sound)( (to|at))? (?P<n>.+)", t) or \
            _fm(r"(?P<n>.+?) volume", t)
        if m:
            level = _level(m["n"])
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
        bright = r"(the )?(screen |display )?brightness( of the (screen|display))?"
        m = (_fm(rf"(turn |put |bring )?{bright} (?P<dir>up|down)( (?P<to>to )?(by )?(?P<n>.+))?", t)
             or _fm(rf"(?P<dir>turn up|turn down|lower|reduce|decrease|raise|increase) {bright}"
                    rf"( (?P<to>to )?(by )?(?P<n>.+))?", t))
        if m:
            n = (m["n"] or "").strip()
            up = m["dir"] in ("up", "turn up", "raise", "increase")
            if m["to"]:
                level = _level(n)
                return _act("system", action="brightness_set", level=level) if level is not None \
                    else _handoff("unclear brightness level")
            step = {"a bit": 5, "a little": 5, "slightly": 5, "a lot": 20}.get(n) or (parse_percent(n) if n else 10)
            if step is None:
                return _handoff("unclear brightness step")
            return _act("system", action="brightness_step", delta=step if up else -step)
        m = _fm(rf"(set |turn |put )?{bright}( (to|at))? (?P<n>.+)", t)
        if m:
            level = _level(m["n"])
            if level is None:
                return _handoff("unclear brightness level")
            return _act("system", action="brightness_set", level=level)
        m = _fm(r"(turn |make )?(it |the )?(screen |display |brightness )?(?P<dir>brighter|dimmer|darker|"
                r"up the brightness|down the brightness)( the (screen|display))?|dim the (screen|display)", t)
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

    def _window_target(self, what: str | None):
        """None/'this'/'the screen' -> active window; otherwise an installed app name."""
        w = (what or "").strip()
        if not w or _fm(THIS, w) or w in ("the screen", "this screen", "the app", "the program", "screen"):
            return {"window": "active"}
        picked = self._pick(resolve_target(w, self.catalog), "app")
        if isinstance(picked, RouteResult):
            return picked
        if picked.kind != "app":
            return _handoff("can only do that to app windows")
        return {"window": "app", "app": picked.app.name, "_score": picked.score}

    def _window_state(self, t: str):
        m = _fm(r"(minimi[sz]e|hide) (everything|all( (the |my )?windows)?|all the (other )?windows|the (rest|others)|"
                r"all the others|(all )?(the )?other windows|all others)( else)?"
                r"( (but|except( for)?|apart from|other than|besides) (?P<what>.+?))?", t)
        if m and (m["what"] or re.search(r"\b(else|other|others|rest)\b", t)):
            target = self._window_target(m["what"])
            if isinstance(target, RouteResult):
                return target
            score = target.pop("_score", 1.0)
            return _act("window_state", score, state="minimise_others", **target)
        if _fm(r"show (the |my )?desktop|go to (the )?desktop|minimi[sz]e (everything|all( (the |my )?windows)?)|"
               r"hide (all|everything)( (the |my )?windows)?", t):
            return _act("window_state", state="show_desktop")
        for state, pattern in (
            ("minimise", r"(minimi[sz]e|hide)( (?P<what>.+?))?"),
            ("maximise", r"(maximi[sz]e|full ?screen|make (?P<what>it|this|that) (full ?screen|bigger|big|full size))"
                         r"( (?P<what2>.+?))?"),
            ("restore", r"(restore|unmaximi[sz]e|un ?minimi[sz]e|shrink|make (it|this|that)( a (bit|little))? smaller|"
                        r"bring (it|this|that) back( up)?|exit full ?screen)( (?P<what>.+?))?( down)?"),
        ):
            m = _fm(pattern, t)
            if m:
                what = m.groupdict().get("what2") or m.groupdict().get("what")
                if state == "maximise" and m.groupdict().get("what") and not m.groupdict().get("what2"):
                    what = None
                target = self._window_target(what)
                if isinstance(target, RouteResult):
                    return target
                score = target.pop("_score", 1.0)
                return _act("window_state", score, state=state, **target)
        return None

    def _snap(self, t: str):
        if _fm(r"split( the)? screen( (these|those|the|my)( last)? two( windows)?)?( between (them|these|those)"
               r"( two)?)?|split (these|those|them|the two)( two)?( windows)?|(put )?(these|those|them|the two)"
               r"( two)? side by side|side by side|split( the screen)? between (them|these|those)( two)?", t):
            return _act("window_snap", mode="split")
        m = (_fm(r"(open |put |show( me)? |bring up |split )?(?P<a>.+?) and (?P<b>.+?) side by side", t)
             or _fm(r"split( the screen)? (between|with) (?P<a>.+?) and (?P<b>.+?)", t))
        if m:
            apps = [self._pick(resolve_target(m[k], self.catalog), "app") for k in ("a", "b")]
            bad = next((a for a in apps if isinstance(a, RouteResult)), None)
            if bad is not None:
                return bad
            if any(a.kind != "app" for a in apps):
                return _handoff("can only split app windows")
            return _act("sequence", min(a.score for a in apps), steps=[
                {"intent": "open_app", "slots": {"app": apps[0].app.name}},
                {"intent": "open_app", "slots": {"app": apps[1].app.name}},
                {"intent": "window_snap", "slots": {"mode": "split"}}])
        pos = (r"(?P<pos>(top|bottom|upper|lower) (left|right)|left|right|top|bottom)"
               r"(?P<part> half| side| corner| quarter| part)?( of the screen)?")
        m = (_fm(rf"snap( {THIS})?( to| into| in| on)?( the)? {pos}", t)
             or _fm(rf"(move|put|place|stick|drag|send) {THIS}( over)? (?P<prep>to|on|in|into|onto) the {pos}", t)
             or _fm(rf"{pos} (half|side|corner|quarter)", t))
        if m:
            p = m["pos"].replace("upper", "top").replace("lower", "bottom").replace(" ", "-")
            prep = m.groupdict().get("prep")
            # "move it to the left" alone means the left monitor; "in the left"/"left half"/corners mean snapping
            if prep == "to" and not m["part"] and p in ("left", "right") and not t.startswith("snap"):
                return None
            return _act("window_snap", mode=p, window="active")
        m = (_fm(rf"snap (?P<app>.+?)( to| into| on)?( the)? {pos}", t)
             or _fm(rf"(move|put|place|stick|send) (?P<app>.+?)( over)? (to|on|in|into|onto) the "
                    rf"(?P<pos>(top|bottom|upper|lower) (left|right)|left|right|top|bottom)"
                    rf"(?P<part> half| side| corner| quarter| part)( of the screen)?", t))
        if m and _fm(THIS, m["app"]):
            return _act("window_snap", mode=m["pos"].replace("upper", "top").replace("lower", "bottom")
                        .replace(" ", "-"), window="active")
        if m:
            picked = self._pick(resolve_target(m["app"], self.catalog), "app")
            if isinstance(picked, RouteResult):
                return picked
            if picked.kind != "app":
                return _handoff("can only snap app windows")
            p = m["pos"].replace("upper", "top").replace("lower", "bottom").replace(" ", "-")
            return _act("window_snap", picked.score, mode=p, window="app", app=picked.app.name)
        return None

    def _monitor_ref(self, phrase: str) -> str | None:
        # "the right one", "the other one" (but "monitor one" is monitor 1)
        phrase = re.sub(r"\b(left|right|other|main|primary|middle|next|big|small|second|first|third)\s+one$",
                        r"\1", phrase.strip())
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
            return None  # "close this tab" is a keyboard shortcut (see _input)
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

    def _point(self, t: str):
        """"click the third one", "second row, third place", "the cheapest one", "no, the one before it":
        the executor reads the screen and the counting happens in tested code, not here."""
        verb = POINT_VERB
        # second row, third place (the verb may come first or last: "…third place, click it")
        m = _fm(rf"{LEAD}(?:{verb} )?(?:on )?(?:the )?(?:(?:one|item|product|thing|result) )?(?:(?:on|in) )?the (?P<row>{ORD}) "
                rf"row (?:the )?(?P<col>{ORD})(?: (?:place|one|item|column|along|position|from the left))?"
                rf"(?: (?P<verb2>click|open|select|pick|choose)(?: on)? it)?{TAIL}", t)             or _fm(rf"{LEAD}(?:{verb} )?(?:on )?(?:the )?(?:one|item)? ?(?:on|in)? ?row (?P<row>\w+) "
                   rf"(?:item|place|column|col|number|position) (?P<col>\w+){TAIL}", t)             or _fm(rf"{LEAD}(?:{verb} )?(?:on )?the (?P<col>{ORD}){THING} (?:on|in) the (?P<row>{ORD}) row{TAIL}", t)
        if m:
            row, col = ordinal(m["row"]), ordinal(m["col"])
            if row is None or col is None:
                return None
            verb_word = m["verb"] if "verb" in m.groupdict() else None
            verb_word = verb_word or (m.groupdict().get("verb2"))
            return _act("point", target={"row": row, "col": col}, **_point_action(verb_word))
        # the third one / the last icon in the toolbar
        m = _fm(rf"{LEAD}{verb} (?:on )?the (?P<ord>{ORD}){THING}{WHERE}{TAIL}", t)
        if m and ordinal(m["ord"]) is not None:
            target = _where({"index": ordinal(m["ord"])}, m["where"])
            if "row" in target:
                target["col"] = target.pop("index")
            if m["thing"] in THING_KIND and "in" not in target:
                target["kind"] = THING_KIND[m["thing"]]
            return _act("point", target=target, **_point_action(m["verb"]))
        # the cheapest one
        m = _fm(rf"{LEAD}{verb} (?:on )?the (?P<pick>{'|'.join(PICKS)}){THING}{WHERE}{TAIL}", t)
        if m:
            return _act("point", target=_where({"pick": PICKS[m["pick"]]}, m["where"]), **_point_action(m["verb"]))
        # no, the one before it / click the one under that
        m = _fm(rf"{LEAD}(?:{verb} )?(?:on )?the (?:one|item|thing)? ?(?P<rel>{'|'.join(RELATIVE)}) "
                rf"(?:it|that|this|that one|this one|the last one){TAIL}", t)             or _fm(rf"{LEAD}{verb} the (?P<rel2>next|previous) (?:one|item|result){TAIL}", t)
        if m:
            rel = RELATIVE[m["rel"]] if m.groupdict().get("rel") else ("after" if m["rel2"] == "next" else "before")
            verb_word = m.groupdict().get("verb")
            return _act("point", target={"from": "last", "dir": rel}, **_point_action(verb_word))
        # the red one
        m = _fm(rf"{LEAD}{verb} (?:on )?the (?:one with the )?(?P<colour>{'|'.join(POINT_COLOURS)})"
                rf"(?: one| coloured one| colored one| cover| one with the \w+)?{TAIL}", t)
        if m:
            return _act("point", target={"colour": m["colour"]}, **_point_action(m["verb"]))
        return None

    def _input(self, t: str):
        for pattern, keys in SHORTCUTS:
            if _fm(pattern, t):
                return _act("input", action="keys", keys=keys, label=t)
        m = _fm(r"(press|hit|tap|push)( the)? (?P<keys>.+?)( key| keys| button)?", t)
        if m:
            keys = parse_keys(m["keys"])
            if keys is None:
                return _handoff("unknown key")
            return _act("input", action="keys", keys=keys, label=m["keys"])
        m = _fm(r"type( out| in)? (?P<text>.+)", t)
        if m:
            if PERSONAL.search(m["text"]):
                return _handoff("personal details come from the vault")
            pressed = AFTER_TYPED.split(m["text"], maxsplit=1)
            if len(pressed) == 2 and re.match(r"(press|hit|tap)( the)? ", pressed[1]) and (
                    parse_keys(re.sub(r"^(press|hit|tap)( the)? | (key|keys|button)$", "", pressed[1])) is not None):
                return _handoff("more than one step")       # _sequence types the text, then presses the key
            return _act("input", action="type", text=m["text"])
        m = _fm(r"scroll (?P<dir>up|down|left|right)( (a (?P<size>bit|little|lot)|more|(?P<n>\w+)( times)?))?", t)
        if m:
            amount = {"bit": 3, "little": 3, "lot": 15}.get(m["size"] or "", 5)
            if m["n"]:
                n = parse_number(m["n"])
                if n is None:
                    return _handoff("unclear scroll amount")
                amount = int(n)
            return _act("input", action="scroll", direction=m["dir"], amount=amount)
        m = _fm(r"(?P<kind>left |right |double |middle )?click( (here|that|it|this|there))?|(?P<k2>double|right) click", t)
        if m:
            kind = (m["kind"] or m["k2"] or "left").strip()
            return _act("input", action="click", button="right" if kind == "right" else
                        "middle" if kind == "middle" else "left", double=kind == "double")
        return None

    def _open_placed(self, t: str, target: str) -> RouteResult | None:
        """'open chrome on my laptop screen' -> open, then move; 'open notepad on the left half' -> open, then snap."""
        m = re.fullmatch(r"(?P<what>.+?) (on|onto|in|to) (?P<where>.+)", target)
        if not m:
            return None
        where = m["where"].strip()
        snap = re.fullmatch(r"(the )?(?P<pos>(top|bottom|upper|lower) (left|right)|left|right|top|bottom)"
                            r" (half|side|corner|quarter|part)( of the screen)?", where)
        if snap:
            step = {"intent": "window_snap", "slots": {"mode": snap["pos"].replace("upper", "top")
                                                       .replace("lower", "bottom").replace(" ", "-"),
                                                       "window": "active"}}
        else:
            mon = self._monitor_ref(where)
            if not mon:
                return None
            step = {"intent": "window_move", "slots": {"monitor": mon, "window": "active"}}
        opened = self._open(t[: len(t) - len(target)] + m["what"])
        if not self._ok(opened):
            return None
        return _act("sequence", opened.confidence, steps=[{"intent": opened.intent, "slots": opened.slots}, step])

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
            q = _play_query(m["q"])
            if self._has_conditions(q):
                return _handoff("extra conditions")
            return _act(f"play_{platform}", score, query=q)

        m = _fm(r"play (?P<q>.+)", t)
        if m:
            q = _play_query(m["q"])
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
        placed = self._open_placed(t, target)
        if placed is not None:
            return placed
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


# ---------------------------------------------------------------------- sequences
MAX_STEPS = 8
FREE_TEXT_INTENTS = ("play_default", "play_spotify", "play_youtube", "quick_search")

# words that join steps ("…, then…", "…and after that…"); "and" alone is the weakest
STEP_JOINERS = re.compile(r"(?:\s+(?:and then|and after that|after that|and afterwards|afterwards|and also|also|"
                          r"and finally|finally|and lastly|lastly|followed by|then|and)(?=\s))+\s+")
# where a command can start when nothing joins them ("open spotify play lofi")
VERB_SPLIT = re.compile(r"(?<=\s)(?:open|launch|start|close|quit|play|pause|resume|snap|move|put|minimi[sz]e|"
                        r"maximi[sz]e|restore|press|type|scroll|set|turn|mute|unmute|lock|take|search|go to|"
                        r"switch to|bring up|next|skip)\b")
# a later part may borrow these ("open spotify and discord", "snap chrome left and spotify right")
BORROWABLE = re.compile(r"^(?:open|launch|start|close|quit|minimi[sz]e|maximi[sz]e|snap|move|put|go to|switch to)\b")
TYPED = re.compile(r"(?:^|\s)(type( out| in)? .+)$")
AFTER_TYPED = re.compile(r"\s+(?:and then|then|and)\s+(?=(?:press|hit|tap) )")


def split_steps(t: str) -> list[str]:
    """Split a cleaned utterance into parts. Text to type is kept whole ("type eggs and milk"),
    except for a key press after it ("type git status and press enter")."""
    typed = TYPED.search(t)
    head, tail = (t[: typed.start()], typed.group(1)) if typed else (t, "")
    parts = [p.strip() for p in STEP_JOINERS.split(" " + head.strip() + " ") if p.strip()] if head.strip() else []
    if tail:
        parts += [p.strip() for p in AFTER_TYPED.split(tail) if p.strip()]
    return parts


def flatten(r: RouteResult) -> list[RouteResult]:
    if r.intent != "sequence":
        return [r]
    return [_act(s["intent"], r.confidence, **s["slots"]) for s in r.slots["steps"]]


def _platform_of(step: RouteResult) -> str | None:
    if step.intent == "open_app":
        name = str(step.slots.get("app", "")).lower()
        return "spotify" if "spotify" in name else "youtube" if "youtube" in name else None
    if step.intent == "open_site" and step.slots.get("site") in ("youtube", "spotify"):
        return step.slots["site"]
    return None


def fuse_steps(steps: list[RouteResult]) -> list[RouteResult]:
    """Put back together what belongs together once split: 'open spotify' + 'play X' is playing X
    on Spotify; 'go to youtube' + 'search for X' is a YouTube search."""
    out: list[RouteResult] = []
    for st in steps:
        prev = out[-1] if out else None
        where = _platform_of(prev) if prev else None
        if where and st.intent == "play_default":
            out[-1] = _act(f"play_{where}", min(prev.confidence, st.confidence), query=st.slots["query"])
            continue
        if where == "youtube" and st.intent == "quick_search":
            from urllib.parse import quote_plus
            q = st.slots["query"]
            out[-1] = _act("open_site", min(prev.confidence, st.confidence),
                           url="https://www.youtube.com/results?search_query=" + quote_plus(q),
                           site="youtube", title_hint="YouTube")
            continue
        out.append(st)
    return out


def _play_query(q: str) -> str:
    q = q.strip()
    return re.sub(r"^(some|a bit of|a little|a few)\s+(?=\S)", "", q) or q


# Reply mode by voice (SPEC Part E §4): "just text me", "go quiet", "talk to me again", "text and voice".
_FROM_NOW = r"( (from now on|for now|instead|again|please|only|then))*"
REPLY_PHRASES = (
    ("both", r"((reply|answer|respond) (with|in) )?(both|(text|type|write) and (voice|talk|speak|speech)|"
             r"(voice|talk|speak|speech) and (text|type|write|cards?))( (please|from now on))*|use both|both please"),
    ("text", r"(just |only )?(text|type|write) (to )?me" + _FROM_NOW + r"|text only( mode)?|text mode|go quiet" + _FROM_NOW
             + r"|(be|stay|keep) quiet from now on|(don't|do not|stop) (talk|speak)(ing)? (to me )?"
               r"(any ?more|from now on)|no more (talking|speaking|voice)|(reply|answer|respond) (with|in|by) text" + _FROM_NOW),
    ("voice", r"(you can )?(talk|speak) to me( again)?" + _FROM_NOW + r"|(you can )?(talk|speak) again|start (talking|speaking) again"
              r"|use (your )?voice( again)?|voice mode|(reply|answer|respond) (with|by|in) voice" + _FROM_NOW),
)
REPLY_SAID = {"text": "Okay, I'll text you from now on.", "voice": "Okay, talking again.",
              "both": "Okay, I'll talk and put the answers on a card."}


def _reply_mode(t: str) -> str | None:
    for mode, pattern in REPLY_PHRASES:
        if _fm(pattern, t):
            return mode
    return None


def _keep_typed_case(result: RouteResult, original: str) -> None:
    """The router lower-cases what it reads; text to type keeps the capitals and punctuation said."""
    steps = result.slots.get("steps") if result.intent == "sequence" else [
        {"intent": result.intent, "slots": result.slots}]
    for st in steps or []:
        if st["intent"] == "input" and st["slots"].get("action") == "type":
            words = re.findall(r"[\w'%#+/:.-]+", st["slots"]["text"])
            if not words:
                continue
            pattern = r"\W*".join(re.escape(w) for w in words)
            m = re.search(pattern, original, re.I)
            if m:
                end = m.end()
                # keep closing punctuation that ends the sentence they dictated ("…milk.")
                tail = re.match(r"[.!?]+", original[end:])
                st["slots"]["text"] = original[m.start(): end + (tail.end() if tail else 0)]

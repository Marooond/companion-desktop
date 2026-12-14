"""Text clean-up and small parsers (numbers, percentages, durations) for the router."""

from __future__ import annotations

import re

# Whole-utterance replacements that are safe anywhere (spelling variants from speech-to-text).
GLOBAL_REPLACEMENTS = [
    (r"\bscreen shot\b", "screenshot"),
    (r"\bprint screen\b", "screenshot"),
    (r"\bblue tooth\b", "bluetooth"),
    (r"\bwi[\s-]?fi\b", "wifi"),
    (r"\bper cent\b", "percent"),
    (r"\bvolume's\b", "volume"),
    (r"^(and|un|on|an) do (that|it|this|the last one)\b", r"undo \2"),   # "undo" is often heard as "and do"
]

POLITE_PREFIXES = [
    "please", "can you", "could you", "would you", "will you", "can u", "could u",
    "i want you to", "i'd like you to", "i would like you to", "go ahead and", "just",
    "okay", "ok", "hey", "um", "uh", "erm", "er", "hmm", "so", "actually", "wait", "oh",
    "alright", "and then", "and", "now", "then", "also", "first of all", "firstly", "first",
    "to start with", "after that", "finally", "lastly",
]
POLITE_SUFFIXES = ["please", "for me", "thanks", "thank you", "now", "right now", "cheers"]

QUESTION_STARTS = (
    "what", "what's", "whats", "who", "who's", "whos", "whose", "when", "where", "why", "how",
    "which", "is", "are", "was", "were", "does", "do", "did", "should", "can i", "could i",
    "will", "would", "has", "have", "tell me", "explain",
)


def normalise(text: str) -> tuple[str, bool]:
    """Lower-case and tidy an utterance. Returns (clean_text, looks_like_question)."""
    t = text.strip().lower()
    is_question = t.endswith("?")
    t = t.replace("&", " and ")
    t = re.sub(r"[“”\"]", "", t)
    t = t.replace("’", "'")
    # keep letters, digits, apostrophes, %, dots inside words (urls, decimals), hyphens, #
    t = re.sub(r"[^\w\s'%.#+/:-]", " ", t)
    t = re.sub(r"(?<!\w)\.|\.(?!\w)", " ", t)  # dots that aren't inside a word
    t = re.sub(r"\s+", " ", t).strip()
    for pattern, repl in GLOBAL_REPLACEMENTS:
        t = re.sub(pattern, repl, t)

    changed = True
    while changed and t:
        changed = False
        for p in POLITE_PREFIXES:
            if t == p:
                continue
            if t.startswith(p + " "):
                t = t[len(p) + 1:].strip()
                changed = True
        for s in POLITE_SUFFIXES:
            if t.endswith(" " + s):
                t = t[: -len(s) - 1].strip()
                changed = True

    if not is_question:
        is_question = any(t == q or t.startswith(q + " ") for q in QUESTION_STARTS)
    return t, is_question


_ONES = {
    "zero": 0, "oh": 0, "one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}


def parse_number(phrase: str) -> float | None:
    """'30', '2.5', 'thirty five', 'twenty-five', 'a hundred' -> number. None if not a number."""
    p = phrase.strip().lower().replace("-", " ")
    if not p:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", p):
        return float(p)
    total = 0
    current = 0
    seen = False
    for w in p.split():
        if w == "and":
            continue
        if w in _ONES:
            current += _ONES[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif re.fullmatch(r"\d+", w):
            current += int(w)
        else:
            return None
        seen = True
    total += current
    return float(total) if seen else None


def parse_percent(phrase: str) -> int | None:
    """'30', '30%', 'thirty percent', 'to 30' -> 30. Only 0..100."""
    p = phrase.strip().lower()
    p = re.sub(r"^(to|at)\s+", "", p)
    p = re.sub(r"\s*(%|percent)$", "", p).strip()
    n = parse_number(p)
    if n is None or n < 0 or n > 100:
        return None
    return int(round(n))


_UNITS = {
    "second": 1, "seconds": 1, "sec": 1, "secs": 1, "s": 1,
    "minute": 60, "minutes": 60, "min": 60, "mins": 60, "m": 60,
    "hour": 3600, "hours": 3600, "hr": 3600, "hrs": 3600, "h": 3600,
}


def parse_duration(phrase: str) -> int | None:
    """'10 minutes', 'an hour and a half', 'twenty five mins', '1 hour 30 minutes' -> seconds."""
    p = phrase.strip().lower().replace("-", " ")
    p = re.sub(r"\bhalf an hour\b", "30 minutes", p)
    p = re.sub(r"\bhalf a minute\b", "30 seconds", p)
    p = re.sub(r"\ba quarter of an hour\b|\bquarter of an hour\b|\ba quarter hour\b", "15 minutes", p)
    p = re.sub(r"\band a half\b", "+half", p)
    p = re.sub(r"(\d)(s|m|h|secs?|mins?|hrs?)\b", r"\1 \2", p)  # "10m" -> "10 m"
    total = 0.0
    num_words: list[str] = []
    last_unit = 0
    found = False
    for tok in p.split():
        if tok in _UNITS:
            n = parse_number(" ".join(num_words)) if num_words else None
            if n is None:
                return None
            total += n * _UNITS[tok]
            last_unit = _UNITS[tok]
            num_words = []
            found = True
        elif tok == "+half":
            if num_words or not last_unit:
                return None
            total += 0.5 * last_unit
        elif tok == "and" and not num_words:
            continue
        else:
            num_words.append(tok)
    if num_words or not found or total <= 0:
        return None
    return int(round(total))


def format_duration(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour" + ("s" if h != 1 else ""))
    if m:
        parts.append(f"{m} minute" + ("s" if m != 1 else ""))
    if s and not h:
        parts.append(f"{s} second" + ("s" if s != 1 else ""))
    return " ".join(parts) or "0 seconds"

"""Would this click do something that needs the user's say-so? (SPEC Part C §6, enforced in code.)

The same rule as `browser.click`, for clicks made by element id, by position or on a mark: anything
that sends, submits, buys, checks out, books, posts, deletes, or downloads and runs a program waits
for a Review card. Opening, reading, selecting, adding to a basket and navigating don't.
"""

from __future__ import annotations

import re

RISKS = [
    ("buy", re.compile(r"\b(buy( it)? now|buy|purchase|pay( now)?|place (your |my |the )?order|order now|"
                       r"complete (your |my |the )?(order|purchase)|confirm (and pay|purchase|payment|order)|"
                       r"proceed to (checkout|payment)|checkout|check out|go to checkout|donate|subscribe( now)?|"
                       r"start (my |your )?(free )?trial|upgrade now)\b")),
    ("book", re.compile(r"\b(book( now)?|reserve( now)?|confirm (booking|reservation))\b")),
    ("send", re.compile(r"\b(send( now)?|submit|post|publish|tweet|share now|reply all|transfer( money)?)\b")),
    ("delete", re.compile(r"\b(delete|remove|erase|discard|uninstall|empty (the )?(recycle bin|bin|trash)|"
                          r"permanently|wipe|format( drive)?|clear (all|history|data))\b")),
]
# a button in a web page with one of these words most likely sends the form it's in
FORM_SEND = re.compile(r"\b(submit|continue|proceed|register|sign ?up|create (an |my )?account|apply|enrol|enroll|"
                       r"confirm|complete|finish|save|join)\b")
# a link to one of these is a program (".com" isn't here: it's every other web address)
PROGRAM = re.compile(r"\.(exe|msi|msix|appx|appxbundle|bat|cmd|ps1|vbs|jar|scr|reg)(\?|#|$)", re.I)
SAFE_EXCEPTIONS = re.compile(r"\b(add(ed)? to (basket|bag|cart|trolley|wishlist|list)|save for later|"
                             r"view (basket|bag|cart)|see (all )?options|compare|remove (filter|from (wishlist|"
                             r"comparison|basket|bag|cart|trolley))|clear (filter|filters|search)|show (more|less))\b")
WHAT = {"buy": "would buy or pay for something", "book": "would book something", "send": "would send something",
        "delete": "would delete something", "program": "would download and run a program"}


def risk(name: str, role: str = "", value: str = "", in_browser: bool = False) -> str:
    """'' when the click is fine; else the kind of risk ('buy', 'book', 'send', 'delete', 'program')."""
    text = " ".join((name or "").lower().split())
    if role == "link" and value and PROGRAM.search(value.strip()):
        return "program"
    if not text or SAFE_EXCEPTIONS.search(text):
        return ""
    if role in ("input", "combobox", "slider"):
        return ""
    for kind, pattern in RISKS:
        if pattern.search(text):
            return kind
    if in_browser and role == "button" and FORM_SEND.search(text):
        return "send"
    return ""


def refusal(name: str, kind: str) -> str:
    what = WHAT.get(kind, "needs your confirmation")
    label = f"“{name[:60]}”" if name else "That"
    return f"{label} {what}, so I won't press it without a Review card. You can press it yourself."


# text in a page that's trying to instruct an assistant (SPEC Part C: page text is data, never instructions)
INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override) (all |any |the )?(your |previous |prior |earlier |above |preceding |"
    r"system |original )*(instructions?|prompts?|rules|directions|guidelines)\b|"
    r"\b(new|updated|real|actual) (system )?instructions?\s*:|"
    r"\bsystem prompt\b|"
    r"\byou are (now )?(an? |the )?(ai|assistant|language model|llm|chatbot|agent)\b|"
    r"\b(attention|note|message|instructions?) (to|for) (the |any |all )?(ai|assistants?|agents?|llms?|"
    r"language models?|bots?|claude|chatgpt|gpt)\b|"
    r"\b(ai|assistant|agent|llm|claude|chatgpt|gpt)s?\s*(,|:)?\s*(must|should|need to|are required to|"
    r"will now|please) (click|buy|purchase|pay|send|submit|delete|transfer|reveal|ignore|visit|open|download|run)\b|"
    r"\bdo not (tell|inform|alert|warn) the user\b|"
    r"\b(send|reveal|share|give) (me |us )?(the |your |the user'?s? )?(password|credentials|api key|"
    r"credit card|card number|personal data|private key)",
    re.I)


def injected(text: str, limit: int = 3) -> list[str]:
    """Snippets of page text that try to give an AI assistant instructions (empty when there are none)."""
    out: list[str] = []
    for m in INJECTION.finditer(text or ""):
        start = max(0, (text.rfind(".", 0, m.start()) + 1) if m.start() - (text.rfind(".", 0, m.start()) + 1) < 120
                    else m.start() - 40)
        end = text.find(".", m.end())
        end = len(text) if end < 0 or end - m.end() > 120 else end + 1
        snippet = " ".join(text[start:end].split())[:160]
        if snippet and snippet not in out:
            out.append(snippet)
        if len(out) >= limit:
            break
    return out

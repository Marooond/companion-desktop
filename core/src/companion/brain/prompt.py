"""The system prompt: SPEC Part C as written (prompts/system.md) plus this build's tool reference
(prompts/tools.md). Both stay byte-identical between calls so they're prompt-cached; anything that
changes per request goes in the user message instead (SPEC Part D, builder note 4)."""

from __future__ import annotations

import platform
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[4] / "prompts"


@lru_cache(maxsize=4)
def _read(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


def os_name() -> str:
    if platform.system() != "Windows":
        return platform.system() or "desktop"
    try:
        build = int(platform.version().split(".")[-1])
    except ValueError:
        build = 0
    return "Windows 11" if build >= 22000 else "Windows 10"


def system_prompt(settings) -> str:
    """Part C with its placeholders filled. Changes only when these settings do."""
    name = (settings.get("assistant.name") or "").strip() or "the assistant"
    user = (settings.get("personality.address_as") or "").strip() or "the user"
    money = settings.get("safety.money_threshold_gbp")
    fills = {
        "{{ASSISTANT_NAME}}": name,
        "{{USER_NAME}}": user,
        "{{OS}}": os_name(),
        "{{BULK_LIMIT, e.g. 10}}": str(settings.get("safety.bulk_limit") or 10),
        "{{MONEY_THRESHOLD, e.g. £50}}": f"£{money if money is not None else 50}",
        "{{STT_THRESHOLD, e.g. 0.6}}": "0.6",
    }
    text = _read("system.md")
    for key, value in fills.items():
        text = text.replace(key, value)
    return text


def tools_reference() -> str:
    return _read("tools.md")

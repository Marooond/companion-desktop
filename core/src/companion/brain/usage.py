"""What Claude has cost this month, so the monthly cap (Settings → Brain) can be kept.

An estimate from each reply's token counts and the published per-token prices; Anthropic's Console
has the exact bill. Stored in the app-data folder as usage.json: month -> totals. No request text.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from ..settings.paths import app_data_dir

# USD per million tokens: input, output, cache read, cache write (5-minute cache)
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}
FALLBACK_PRICE = PRICES["claude-opus-5-5"]     # unknown model: assume the dearest
WEB_SEARCH_USD = 0.01                          # $10 per 1,000 searches (fetches cost only tokens)
GBP_PER_USD = 0.79                             # rough, for a cap set in pounds
WARN_AT = 0.8


def _tokens(usage, name: str) -> int:
    v = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, 0)
    return int(v or 0)


def cost_usd(model: str, usage) -> float:
    p_in, p_out, p_read, p_write = PRICES.get(model, FALLBACK_PRICE)
    g = lambda name: _tokens(usage, name)  # noqa: E731
    tokens = (g("input_tokens") * p_in + g("output_tokens") * p_out
              + g("cache_read_input_tokens") * p_read + g("cache_creation_input_tokens") * p_write) / 1e6
    return tokens + searches(usage) * WEB_SEARCH_USD


def searches(usage) -> int:
    server = usage.get("server_tool_use") if isinstance(usage, dict) else getattr(usage, "server_tool_use", None)
    return _tokens(server, "web_search_requests") if server is not None else 0


def this_month() -> str:
    return time.strftime("%Y-%m")


class Usage:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = path or (app_data_dir() / "usage.json")
        self._lock = threading.Lock()
        self._clock = clock

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def month(self) -> dict:
        """This month's totals: requests, input/output tokens, web searches, usd, gbp."""
        with self._lock:
            entry = self._load().get(this_month(), {})
        usd = float(entry.get("usd", 0.0))
        return {"requests": int(entry.get("requests", 0)), "input_tokens": int(entry.get("input_tokens", 0)),
                "output_tokens": int(entry.get("output_tokens", 0)), "searches": int(entry.get("searches", 0)),
                "usd": usd, "gbp": usd * GBP_PER_USD}

    def add(self, model: str, usage) -> float:
        """Record one reply. Returns its cost in USD."""
        usd = cost_usd(model, usage)
        get = lambda name: _tokens(usage, name)  # noqa: E731
        with self._lock:
            data = self._load()
            entry = data.setdefault(this_month(), {})
            entry["requests"] = int(entry.get("requests", 0)) + 1
            entry["input_tokens"] = int(entry.get("input_tokens", 0)) + get("input_tokens") \
                + get("cache_read_input_tokens") + get("cache_creation_input_tokens")
            entry["output_tokens"] = int(entry.get("output_tokens", 0)) + get("output_tokens")
            entry["searches"] = int(entry.get("searches", 0)) + searches(usage)
            entry["usd"] = round(float(entry.get("usd", 0.0)) + usd, 6)
            # keep a year of months at most
            for old in sorted(data)[:-12]:
                del data[old]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        return usd

    def cap_state(self, cap_gbp: float | None) -> tuple[str, float]:
        """('ok' | 'warn' | 'over', pounds spent this month)."""
        spent = self.month()["gbp"]
        if not cap_gbp:
            return "ok", spent
        if spent >= cap_gbp:
            return "over", spent
        return ("warn" if spent >= cap_gbp * WARN_AT else "ok"), spent

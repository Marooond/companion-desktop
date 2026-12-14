"""Pre-commit hook: refuse staged files that look like personal or runtime data.

Belt and braces on top of .gitignore (which `git add -f` can bypass).
"""

from __future__ import annotations

import fnmatch
import os
import sys

MAX_BYTES = 5 * 1024 * 1024

BLOCKED = [
    ".env", ".env.*", "*.key", "*.pem", "*.enc", "*.log",
    "settings.json", "memory*.json", "vault*.json", "vault*.db",
    "*.wav", "*.flac", "*.mp3", "*.ogg",
]
ALLOWED = [".env.example"]
BLOCKED_DIRS = {"secrets", "logs", "recordings", "wakeword_samples", "screenshots", "macros"}
# source folders that legitimately share a blocked name
ALLOWED_DIR_PREFIXES = ("core/src/companion/macros/",)


def problem(path: str) -> str | None:
    norm = path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    if name in ALLOWED:
        return None
    if norm == "config/settings.default.json":
        return None
    for pattern in BLOCKED:
        if fnmatch.fnmatch(name, pattern):
            return f"matches blocked pattern {pattern!r}"
    if not norm.startswith(ALLOWED_DIR_PREFIXES):
        for part in norm.split("/")[:-1]:
            if part in BLOCKED_DIRS:
                return f"is inside a {part}/ folder"
    if os.path.isfile(path) and os.path.getsize(path) > MAX_BYTES:
        return f"is larger than {MAX_BYTES // (1024 * 1024)} MB"
    return None


def main(paths: list[str]) -> int:
    bad = [(p, why) for p in paths if (why := problem(p))]
    for p, why in bad:
        print(f"BLOCKED: {p} {why}")
    if bad:
        print("These look like personal/runtime data. They belong in the app-data folder, not the repo.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

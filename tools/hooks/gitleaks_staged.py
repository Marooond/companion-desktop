"""Pre-commit hook: scan staged changes with gitleaks. Fails closed if gitleaks is missing."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys


def find_gitleaks() -> str | None:
    found = shutil.which("gitleaks")
    if found:
        return found
    # winget installs here; PATH may not be refreshed in already-open shells
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [os.path.join(local, "Microsoft", "WinGet", "Links", "gitleaks.exe")]
    candidates += glob.glob(
        os.path.join(local, "Microsoft", "WinGet", "Packages", "Gitleaks.Gitleaks_*", "gitleaks.exe")
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def main() -> int:
    exe = find_gitleaks()
    if exe is None:
        print(
            "gitleaks not found, so the commit is blocked.\n"
            "Install it (Windows: winget install Gitleaks.Gitleaks), then commit again."
        )
        return 1
    cmd = [exe, "git", "--pre-commit", "--staged", "--redact", "--no-banner", "--verbose"]
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())

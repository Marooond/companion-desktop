"""Speech server for the Scottish and Irish voices (Chatterbox Turbo, on an NVIDIA GPU).

It runs in its own Python environment (see accents.py) because Chatterbox needs older libraries
than the app does, so this file uses only the standard library, numpy, torch and chatterbox. It
never imports the app.

    python -I accent_server.py --home <folder> [--voice scottish_female] [--parent <pid>] [--prepare]

The folder holds refs/<voice>.wav (the reference recordings) and conds/<voice>.pt (what Chatterbox
learned from each, made once). One JSON object per line on stdin/stdout:

    in   {"id": 7, "text": "...", "voice": "scottish_female"}    say this
         {"cancel": 7}                                         drop queued requests up to id 7
    out  {"ready": true}                                       loaded and warmed up
         {"id": 7, "sr": 24000, "audio": "<base64 int16>"}
         {"id": 7, "error": "..."}
         {"fatal": "..."}                                      couldn't start; exits

--prepare downloads the model, makes every voice's conds file, says a test line in each, prints
{"prepared": [...]} and exits. The server exits by itself when stdin closes, or when the --parent process ends.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import threading
from collections import deque
from pathlib import Path

VOICE_NAME = re.compile(r"^[a-z_]{1,40}$")
TEST_LINE = "Right, that's me ready."


def watch_parent(pid: int) -> None:
    """Exit when the app does, even while still loading (stdin isn't read until loading ends)."""
    if sys.platform != "win32":
        return
    import ctypes
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if handle:
        k32.WaitForSingleObject(handle, 0xFFFFFFFF)
        os._exit(0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--voice", default="")
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--parent", type=int, default=0, help="exit when this process does")
    args = ap.parse_args()
    home = Path(args.home)

    # Chatterbox and its libraries print to stdout; keep the real stdout for replies only.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    send_lock = threading.Lock()

    def send(obj: dict) -> None:
        with send_lock:
            out.write(json.dumps(obj) + "\n")
            out.flush()

    pending: deque = deque()
    cv = threading.Condition()

    def reader() -> None:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            with cv:
                if "cancel" in msg:
                    upto = int(msg["cancel"])
                    kept = [m for m in pending if m["id"] > upto]
                    pending.clear()
                    pending.extend(kept)
                elif isinstance(msg.get("id"), int) and isinstance(msg.get("text"), str):
                    pending.append(msg)
                cv.notify()
        os._exit(0)          # the app has gone (or closed us): stop at once, even mid-load

    if args.parent:
        threading.Thread(target=watch_parent, args=(args.parent,), name="parent", daemon=True).start()

    os.environ.setdefault("HF_HUB_CACHE", str(home / "hf"))
    try:
        import numpy as np
        import torch
        from chatterbox.tts_turbo import ChatterboxTurboTTS, Conditionals
        if not torch.cuda.is_available():
            raise RuntimeError("PyTorch can't see an NVIDIA graphics card")
        device = "cuda"
        model = ChatterboxTurboTTS.from_pretrained(device=device)
    except Exception as exc:  # noqa: BLE001 - reported to the app, which explains it
        send({"fatal": f"{type(exc).__name__}: {exc}"})
        return 1

    conds: dict = {}

    def use(voice: str) -> None:
        if not VOICE_NAME.match(voice):
            raise ValueError(f"bad voice name {voice!r}")
        if voice not in conds:
            pt = home / "conds" / f"{voice}.pt"
            if pt.is_file():
                conds[voice] = Conditionals.load(pt, map_location=device).to(device)
            else:
                model.prepare_conditionals(str(home / "refs" / f"{voice}.wav"))
                pt.parent.mkdir(parents=True, exist_ok=True)
                model.conds.save(pt)
                conds[voice] = model.conds
        model.conds = conds[voice]

    def say(voice: str, text: str):
        use(voice)
        with torch.inference_mode():
            wav = model.generate(text)
        a = wav.squeeze().detach().cpu().numpy().astype(np.float32)
        return (np.clip(a, -1.0, 1.0) * 32767).astype(np.int16)

    if args.prepare:
        done = []
        for ref in sorted((home / "refs").glob("*.wav")):
            try:
                say(ref.stem, TEST_LINE)
                done.append(ref.stem)
            except Exception as exc:  # noqa: BLE001
                send({"fatal": f"{ref.stem}: {type(exc).__name__}: {exc}"})
                return 1
        send({"prepared": done})
        return 0

    try:
        if args.voice:
            say(args.voice, "Hello.")      # the first generation is slow; get it out of the way
    except Exception as exc:  # noqa: BLE001
        send({"fatal": f"{type(exc).__name__}: {exc}"})
        return 1
    # Read stdin only now: on Windows a read waiting on a pipe blocks every other call on that handle,
    # and the model loading above checks stdin, so reading earlier hangs the load.
    threading.Thread(target=reader, name="stdin", daemon=True).start()
    send({"ready": True})

    while True:
        with cv:
            while not pending:
                cv.wait()
            msg = pending.popleft()
        try:
            audio = say(str(msg.get("voice") or args.voice), msg["text"])
            send({"id": msg["id"], "sr": int(model.sr), "audio": base64.b64encode(audio.tobytes()).decode()})
        except Exception as exc:  # noqa: BLE001
            send({"id": msg["id"], "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    sys.exit(main())

"""Test box (until the overlay + orb arrive): type or talk, see how it was understood and what happened.

Typed commands act on the window that was in front *before* you clicked into this box.
Push-to-talk (Ctrl+Space by default) works from any app.
"""

from __future__ import annotations

import json
import queue
import tkinter as tk

from ..app import Companion, Worker
from ..keychain import effective_brain_mode

BG, PANEL, FG, DIM, OK, WARN, BAD, ACCENT = (
    "#0B0F17", "#141A26", "#E6EBF5", "#8792A8", "#45F29A", "#FFB547", "#E0393B", "#38E1FF")
STATE_TEXT = {"idle": "Ready", "listening": "Listening…", "thinking": "Thinking…", "speaking": "Speaking…"}
STATE_COLOUR = {"idle": DIM, "listening": ACCENT, "thinking": "#A47CFF", "speaking": ACCENT}


class DevBox:
    def __init__(self, companion: Companion, voice: bool = True):
        self.c = companion
        self.events: queue.Queue = queue.Queue()
        self.worker = Worker(companion, lambda kind, data: self.events.put((kind, data)))
        companion.subscribe(lambda kind, data: self.events.put(("event", (kind, data))))

        self.root = tk.Tk()
        self.root.title("Companion: test box")
        self.root.configure(bg=BG)
        self.root.geometry("600x440")
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        # -- status row
        status = tk.Frame(self.root, bg=BG)
        status.pack(fill="x", padx=10, pady=(10, 0))
        self.state_lbl = tk.Label(status, text="Starting…", bg=BG, fg=DIM, font=("Segoe UI", 10, "bold"))
        self.state_lbl.pack(side="left")
        self.level = tk.Canvas(status, width=120, height=8, bg=PANEL, highlightthickness=0)
        self.level.pack(side="left", padx=10)
        self.level_bar = self.level.create_rectangle(0, 0, 0, 8, fill=ACCENT, width=0)
        self.hint_lbl = tk.Label(status, text="", bg=BG, fg=DIM, font=("Segoe UI", 9))
        self.hint_lbl.pack(side="right")

        # -- input row
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=10, pady=(8, 4))
        self.entry = tk.Entry(top, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<Up>", self._history_up)
        self.mic_btn = tk.Button(top, text="🎤 Talk", command=self._talk, bg="#1A2232", fg=FG, relief="flat", padx=10)
        self.mic_btn.pack(side="left", padx=(6, 0))
        tk.Button(top, text="Run", command=self._submit, bg="#1A2232", fg=FG, relief="flat",
                  padx=12).pack(side="left", padx=(6, 0))

        # -- options row
        opts = tk.Frame(self.root, bg=BG)
        opts.pack(fill="x", padx=10)
        self.dry = tk.BooleanVar(value=False)
        self.ontop = tk.BooleanVar(value=True)
        self.speak = tk.BooleanVar(value=companion.settings.get("voice.reply") != "text")
        for text, var, cmd in (("Dry run", self.dry, None), ("Stay on top", self.ontop, self._toggle_top),
                               ("Speak replies", self.speak, self._toggle_speak)):
            tk.Checkbutton(opts, text=text, variable=var, command=cmd, bg=BG, fg=DIM, selectcolor=BG,
                           activebackground=BG, activeforeground=FG).pack(side="left")
        tk.Button(opts, text="Undo last", command=lambda: self._run("undo"), bg="#1A2232", fg=FG,
                  relief="flat", padx=10).pack(side="right")

        # -- log
        self.log = tk.Text(self.root, bg=BG, fg=FG, relief="flat", wrap="word", font=("Consolas", 10),
                           state="disabled")
        self.log.pack(fill="both", expand=True, padx=10, pady=10)
        for tag, colour in (("dim", DIM), ("ok", OK), ("warn", WARN), ("bad", BAD), ("you", FG), ("said", ACCENT)):
            self.log.tag_configure(tag, foreground=colour)

        self.history: list[str] = []
        self._hist_i = 0
        self.voice = None
        mode = effective_brain_mode(companion.settings.get("brain.mode"))
        self._write(f"Brain: {mode}. Loading your app list…\n", "dim")
        self.worker.start()
        self.worker.submit("load_apps")
        if voice:
            self._start_voice()
        self._set_state("idle")
        self.root.after(30, self._poll)
        self.entry.focus_set()

    # ---------------------------------------------------------------- voice
    def _start_voice(self) -> None:
        try:
            from ..voice.controller import VoiceController
        except Exception as exc:
            self._write(f"Voice unavailable: {exc}\n", "bad")
            self.mic_btn.configure(state="disabled")
            return
        put = self.events.put
        self.voice = VoiceController(
            self.c, lambda text, meta: self.worker.submit("command", (text, False, meta)),
            on_state=lambda s: put(("voice_state", s)),
            on_transcript=lambda t, conf: put(("transcript", (t, conf))),
            on_level=lambda v: put(("level", v)),
            on_notice=lambda m: put(("notice", m)))
        self.voice.start()
        if self.voice.hotkey_label:
            self.hint_lbl.configure(text=f"Push to talk: {self.voice.hotkey_label} (from any app)")

    def _talk(self) -> None:
        if self.voice:
            self.voice.trigger("button")

    def _set_state(self, state: str) -> None:
        self.state_lbl.configure(text=STATE_TEXT.get(state, state), fg=STATE_COLOUR.get(state, DIM))
        self.mic_btn.configure(text="■ Stop" if state == "listening" else "🎤 Talk")

    def _set_level(self, v: float) -> None:
        self.level.coords(self.level_bar, 0, 0, int(120 * max(0.0, min(1.0, v))), 8)

    # ---------------------------------------------------------------- ui
    def _toggle_top(self):
        self.root.attributes("-topmost", self.ontop.get())

    def _toggle_speak(self):
        self.c.settings.update({"voice.reply": "voice" if self.speak.get() else "text"}, source="settings_ui")

    def _history_up(self, _e=None):
        if self.history:
            self._hist_i = (self._hist_i - 1) % len(self.history)
            self.entry.delete(0, "end")
            self.entry.insert(0, self.history[self._hist_i])

    def _submit(self, _e=None):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self.history.append(text)
        self._hist_i = len(self.history)
        self._run(text)

    def _run(self, text: str):
        self._write(f"> {text}\n", "you")
        self.worker.submit("command", (text, self.dry.get(), {"input_mode": "text"}))

    def _write(self, text: str, tag: str = "dim"):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self):
        level = None
        try:
            for _ in range(200):
                kind, data = self.events.get_nowait()
                if kind == "level":
                    level = data          # only draw the latest level
                else:
                    self._show(kind, data)
        except queue.Empty:
            pass
        if level is not None:
            self._set_level(level)
        self.root.after(30, self._poll)

    def _show(self, kind, data):
        if kind == "apps_loaded":
            self._write(f"Ready. {data} apps indexed. Type, or press the hotkey and talk. Try: open spotify · "
                        f"volume 30 · minimise this and put it on the left\n", "dim")
        elif kind == "voice_state":
            self._set_state(data)
        elif kind == "transcript":
            text, conf = data
            self._write(f"🎤 {text}", "said")
            self._write(f"   ({conf:.0%} sure)\n", "dim")
        elif kind == "notice":
            self._write(f"  · {data}\n", "warn")
        elif kind == "result":
            route, out, meta = data
            if route.is_action:
                slots = json.dumps(route.to_dict()["slots"], ensure_ascii=False)
                self._write(f"  → {route.intent} ({route.confidence:.2f}) {slots}\n", "dim")
            else:
                self._write(f"  → to Claude: {route.reason}\n", "dim")
            if out is not None:
                tag = "ok" if out.status == "done" and out.verified else "warn" if out.status in (
                    "done", "needs_attention", "needs_claude") else "bad"
                mark = "✓" if tag == "ok" else "?" if out.status == "done" else "!"
                self._write(f"  {mark} {out.message}\n", tag)
                if out.detail:
                    self._write(f"    {out.detail}\n", "dim")
                if self.voice:
                    self.voice.on_outcome(route, out, meta)
        elif kind == "event" and data[0] == "timer":
            self._write(f"⏰ {data[1]}\n", "warn")
            self.root.bell()
            if self.voice:
                self.voice.say(data[1] if data[1] != "Timer" else "Time's up.")
        elif kind == "error":
            self._write(f"  ! {data}\n", "bad")

    def _close(self):
        if self.voice:
            self.voice.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    from ..platform.windows.win32 import enable_dpi_awareness
    enable_dpi_awareness()
    DevBox(Companion()).run()


if __name__ == "__main__":
    main()

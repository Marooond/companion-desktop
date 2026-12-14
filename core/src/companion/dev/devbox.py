"""Phase 1 test box: type a command, see how it was routed and what happened.

Your commands act on the window that was in front *before* you clicked into this box.
"""

from __future__ import annotations

import json
import queue
import tkinter as tk
from tkinter import ttk

from ..app import Companion, Worker
from ..keychain import effective_brain_mode

BG, FG, DIM, OK, WARN, BAD = "#0B0F17", "#E6EBF5", "#8792A8", "#45F29A", "#FFB547", "#FF5C5C"


class DevBox:
    def __init__(self, companion: Companion):
        self.c = companion
        self.events: queue.Queue = queue.Queue()
        self.worker = Worker(companion, lambda kind, data: self.events.put((kind, data)))
        companion.subscribe(lambda kind, data: self.events.put(("event", (kind, data))))

        self.root = tk.Tk()
        self.root.title("Companion: test box")
        self.root.configure(bg=BG)
        self.root.geometry("560x380")
        self.root.attributes("-topmost", True)

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=10, pady=(10, 4))
        self.entry = tk.Entry(top, bg="#141A26", fg=FG, insertbackground=FG, relief="flat",
                              font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<Up>", self._history_up)
        tk.Button(top, text="Run", command=self._submit, bg="#1A2232", fg=FG, relief="flat",
                  padx=12).pack(side="left", padx=(6, 0))

        opts = tk.Frame(self.root, bg=BG)
        opts.pack(fill="x", padx=10)
        self.dry = tk.BooleanVar(value=False)
        self.ontop = tk.BooleanVar(value=True)
        for text, var, cmd in (("Dry run (route only, do nothing)", self.dry, None),
                               ("Stay on top", self.ontop, self._toggle_top)):
            tk.Checkbutton(opts, text=text, variable=var, command=cmd, bg=BG, fg=DIM, selectcolor=BG,
                           activebackground=BG, activeforeground=FG).pack(side="left")
        tk.Button(opts, text="Undo last", command=lambda: self._run("undo"), bg="#1A2232", fg=FG,
                  relief="flat", padx=10).pack(side="right")

        self.log = tk.Text(self.root, bg=BG, fg=FG, relief="flat", wrap="word", font=("Consolas", 10),
                           state="disabled")
        self.log.pack(fill="both", expand=True, padx=10, pady=10)
        for tag, colour in (("dim", DIM), ("ok", OK), ("warn", WARN), ("bad", BAD), ("you", FG)):
            self.log.tag_configure(tag, foreground=colour)

        self.history: list[str] = []
        self._hist_i = 0
        mode = effective_brain_mode(companion.settings.get("brain.mode"))
        self._write(f"Brain: {mode}. Loading your app list…\n", "dim")
        self.worker.start()
        self.worker.submit("load_apps")
        self.root.after(50, self._poll)
        self.entry.focus_set()

    # ---------------------------------------------------------------- ui
    def _toggle_top(self):
        self.root.attributes("-topmost", self.ontop.get())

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
        self.worker.submit("command", (text, self.dry.get()))

    def _write(self, text: str, tag: str = "dim"):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                self._show(kind, data)
        except queue.Empty:
            pass
        self.root.after(50, self._poll)

    def _show(self, kind, data):
        if kind == "apps_loaded":
            self._write(f"Ready. {data} apps indexed. Try: open spotify · volume 30 · snap left · "
                        f"minimise this and put it on the left\n", "dim")
        elif kind == "result":
            route, out = data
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
        elif kind == "event" and data[0] == "timer":
            self._write(f"⏰ {data[1]}\n", "warn")
            self.root.bell()
        elif kind == "error":
            self._write(f"  ! {data}\n", "bad")

    def run(self):
        self.root.mainloop()


def main():
    from ..platform.windows.win32 import enable_dpi_awareness
    enable_dpi_awareness()
    DevBox(Companion()).run()


if __name__ == "__main__":
    main()

"""Command line.

  companion                 open the test box (default)
  companion route "text"    show how the router reads a command (does nothing)
  companion run "text"      route and execute one command
  companion repl            type commands in the terminal
  companion apps            list the apps the router knows
  companion monitors        list monitors as Windows reports them
  companion bench [folder]  play recordings through the real pipeline and time it (nothing on the PC is touched)
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings

# the 'wmi' package (used for brightness) has old escape sequences that warn on import
warnings.filterwarnings("ignore", category=SyntaxWarning)


def _companion():
    from .app import Companion
    from .platform.windows import init_thread
    from .platform.windows.win32 import enable_dpi_awareness
    enable_dpi_awareness()
    init_thread()
    c = Companion()
    c.load_apps()
    return c


def _print_outcome(route, out) -> None:
    print(json.dumps(route.to_dict(), indent=2, ensure_ascii=False))
    if out is not None:
        print(f"[{out.status}{'' if out.verified else ', unverified'}] {out.message}")
        if out.detail:
            print("  " + out.detail)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="companion", description="Desktop assistant")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("devbox", help="the test box (type or talk)")
    core = sub.add_parser("core", help="background process for the overlay (JSON lines on stdin/stdout)")
    core.add_argument("--no-voice", action="store_true", help="no microphone, speech or global hotkeys")
    for name in ("route", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("text", nargs="+")
    sub.add_parser("repl")
    sub.add_parser("apps")
    sub.add_parser("monitors")
    be = sub.add_parser("bench", help="time the voice pipeline on recordings; touches nothing on the PC")
    be.add_argument("folder", nargs="?", help="WAV files, 16-bit mono (default: phrases from Windows' own voice)")
    be.add_argument("--repeat", type=int, default=5)
    inst = sub.add_parser("install", help="add the app to your Start menu and desktop (build it first)")
    inst.add_argument("--no-desktop", action="store_true", help="Start menu only")
    sub.add_parser("uninstall", help="remove the app and its shortcuts")
    vo = sub.add_parser("voices", help="the optional Scottish and Irish voices (NVIDIA GPU, about 9 GB)")
    vo.add_argument("action", choices=("status", "install", "remove"))
    args = p.parse_args(argv)

    if args.cmd == "voices":
        return _voices(args.action)

    if args.cmd == "bench":
        from .dev.bench import main as bench_main
        return bench_main(args.folder, args.repeat)

    if args.cmd in ("install", "uninstall"):
        from .install import InstallError, install, uninstall
        try:
            for line in (install(desktop=not args.no_desktop) if args.cmd == "install" else uninstall()):
                print(line)
        except InstallError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0

    if args.cmd == "core":
        from .shell_bridge import serve
        return serve(voice=not args.no_voice)

    if args.cmd in (None, "devbox"):
        from .dev.devbox import main as devbox_main
        devbox_main()
        return 0

    c = _companion()
    if args.cmd == "route":
        _print_outcome(c.route(" ".join(args.text)), None)
    elif args.cmd == "run":
        _print_outcome(*c.handle(" ".join(args.text)))
    elif args.cmd == "repl":
        print("Type a command (Ctrl+C to quit). Prefix with ? to only see the routing.")
        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if line:
                dry = line.startswith("?")
                _print_outcome(*c.handle(line.lstrip("?").strip(), dry_run=dry))
    elif args.cmd == "apps":
        for a in sorted(c.apps, key=lambda a: a.name.lower()):
            print(f"{a.name:40} {a.exe or a.app_id}")
    elif args.cmd == "monitors":
        from .platform.base import number_monitors
        for i, m in enumerate(number_monitors(c.platform.monitors(), c.settings.get("monitors.main")), 1):
            print(f"{i}  {m.device:14} primary={m.primary!s:5} {m.rect}")
    return 0


def _voices(action: str) -> int:
    from .voice import accents
    if action == "install":
        try:
            accents.install(lambda text: print(text, flush=True))
        except OSError as exc:
            print(exc, file=sys.stderr)
            return 1
    elif action == "remove":
        accents.remove()
        print("Removed.")
    else:
        ok, why = accents.available()
        done = [v.name + " (" + v.accent + ")" for v in accents.voices() if accents.installed(v.id)]
        print(f"Installed: {', '.join(done)}" if done else f"Not installed. {why}")
        print(f"Folder: {accents.home()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

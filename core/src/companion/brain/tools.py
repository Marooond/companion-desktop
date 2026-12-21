"""Runs the steps of Claude's plans (prompts/tools.md) through the same actions the router uses, so
every step is verified and undoable in the same way.

The confirmation gate is checked by the executor before anything here runs: sensitive tools
(sending, paying, deleting...) never reach this file without a Review-card token.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any, Callable

from ..executor.actions import Actions, resolve_monitor
from ..executor.outcome import NEEDS_CONFIRMATION, REFUSED, Outcome, UndoStep, done, failed
from ..router.catalog import Catalog, resolve_target
from ..settings.schema import SettingError, validate
from ..settings.store import LockedSettingError, is_locked

SOURCE = "claude"

# what Claude may change with settings.update (SPEC Part C §10); everything else is for Settings
CLAUDE_WRITABLE = ("voice.", "orb.", "message_box.", "personality.", "apps.", "monitors.aliases",
                   "assistant.name")

SETTINGS_SECTIONS = ("assistant", "mic", "voice", "orb", "box", "personality", "brain", "monitors",
                     "safety", "vault", "apps", "research", "performance")

NOT_YET = ("browser.get_dom", "browser.select",
           "browser.upload_file", "browser.download", "browser.run_js", "browser.screenshot",
           "email.", "calendar.", "file.", "shell.", "clipboard.", "memory.", "macro.", "vault.",
           "password_manager.",
           "app.install", "app.uninstall", "screen.read_text")

# Claude's own server tools, if it puts them in a plan by mistake: they run during its reply, not here
SERVER_SIDE = {"web.fetch": "web_fetch", "web.capture_proof": "the research card", "web_search": "web_search",
               "web_fetch": "web_fetch"}

# observation tools: their result goes back to Claude instead of being an action
OBSERVE = frozenset({"screen.look", "browser.get_form", "screen.elements", "screen.marks", "browser.tabs",
                     "browser.read", "browser.facts", "browser.compare_tabs"})


@dataclass
class StepResult:
    outcome: Outcome
    image_jpeg: bytes | None = None      # for screen.look
    observation: str = ""                # for browser.get_form: what the page shows, as data


class BadArgs(ValueError):
    pass


def _str(args: dict, key: str, required: bool = True) -> str | None:
    v = args.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise BadArgs(f"needs '{key}'")
        return None
    if not isinstance(v, (str, int, float)):
        raise BadArgs(f"'{key}' should be text")
    return str(v).strip()


def _int(args: dict, key: str, lo: int, hi: int, required: bool = False) -> int | None:
    v = args.get(key)
    if v is None:
        if required:
            raise BadArgs(f"needs '{key}'")
        return None
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        raise BadArgs(f"'{key}' should be a number") from None
    return max(lo, min(hi, n))


def _choice(args: dict, key: str, options: tuple[str, ...], default: str | None = None) -> str:
    v = str(args.get(key) or default or "").strip().lower()
    if v not in options:
        raise BadArgs(f"'{key}' should be one of {', '.join(options)}")
    return v


class PlanTools:
    def __init__(self, actions: Actions, settings, catalog: Callable[[], Catalog], *,
                 undo_last: Callable[[], Outcome], on_event: Callable[[str, Any], None]):
        self.a = actions
        self.p = actions.p
        self.settings = settings
        self.catalog = catalog
        self.undo_last = undo_last
        self.on_event = on_event

    @staticmethod
    def not_available(tool: str) -> bool:
        return any(tool == p or (p.endswith(".") and tool.startswith(p)) for p in NOT_YET)

    def run(self, tool: str, args: dict) -> StepResult:
        if tool in SERVER_SIDE:
            return StepResult(failed(f"{tool} isn't a plan step: use {SERVER_SIDE[tool]} while you answer."))
        if self.not_available(tool):
            return StepResult(failed(f"I can't do that yet ({tool} isn't available in this version)."))
        handler = getattr(self, "t_" + tool.replace(".", "_"), None)
        if handler is None:
            return StepResult(failed(f"I don't have a tool called {tool}."))
        try:
            res = handler(dict(args or {}))
        except BadArgs as exc:
            return StepResult(failed(f"{tool} {exc}."))
        return res if isinstance(res, StepResult) else StepResult(res)

    # ------------------------------------------------------------------ apps & web
    def _resolve_app(self, name: str):
        targets = resolve_target(name, self.catalog())
        return targets[0] if targets else None

    def t_app_launch(self, args: dict) -> Outcome:
        name = _str(args, "name")
        t = self._resolve_app(name)
        if t is None:
            return failed(f"I couldn't find an app called {name}.")
        if t.kind == "app":
            return self.a.run("open_app", {"app": t.app.name})
        url = t.url if t.kind == "url" else t.site.url
        return self.a.run("open_site", {"url": url, "site": t.key,
                                        "title_hint": "" if t.kind == "url" else t.site.title_hint})

    def t_app_quit(self, args: dict) -> Outcome:
        name = _str(args, "name")
        t = self._resolve_app(name)
        if t is None or t.kind != "app":
            return failed(f"I couldn't find an app called {name}.")
        return self.a.run("close", {"window": "app", "app": t.app.name})

    def t_browser_open(self, args: dict) -> Outcome:
        url = _str(args, "url")
        if not url.lower().startswith(("http://", "https://")):
            if "://" in url or " " in url or "." not in url:
                return failed("That doesn't look like a web address.")
            url = "https://" + url
        return self.a.run("open_site", {"url": url, "site": url.split("/")[2], "title_hint": ""})

    def t_web_search(self, args: dict) -> Outcome:
        return self.a.run("quick_search", {"query": _str(args, "query")})

    # ------------------------------------------------------------------ media
    def t_media_play(self, args: dict) -> Outcome:
        query = _str(args, "query")
        where = str(args.get("where") or "").lower()
        intent = {"youtube": "play_youtube", "spotify": "play_spotify"}.get(where, "play_default")
        return self.a.run(intent, {"query": query})

    def t_media_control(self, args: dict) -> Outcome:
        action = _choice(args, "action", ("play", "pause", "next", "previous", "mute", "unmute"))
        return self.a.run("media", {"action": action})

    def t_media_volume(self, args: dict) -> Outcome:
        level, change = _int(args, "level", 0, 100), _int(args, "change", -100, 100)
        if level is not None:
            return self.a.run("media", {"action": "volume_set", "level": level})
        if change is not None:
            return self.a.run("media", {"action": "volume_step", "delta": change})
        raise BadArgs("needs 'level' or 'change'")

    # ------------------------------------------------------------------ windows
    def _window(self, args: dict) -> dict:
        app = _str(args, "app", required=False)
        if not app:
            return {"window": "active"}
        t = self._resolve_app(app)
        if t is None or t.kind != "app":
            raise BadArgs(f"couldn't find an app called {app}")
        return {"window": "app", "app": t.app.name}

    def t_window_focus(self, args: dict) -> Outcome:
        return self.t_app_launch({"name": _str(args, "app")})

    def t_window_move(self, args: dict) -> Outcome:
        ref = _str(args, "monitor").lower()
        aliases = self.settings.get("monitors.aliases") or {}
        if ref not in ("main", "left", "right", "other", "current") and not ref.isdigit():
            match = next((name for name in aliases if name.lower() == ref), None)
            if match is None:
                return failed(f"I don't know a monitor called {ref}.")
            ref = "alias:" + match
        return self.a.run("window_move", {"monitor": ref, **self._window(args)})

    def t_window_snap(self, args: dict) -> Outcome:
        pos = _choice(args, "position", ("left", "right", "top", "bottom", "top-left", "top-right",
                                         "bottom-left", "bottom-right"))
        return self.a.run("window_snap", {"mode": pos, **self._window(args)})

    def t_window_split(self, args: dict) -> Outcome:
        return self.a.run("window_snap", {"mode": "split"})

    def t_window_state(self, args: dict) -> Outcome:
        state = _choice(args, "state", ("minimise", "maximise", "restore"))
        return self.a.run("window_state", {"state": state, **self._window(args)})

    def t_window_show_desktop(self, args: dict) -> Outcome:
        return self.a.run("window_state", {"state": "show_desktop"})

    def t_window_close(self, args: dict) -> Outcome:
        return self.a.run("close", self._window(args))

    def t_window_layout(self, args: dict) -> Outcome:
        action = _choice(args, "action", ("save", "restore"))
        return self.a.run("layout", {"action": action, "name": _str(args, "name").lower()})

    # ------------------------------------------------------------------ keyboard & mouse
    def t_input_hotkey(self, args: dict) -> Outcome:
        keys = args.get("keys")
        if isinstance(keys, str):
            keys = [k for k in keys.replace(" ", "").split("+") if k]
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
            raise BadArgs("needs 'keys' as a list, like [\"ctrl\", \"t\"]")
        keys = [k.strip().lower() for k in keys]
        fixes = {"control": "ctrl", "escape": "esc", "return": "enter", "windows": "win", "cmd": "win",
                 "del": "delete", "pgup": "pageup", "pgdn": "pagedown", "arrowup": "up", "arrowdown": "down",
                 "arrowleft": "left", "arrowright": "right"}
        keys = [fixes.get(k, k) for k in keys]
        try:
            from ..platform.windows.win32 import vk_for
            for k in keys:
                vk_for(k)
        except ImportError:
            pass
        except ValueError as exc:
            raise BadArgs(str(exc)) from None
        return self.a.run("input", {"action": "keys", "keys": keys, "label": "+".join(keys)})

    def t_input_type(self, args: dict) -> Outcome:
        text = args.get("text")
        if not isinstance(text, str) or not text:
            raise BadArgs("needs 'text'")
        if "{{vault:" in text:
            return failed("Saved details only go into web forms, with browser.fill_field, so they show on a "
                          "Review card.")
        return self.a.run("input", {"action": "type", "text": text[:5000]})

    def t_input_click(self, args: dict) -> Outcome:
        button = _choice(args, "button", ("left", "right"), default="left")
        return self.a.run("input", {"action": "click", "button": button, "double": args.get("double") is True})

    def t_input_scroll(self, args: dict) -> Outcome:
        direction = _choice(args, "direction", ("up", "down", "left", "right"))
        amount = _int(args, "amount", 1, 20) or 5
        return self.a.run("input", {"action": "scroll", "direction": direction, "amount": amount})

    # ------------------------------------------------------------------ system
    def t_system_lock(self, args: dict) -> Outcome:
        return self.a.run("system", {"action": "lock"})

    def t_system_radio(self, args: dict) -> Outcome:
        radio = _choice(args, "radio", ("wifi", "bluetooth"))
        if not isinstance(args.get("on"), bool):
            raise BadArgs("needs 'on' as true or false")
        return self.a.run("system", {"action": "radio", "radio": radio, "on": args["on"]})

    def t_system_brightness(self, args: dict) -> Outcome:
        level, change = _int(args, "level", 0, 100), _int(args, "change", -100, 100)
        if level is not None:
            return self.a.run("system", {"action": "brightness_set", "level": level})
        if change is not None:
            return self.a.run("system", {"action": "brightness_step", "delta": change})
        raise BadArgs("needs 'level' or 'change'")

    def t_timer_start(self, args: dict) -> Outcome:
        seconds = _int(args, "seconds", 1, 7 * 24 * 3600, required=True)
        label = (_str(args, "label", required=False) or "Timer")[:80]
        return self.a.run("timer", {"seconds": seconds, "label": label})

    # ------------------------------------------------------------------ screen
    def t_screen_capture(self, args: dict) -> Outcome:
        target = _choice(args, "target", ("window", "monitor", "all"), default="monitor")
        monitor = _str(args, "monitor", required=False)
        return self.a.run("screenshot", {"target": target, "monitor": (monitor or "current").lower()})

    def t_screen_look(self, args: dict) -> StepResult:
        grab = getattr(self.p, "capture_jpeg", None)
        if grab is None:
            return StepResult(failed("I can't look at the screen here."))
        ref = (_str(args, "monitor", required=False) or "current").lower()
        active = self.p.active_window()
        current = self.p.window_monitor(active) if active else self.p.cursor_monitor()
        mon, err = resolve_monitor(ref, self.p.monitors(), current, self.settings)
        if mon is None:
            return StepResult(failed(err))
        try:
            jpeg = grab(mon.rect)
        except Exception as exc:
            return StepResult(failed("I couldn't take a look at the screen.", repr(exc)))
        from ..perception.marks import MAX_SIDE, scale_for
        self.a.pointer.remember_view(mon.rect, scale_for(mon.rect, MAX_SIDE))     # points are read off it
        return StepResult(done("Looked at the screen.", verified=True), image_jpeg=jpeg)

    # ------------------------------------------------------------------ pointing (what's on screen)
    @staticmethod
    def _target(args: dict):
        target = args.get("target", args.get("id"))
        if target is None:
            raise BadArgs("needs 'target': an id like e12, or a selector such as {\"row\": 2, \"col\": 3}")
        if not isinstance(target, (str, dict)):
            raise BadArgs("'target' should be an id or a selector object")
        return target

    def t_screen_elements(self, args: dict) -> StepResult:
        out, text = self.a.pointer.look(find=_str(args, "find", required=False) or "")
        return StepResult(out, observation=text)

    def t_screen_marks(self, args: dict) -> StepResult:
        out, jpeg, text = self.a.pointer.marks_picture(zoom=_str(args, "zoom", required=False))
        return StepResult(out, image_jpeg=jpeg, observation=text)

    def t_ui_click_element(self, args: dict) -> Outcome:
        button = _choice(args, "button", ("left", "right", "middle"), default="left")
        return self.a.pointer.click(self._target(args), button, args.get("double") is True)

    def t_ui_hover(self, args: dict) -> Outcome:
        return self.a.pointer.hover(self._target(args))

    def t_ui_scroll_element(self, args: dict) -> Outcome:
        direction = _choice(args, "direction", ("up", "down", "left", "right"))
        return self.a.pointer.scroll(self._target(args), direction, _int(args, "amount", 1, 20) or 3)

    def t_ui_highlight(self, args: dict) -> Outcome:
        return self.a.pointer.highlight(self._target(args))

    def t_input_click_at(self, args: dict) -> Outcome:
        button = _choice(args, "button", ("left", "right", "middle"), default="left")
        return self.a.pointer.click_at({"x": args.get("x"), "y": args.get("y")}, button, args.get("double") is True)

    def t_input_drag(self, args: dict) -> Outcome:
        src, dst = args.get("from"), args.get("to")
        if src is None or dst is None:
            raise BadArgs("needs 'from' and 'to' (ids, selectors or {x, y} points)")
        return self.a.pointer.drag(src, dst)

    # ------------------------------------------------------------------ the browser (helper or UIA)
    def t_browser_tabs(self, args: dict) -> StepResult:
        out, text = self.a.pages.tabs()
        return StepResult(out, observation=text)

    def t_browser_switch_tab(self, args: dict) -> Outcome:
        return self.a.pages.switch(_str(args, "tab"))

    def t_browser_close_tab(self, args: dict) -> Outcome:
        return self.a.pages.close(_str(args, "tab", required=False))

    def t_browser_back(self, args: dict) -> Outcome:
        return self.a.pages.navigate("back")

    def t_browser_forward(self, args: dict) -> Outcome:
        return self.a.pages.navigate("forward")

    def t_browser_reload(self, args: dict) -> Outcome:
        return self.a.pages.navigate("reload")

    def t_browser_scroll(self, args: dict) -> Outcome:
        direction = _choice(args, "direction", ("up", "down", "left", "right"), default="down")
        amount = str(args.get("amount") or "page").strip().lower()
        if amount not in ("bit", "page", "top", "bottom"):
            n = _int(args, "amount", 1, 10)
            amount = str(n) if n else "page"
        return self.a.pages.scroll(direction, amount)

    def t_browser_find(self, args: dict) -> Outcome:
        return self.a.pages.find(_str(args, "text")[:100])

    def t_browser_read(self, args: dict) -> StepResult:
        out, text = self.a.pages.read(_int(args, "max", 500, 20000) or 6000)
        return StepResult(out, observation=text)

    def t_browser_facts(self, args: dict) -> StepResult:
        out, text = self.a.pages.facts()
        return StepResult(out, observation=text)

    def t_browser_compare_tabs(self, args: dict) -> StepResult:
        tabs = args.get("tabs")
        if tabs is not None and not (isinstance(tabs, list) and all(isinstance(t, (str, int)) for t in tabs)):
            raise BadArgs("'tabs' should be a list of tab ids such as [\"t1\", \"t3\"]")
        out, text = self.a.pages.compare([str(t) for t in tabs] if tabs else None)
        return StepResult(out, observation=text)

    def t_browser_dismiss_cookies(self, args: dict) -> Outcome:
        return self.a.pages.cookies()

    # ------------------------------------------------------------------ web forms
    def t_browser_get_form(self, args: dict) -> StepResult:
        form, err = self.a.forms.read()
        if form is None:
            return StepResult(failed(err))
        n = len(form.fields)
        return StepResult(done(f"Read the form ({n} field{'s' if n != 1 else ''}).", verified=True),
                          observation=self.a.forms.describe(form))

    def t_browser_fill_field(self, args: dict) -> Outcome:
        ref = _str(args, "field")
        if "value" not in args:
            raise BadArgs("needs 'value'")
        source = str(args.get("source") or "said").strip().lower()
        return self.a.forms.fill(ref, args["value"], source=source)

    def t_browser_click(self, args: dict) -> Outcome:
        return self.a.forms.press(_str(args, "button"))

    def t_ui_review_card(self, args: dict) -> Outcome:
        notes = args.get("notes")
        if notes is not None and not (isinstance(notes, list) and all(isinstance(n, str) for n in notes)):
            raise BadArgs("'notes' should be a list of short lines")
        total = _str(args, "total", required=False) or ""
        out = self.a.forms.show_card(submit=_str(args, "submit", required=False) or "", notes=notes, total=total)
        if out.status == NEEDS_CONFIRMATION:      # the card is up: this step did its job
            return done("The Review card is showing. Waiting for the user to confirm or cancel.", verified=True)
        return out

    def t_ui_show_card(self, args: dict) -> Outcome:
        """The card: info, compare or research. Research sources arrive marked `seen` by the brain
        (opened in this search)."""
        return self.a.cards.show(args)

    def t_browser_submit(self, args: dict) -> Outcome:
        """Reached only through the executor's gate, with a token from a Confirm click."""
        return self.a.forms.submit(args)

    # ------------------------------------------------------------------ settings & undo
    def t_settings_update(self, args: dict) -> Outcome:
        changes = args.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise BadArgs("needs 'changes'")
        for key in changes:
            if is_locked(key) or not any(key == p.rstrip(".") or key.startswith(p) for p in CLAUDE_WRITABLE):
                return Outcome(REFUSED, "That one's locked. Change it in Settings.", False, detail=f"{key} refused")
        try:
            clean = validate(changes, self.settings.get)
            before = {k: self.settings.get(k) for k in clean}
            self.settings.update(clean, source=SOURCE)
        except (SettingError, LockedSettingError) as exc:
            return failed(str(exc))
        self.on_event("settings_changes", clean)

        def undo():
            self.settings.update(before, source=SOURCE)
            self.on_event("settings_changes", before)
            return done("Changed it back.")
        return done("Done.", verified=all(self.settings.get(k) == v for k, v in clean.items()),
                    undo=UndoStep("change the settings back", undo))

    def t_ui_open_settings(self, args: dict) -> Outcome:
        section = str(args.get("section") or "").strip().lower()
        if section and section not in SETTINGS_SECTIONS:
            section = ""
        self.on_event("open_settings", section)
        return done("Opening Settings.", verified=False)

    def t_log_undo(self, args: dict) -> Outcome:
        return self.undo_last()


def image_block(jpeg: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(jpeg).decode("ascii")}}

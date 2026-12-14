"""Claude as the assistant's brain for everything the router can't do (SPEC Parts A and C).

One request per command, built fresh each time: the fixed system prompt (cached), then the live
context and what the user said. Claude replies with a JSON plan; the executor runs it step by step.
If Claude asks to look at the screen, or a step fails, the results go back for one more round, up to
MAX_ROUNDS. Haiku answers first; its "escalate" flag reruns the request on the stronger model.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from .. import keychain
from ..executor.outcome import (DONE, FAILED, NEEDS_CLAUDE, NEEDS_CONFIRMATION, REFUSED, Outcome, UndoStep, done,
                                failed)
from ..router import RouteResult
from . import context as ctxmod
from .prompt import system_prompt, tools_reference
from .reply import Reply, ReplyError, SpeakWatcher, parse, plain_block
from .tools import OBSERVE, StepResult, image_block
from .usage import Usage

MAX_ROUNDS = 4
MAX_TOKENS = 8000
QUESTION = "question"          # Outcome status: Claude asked something back
EFFORT = {"claude-haiku-5-5": "low"}   # quick plans; the stronger models think a little more
DEFAULT_EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_SERVER_FALLBACK = ("claude-haiku-5-5",)
MAX_RESUMES = 3                # a long search can pause the turn; resume it at most this often

# Research (SPEC Part C §7): Anthropic runs these on its servers. Results come straight back to Claude
# ("direct"), which is quicker than letting it filter them with code first. Searches cost $10 per
# 1,000 on top of tokens, so each request may make only a few.
WEB_TOOLS = [
    {"type": "web_search_20260318", "name": "web_search", "max_uses": 5, "allowed_callers": ["direct"]},
    {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 4, "allowed_callers": ["direct"],
     "max_content_tokens": 12000, "citations": {"enabled": True}},
]
SERVER_BLOCKS = ("server_tool_use", "web_search_tool_result", "web_fetch_tool_result")


@dataclass
class BrainContext:
    """What the brain needs from the executor for one request."""
    platform: Any
    run_step: Callable[[str, dict], StepResult]       # goes through the confirmation gate
    last_actions: list[str] = field(default_factory=list)
    on_speak: Callable[[str], None] = lambda text: None
    vault_keys: list[str] = field(default_factory=list)
    default_browser: str | None = None
    pointer: str = ""                    # last_elements / last_target, while they still describe the screen


class BrainError(Exception):
    """A failure with a message fit to show and say."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


def _client_error(exc: Exception) -> BrainError:
    import anthropic
    detail = f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"
    rid = getattr(getattr(exc, "response", None), "headers", {}).get("request-id") if hasattr(exc, "response") else None
    if rid:
        detail += f" (request {rid})"
    if isinstance(exc, anthropic.AuthenticationError):
        return BrainError("Claude didn't accept your API key. Check it in Settings → Brain.", detail)
    if isinstance(exc, anthropic.PermissionDeniedError):
        return BrainError("Your API key isn't allowed to use that model. Try another in Settings → Brain.", detail)
    if isinstance(exc, anthropic.NotFoundError):
        return BrainError("Claude couldn't find that model. Pick another in Settings → Brain.", detail)
    if isinstance(exc, anthropic.RateLimitError):
        return BrainError("Claude is busy for your account right now. Try again in a minute.", detail)
    if isinstance(exc, anthropic.BadRequestError):
        text = str(getattr(exc, "message", exc)).lower()
        if "credit" in text or "billing" in text:
            return BrainError("Your Anthropic account is out of credit. Top it up at console.anthropic.com.", detail)
        if "web search" in text or "web fetch" in text or "web_search" in text or "web_fetch" in text:
            return BrainError("Web search is turned off for your Anthropic organisation, so I can't look things "
                              "up. An admin can turn it on in the Claude Console under Capabilities.", detail)
        return BrainError("Claude couldn't take that request. It's been logged.", detail)
    if isinstance(exc, anthropic.APIStatusError):
        return BrainError("Claude is having trouble right now. Try again shortly.", detail)
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return BrainError("I can't reach Claude. Check your internet connection.", detail)
    return BrainError("Something went wrong talking to Claude. It's been logged.", detail)


def describe_result(i: int, tool: str, res: StepResult) -> str:
    o = res.outcome
    flag = " (verified)" if o.verified and o.status == DONE else ""
    extra = f" [{o.detail}]" if o.detail and o.status != DONE else ""
    line = f"{i}. {tool} → {o.status}: {o.message}{flag}{extra}"
    return line + ("\n" + res.observation if res.observation else "")


def check_key(key: str, *, factory: Callable[[str], Any] | None = None) -> str:
    """Ask Anthropic whether a key works, with a free call (looking up a model). Returns 'ok',
    'bad' (refused: don't save it) or 'unknown' (couldn't reach Anthropic: save it anyway)."""
    import anthropic
    try:
        client = (factory or (lambda k: anthropic.Anthropic(api_key=k, max_retries=0, timeout=8.0)))(key)
        client.models.retrieve("claude-haiku-5-5")
        return "ok"
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return "bad"
    except anthropic.AnthropicError:
        return "unknown"


def _get(obj, name: str, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


def norm_url(url: str) -> str:
    """For matching a card's source against the pages Claude saw: no scheme, www., fragment or
    trailing slash."""
    u = str(url or "").strip().split("#", 1)[0]
    for prefix in ("https://", "http://"):
        if u.lower().startswith(prefix):
            u = u[len(prefix):]
    if u.lower().startswith("www."):
        u = u[4:]
    return u.rstrip("/").lower()


def collect_sources(blocks, seen: dict[str, str]) -> None:
    """Every page the web tools returned or a citation pointed at, with a passage where one is known."""
    for b in blocks:
        btype = _get(b, "type", "")
        if btype == "web_search_tool_result":
            content = _get(b, "content")
            if isinstance(content, list):
                for r in content:
                    if _get(r, "url"):
                        seen.setdefault(norm_url(_get(r, "url")), "")
        elif btype == "web_fetch_tool_result":
            content = _get(b, "content")
            if _get(content, "url"):
                seen.setdefault(norm_url(_get(content, "url")), "")
        elif btype == "text":
            for c in _get(b, "citations") or []:
                url, quote = _get(c, "url"), _get(c, "cited_text") or ""
                if url:
                    key = norm_url(url)
                    if not seen.get(key):
                        seen[key] = str(quote)


def mark_sources(args: dict, seen: dict[str, str]) -> dict:
    """The card's sources, each marked with whether Claude really opened it in this request (Claude
    can't set that itself), and given the cited passage when it didn't quote one."""
    out = dict(args)
    sources = []
    for item in args.get("sources") or []:
        if not isinstance(item, dict):
            continue
        item = {k: v for k, v in item.items() if k != "seen"}
        key = norm_url(item.get("url", ""))
        item["seen"] = key in seen
        if item["seen"] and not str(item.get("passage") or "").strip() and seen[key]:
            item["passage"] = seen[key]
        sources.append(item)
    out["sources"] = sources
    return out


def reply_text(blocks) -> str:
    """The JSON reply: the text after the last search or fetch (anything before it was Claude
    thinking aloud while it looked things up)."""
    last = max((i for i, b in enumerate(blocks) if _get(b, "type", "") in SERVER_BLOCKS), default=-1)
    tail = "".join(_get(b, "text", "") or "" for b in blocks[last + 1:] if _get(b, "type", "") == "text")
    if "{" in tail or last == -1:
        return tail
    return "".join(_get(b, "text", "") or "" for b in blocks if _get(b, "type", "") == "text")


class ClaudeBrain:
    def __init__(self, settings, *, usage: Usage | None = None, client_factory: Callable[[str], Any] | None = None,
                 on_event: Callable[[str, Any], None] | None = None):
        self.settings = settings
        self.usage = usage or Usage()
        self._factory = client_factory or self._make_client
        self.on_event = on_event or (lambda kind, data: None)
        self._client = None
        self._client_key: str | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ client
    @staticmethod
    def _make_client(api_key: str):
        import anthropic
        # voice UX: fail in seconds with a clear message rather than hang; the SDK retries once
        return anthropic.Anthropic(api_key=api_key, max_retries=1,
                                   timeout=anthropic.Timeout(45.0, connect=8.0))

    def _get_client(self):
        key = keychain.get_api_key()
        if not key:
            raise BrainError("Add your Anthropic API key in Settings → Brain to use Claude.")
        with self._lock:
            if self._client is None or key != self._client_key:
                self._client, self._client_key = self._factory(key), key
            return self._client

    # ------------------------------------------------------------------ one call
    def _call(self, client, model: str, system: list, messages: list, on_speak: Callable[[str], None],
              on_search: Callable[[], None] = lambda: None):
        """Stream one reply. Says `speak` as soon as it's complete. Returns the final message."""
        watcher = SpeakWatcher()
        kwargs = dict(model=model, max_tokens=MAX_TOKENS, system=system, messages=messages, tools=WEB_TOOLS,
                      output_config={"effort": EFFORT.get(model, DEFAULT_EFFORT)})
        if model in NO_SERVER_FALLBACK:
            stream_cm = client.messages.stream(**kwargs)
        else:
            # if a safety check declines on this model, the API reruns it on a fallback model itself
            stream_cm = client.beta.messages.stream(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
        with stream_cm as stream:
            for event in stream:
                kind = getattr(event, "type", "")
                if kind == "content_block_start":
                    block = getattr(event, "content_block", None)
                    btype = getattr(block, "type", "")
                    if btype == "text":
                        watcher.new_block()        # the JSON reply starts a block of its own
                    elif btype == "server_tool_use":
                        on_search()
                elif kind == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    if getattr(delta, "type", "") == "text_delta":
                        said = watcher.feed(delta.text)
                        if said:
                            on_speak(said)
            return stream.get_final_message()

    def _complete(self, client, model: str, system: list, messages: list, on_speak, on_search):
        """One reply, resumed if a long search paused it. Returns (final message, every content block)."""
        blocks: list = []
        convo = list(messages)
        for _ in range(MAX_RESUMES + 1):
            final = self._call(client, model, system, convo, on_speak, on_search)
            self.usage.add(model, final.usage)
            blocks += list(final.content)
            if final.stop_reason != "pause_turn":
                return final, blocks
            # send the paused turn back unchanged and the server carries on (no extra user message)
            convo = convo + [{"role": "assistant", "content": final.content}]
        raise BrainError("That search was taking too long, so I stopped it. Try a narrower question.")

    # ------------------------------------------------------------------ a whole request
    def handle(self, route: RouteResult, meta: dict, ctx: BrainContext) -> Outcome:
        try:
            return self._handle(route, meta, ctx)
        except BrainError as exc:
            return Outcome(FAILED, str(exc), False, detail=exc.detail)
        except Exception as exc:
            import anthropic
            if isinstance(exc, anthropic.AnthropicError):
                err = _client_error(exc)
                return Outcome(FAILED, str(err), False, detail=err.detail)
            raise

    def _handle(self, route: RouteResult, meta: dict, ctx: BrainContext) -> Outcome:
        s = self.settings
        if route.reason == "empty":
            return Outcome(NEEDS_CLAUDE, "I didn't catch anything.", False)
        state, spent = self.usage.cap_state(s.get("brain.monthly_cap_gbp"))
        if state == "over":
            cap = s.get("brain.monthly_cap_gbp")
            return Outcome(REFUSED, f"You've reached this month's £{cap} limit for Claude. "
                                    "You can raise it in Settings → Brain.", False)
        client = self._get_client()

        system = [{"type": "text", "text": system_prompt(s)},
                  {"type": "text", "text": tools_reference(), "cache_control": {"type": "ephemeral"}}]
        first = ctxmod.build(ctx.platform, s, request=route.text, meta=meta, last_actions=ctx.last_actions,
                             vault_keys=ctx.vault_keys, default_browser=ctx.default_browser, pointer=ctx.pointer)
        model = s.get("brain.model") or "claude-haiku-5-5"
        stronger = s.get("brain.escalation_model") or "claude-sonnet-5-5"
        can_escalate = bool(s.get("brain.allow_escalation", True)) and stronger != model

        messages: list = [{"role": "user", "content": first}]
        results: list[tuple[str, StepResult]] = []
        undos: list[UndoStep] = []
        recovered = False
        spoken: list[str] = []
        reply = Reply()
        round_results: list[tuple[str, StepResult]] = []

        def say(text: str) -> None:
            spoken.append(text)
            ctx.on_speak(text)

        seen: dict[str, str] = {}          # every page opened or cited in this request -> a passage from it
        searching = {"said": False}

        def on_search() -> None:
            if not searching["said"]:
                searching["said"] = True
                self.on_event("researching", "Searching the web…")

        for _ in range(MAX_ROUNDS):
            try:
                final, blocks = self._complete(client, model, system, messages, say, on_search)
            except BrainError:
                raise
            except Exception as exc:
                import anthropic
                if isinstance(exc, anthropic.AnthropicError):
                    raise _client_error(exc) from exc
                raise
            self._warn_near_cap(state)
            collect_sources(blocks, seen)
            text = reply_text(blocks)

            if final.stop_reason == "refusal":
                return Outcome(FAILED, "I can't help with that one.", False, detail="Claude declined the request.")
            try:
                reply = parse(text)
            except ReplyError as exc:
                cut = final.stop_reason == "max_tokens"
                return Outcome(FAILED, "That answer got cut off. Try asking for less at once." if cut else
                               "I got a garbled answer from Claude. Try again.", False, detail=str(exc))
            if reply.escalate and can_escalate:
                model, can_escalate = stronger, False      # start again on the stronger model
                messages = [{"role": "user", "content": first}]
                continue

            if reply.status == "needs_clarification" or (not reply.plan and reply.status == "needs_observation"):
                return self._finish(reply, results, [], undos, spoken, status=QUESTION)
            if reply.status == "needs_confirmation" and not any(st.tool == "ui.review_card" for st in reply.plan):
                return Outcome(REFUSED, "That needs your OK on a Review card, and so far I can only make those "
                                        "for web forms. I haven't done anything.", False,
                               detail=plain_block(reply.display))

            # run the plan
            round_results: list[tuple[str, StepResult]] = []
            images: list[bytes] = []
            for step in reply.plan:
                args = mark_sources(step.args, seen) if step.tool == "ui.show_card" else step.args
                res = ctx.run_step(step.tool, args)
                round_results.append((step.tool, res))
                if res.outcome.undo is not None:
                    undos.append(res.outcome.undo)
                if res.image_jpeg:
                    images.append(res.image_jpeg)
                if res.outcome.status != DONE or step.tool == "ui.review_card":
                    break                       # after the card, everything waits for the user
            results += round_results
            if any(r.outcome.status == REFUSED for _, r in round_results):
                # a safety stop (no Review-card token, a locked setting): never look for a way round it
                return self._finish(reply, results, round_results, undos, spoken)
            step_failed = any(r.outcome.status != DONE for _, r in round_results)
            card_up = any(t == "ui.review_card" and r.outcome.status == DONE for t, r in round_results)
            wants_more = not card_up and (reply.status in ("needs_observation", "in_progress") or bool(images)
                                          or any(r.observation for _, r in round_results))
            if not (wants_more or (step_failed and not recovered)):
                return self._finish(reply, results, round_results, undos, spoken)
            if step_failed:
                recovered = True

            # tell Claude what happened, and let it carry on
            lines = [describe_result(i, tool, r) for i, (tool, r) in enumerate(round_results, 1)]
            if len(round_results) < len(reply.plan):
                lines.append(f"(the remaining {len(reply.plan) - len(round_results)} steps were skipped)")
            content: list = [{"type": "text", "text": "<results>\n" + "\n".join(lines) + "\n</results>"
                              + ("\nOne step failed: try one other way, or tell the user what failed and the "
                                 "best next step." if step_failed else "")}]
            content += [image_block(j) for j in images]
            messages = messages + [{"role": "assistant", "content": blocks},
                                   {"role": "user", "content": content}]
        return self._finish(reply, results, round_results, undos, spoken)

    def _warn_near_cap(self, before: str) -> None:
        """Say so once, on the request that crosses 80% of the monthly cap."""
        cap = self.settings.get("brain.monthly_cap_gbp")
        after, spent = self.usage.cap_state(cap)
        if before == "ok" and after != "ok":
            self.on_event("notice", f"You've used £{spent:.2f} of this month's £{cap:g} Claude limit.")

    # ------------------------------------------------------------------ the answer
    @staticmethod
    def _finish(reply: Reply, results, last_round, undos, spoken, status: str | None = None) -> Outcome:
        """The outcome to show and say. Only what the executor verified counts as done: Claude wrote
        `speak` before the steps ran, so if one failed, its own failure message wins."""
        actions = [(t, r) for t, r in results if t not in OBSERVE]
        last_fail = next((r.outcome for t, r in last_round if t not in OBSERVE and r.outcome.status != DONE), None)
        if status:
            st, message = status, reply.text or "Can you say a bit more?"
        elif last_fail is not None:
            st, message = last_fail.status, last_fail.message
        elif reply.status == "failed":
            st, message = FAILED, reply.text or "I couldn't do that."
        elif any(t == "ui.review_card" and r.outcome.status == DONE for t, r in last_round):
            st, message = NEEDS_CONFIRMATION, reply.text or "Check the card, then confirm."
        else:
            st = DONE
            message = reply.text or (actions[-1][1].outcome.message if actions else "Done.")
        succeeded = [r for _, r in actions if r.outcome.status == DONE]
        verified = st == DONE and bool(succeeded) and all(r.outcome.verified for r in succeeded)

        undo = None
        if len(undos) == 1:
            undo = undos[0]
        elif undos:
            def undo_all():
                outs = [u.run() for u in reversed(undos)]
                bad = [o for o in outs if not o.ok]
                return done("Undid all of that.") if not bad else failed(bad[0].message)
            undo = UndoStep("undo those steps", undo_all)

        display = plain_block(reply.display)
        if last_fail is not None and last_fail.detail:
            display = last_fail.detail
        return Outcome(st, message, verified, detail=display if display != message else "", undo=undo,
                       chat=not actions, spoken=message in spoken)

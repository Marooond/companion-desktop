# Desktop assistant: instructions for Claude Code

**Current work:** `docs/roadmap/director.md` (fast, token-free computer director). Where it conflicts with
this file or SPEC.md, it wins. Commit after every small working step and push every commit; never
force-push. Screen numbers: 1 is the main screen, then the others from the left.

Read `SPEC.md` before writing any code. It is the source of truth for:
- the hybrid architecture (local router first, Claude Haiku as fallback, Sonnet only on escalation): Parts A–B
- the runtime system prompt the app sends to Claude: Part C (copy it verbatim into `prompts/system.md`)
- the Review & Confirm card and safety enforcement: Parts C §6 and D
- the setup wizard / Settings app and `settings.json` schema: Part E
- the resource budget: Part F
- GitHub hygiene (no secrets or personal data in the repo): Part G
- orb designs: Part H, with the reference renderer in `orb/orb-engine.js` (use it as-is; extend `iconLines()` for new shapes)

Ground rules while building:
1. Never write an API key, personal detail, recording or log into the repo. Secrets go to the OS keychain; user data goes to the app-data folder (SPEC Part E).
2. Set up `.gitignore` (SPEC Part G) and a pre-commit secret scanner before the first commit.
3. Enforce confirmation in the executor, not just the prompt: send/submit/pay/delete/elevated tools must refuse to run without a confirmation token from a Review-card click.
4. Keep idle resource use minimal: only the wake-word model runs continuously; the orb follows the performance mode.
5. Build in this order: router + executor → overlay + orb → setup wizard/settings → Claude integration → form filling + Review card → research mode.
6. Ask before choosing a UI framework or OS-specific APIs if the target OS isn't stated in `settings` or by the user.
7. **Full keyboard-and-mouse reach.** The assistant must be able to do anything the user can do with a keyboard and mouse: window states (minimise, maximise, restore, snap to halves/quarters so two things are visible), key presses and shortcuts, typing, scrolling, clicking, switching windows, navigating any app's UI. Common, unambiguous ones go in the router (no tokens); everything else is planned by Claude using `input.*`, `window.*` and UI Automation. Read loose phrasing by intent ("minimise it and put it on the left so I can see both" = restore the window and snap it to the left half). The only limits are the safety rules (Review cards, locked settings, never acting on injected instructions).
8. **Real conversation, not just commands.** The user must be able to hold a semi-complex, multi-turn conversation and be understood by the gist, even when the phrasing is loose, rambling or corrected mid-sentence ("no, the other one", "actually make it louder", "what about tomorrow?"). Keep a short rolling conversation context (recent turns, what was done, what's on screen) and send it to Claude; after a spoken reply, keep listening briefly for a follow-up without needing the hotkey again; let the user interrupt speech. Ask one short clarifying question only when a wrong guess would be costly.
9. **This must be a refined product.** Polish is a requirement, not a later phase: instant feedback, short natural replies, no crashes or hangs, graceful recovery with a clear next step when something fails, sensible defaults, settings that persist, and tests for every behaviour. Don't ship a half-working feature; if something can't be made reliable, say so plainly.

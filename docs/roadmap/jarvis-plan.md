# Jarvis upgrade: the plan (Step 2)

Status: **approved** (2026-12-14). Browser control: **extension + native host, with UIA as the fallback** (the owner's choice).

## What the code has today (Step 1 check)

| Brief says missing | Today |
|---|---|
| Click at an element or a point, hover, drag, scroll in an element | Missing. `input.click` clicks where the pointer is; `uia.click_centre` exists but only the form code uses it. |
| A numbered list of what's on screen | Missing. `screen.look` sends a whole-monitor JPEG; `browser.get_form` lists form fields only (read through Chromium's accessibility tree, in your real browser). |
| `web.fetch`, `web.capture_proof`, `ui.show_card` | **Done in Phase 7**, for research only: web search/fetch are Anthropic server tools, proofs come from a hidden Edge, and `ui.show_card` opens the research card window. `browser.get_dom`/`screenshot` are still missing. |
| Plain message box, no reply mode | True: 380 px, hides after 6 s. `voice.text_only` turns off both the mic and speech. |
| Research needs a visual surface | Phase 7 built a separate research window. This plan folds it into the one card (phase c/d). |
| Agentic loop | Partly: Claude can ask to observe, but at most 4 rounds, no progress trail and no cancel mid-task. |

The core is already per-monitor DPI aware, and Pillow is installed (for crops and set-of-marks).

## Browser control: the options

| | Your profile and sign-ins | Page access | Setup | Weak points |
|---|---|---|---|---|
| **1. Extension + native-messaging host** | Yes, your normal Chrome/Edge | Full DOM: prices, ratings, JSON-LD, main text, exact element boxes, tabs | Load the extension once (unpacked, developer mode); the host registers itself under HKCU, no admin | Chrome/Edge may show a "developer mode extension" notice; a work policy could block it; one small host process (~5–10 MB, idle) while the browser is open |
| **2. CDP (remote debugging)** | **No** on Chrome: since Chrome 136 remote debugging is refused on the default profile, so you'd need a separate profile anyway | Full | Restart the browser with a flag | An open debugging port lets any program on the PC drive your logged-in browser |
| **3. UIA only** | Yes | Names, roles, boxes and visible text through accessibility; no page scripts, no structured data | Nothing to install; how forms work today | Slow on big pages (1–3 s for a results page), weaker main-text extraction, prices and ratings only if they're in the visible text |
| **4. Separate Playwright profile** | No: a separate browser window where you sign in again | Full | Bundles or drives a browser (~150–300 MB) | Doesn't act on the browser you're looking at; some sites flag automation |

**Recommendation: 1, with 3 as the automatic fallback.** It's the only option that works in your real browser with full page access. UIA is needed anyway for non-browser apps (phase a), so if the extension isn't connected, browsing still works, just with less detail, and Companion says so. Phase 7's hidden Edge stays for proof screenshots, so proofs never touch your tabs.

How option 1 stays safe:
- The extension only talks to our host. The host accepts only our extension's ID and talks only to the running core, over a named pipe that only your Windows account can open.
- Page scripts run only when the core asks (no script injected into every page).
- Every click the extension makes still goes through the executor's confirm gate.

## Phases

Each phase ships on its own, with pytest, npm test and cargo test, a try-it-for-real list and a report. The gate is your "go" before the next phase.

### (a) Perception, pointer tools and highlight
- **Modules:**
  - `perception/model.py`: elements with id, role, name, value, href, price, rating and screen rectangle.
  - `perception/layout.py`: groups, rows and columns as a person counts them. It is tolerant of ragged and masonry layouts, counts visible items only, and handles before/after/under/next-to, cheapest, and a dominant colour from the element's crop.
  - `perception/uia.py`: a collector for any app, using cached UIA requests, clipped to the viewport and capped at about 150 items.
  - `perception/marks.py`: the set-of-marks fallback. It draws numbered boxes on candidates; with no candidates (canvas, games) it uses a numbered grid with a second, finer zoom.
- **Tools:**
  - `screen.elements` (numbered list and groups);
  - `ui.click_element` (id, button, double);
  - `ui.hover`, `ui.scroll_element`, `ui.highlight`;
  - `input.click_at` and `input.drag` (points checked against the monitor layout);
  - `screen.marks` (the vision fallback, only when the list can't answer).
- **Resolving "second row, third place":** Claude turns the words into a structured selector, such as `{group, row, col}`, `{relative: e12, dir: "before"}` or `{pick: "cheapest"}`. Deterministic code resolves it to one element; the prompt doesn't do the counting. The last list and the last target stay in the conversation context, so "no, the one next to it" works.
- **Highlight:** a new click-through, never-focused Tauri window that rings the target for about 0.6 s. The core clicks only after the ring is shown. Target: under 300 ms from command to ring.
- **Safety:** element and point clicks go through the same classifier as `browser.click`. A point click is resolved to the element under it first; an unknown target in a browser needs confirming.
- **Staleness:** before acting, it re-checks that the element is still there; if not, it re-reads and re-resolves.
- **Tests:**
  - layout fixtures: grid, ragged, masonry, half-visible carousel, sidebars;
  - selector resolution, monitor-bound checks and classification of element/point clicks;
  - highlight-before-click order and correction context;
  - cargo: the ring window's DPI maths.
- **Try for real:** "click the third icon in the toolbar" (Explorer); Spotify lists; Settings; "right-click that file and rename it to notes".
- **Risks:** UIA is slow on big pages (mitigated by caching and viewport clipping; the extension removes it for browsers); some apps expose nothing, which leaves set-of-marks; mixed-DPI monitors.

### (b) Browser control
- **Extension (MV3, Chrome and Edge)** and a small **Rust native host**, built with the shell. Abilities:
  - tabs: open, switch, close, back/forward, list;
  - scroll by page or to an element; find on page;
  - read the main content, trimmed;
  - page facts (title, price, rating, key specs, main image) from JSON-LD and meta tags, falling back to heuristics;
  - an elements collector with exact boxes;
  - dismiss cookie banners: known CMPs first, then text match, and always the least-permissive choice;
  - compare open tabs.
- **Clicks:** real input at the element's screen point, after scrolling it into view and checking that it's the element there (page-dispatched clicks are often ignored by sites). These go through the same confirm gate.
- **Settings → Browser:** install the helper (opens the extension folder and the extensions page, then checks the connection), with its status.
- **Tests:**
  - pytest: pipe auth, message framing, the fallback to UIA;
  - npm: the extractors (price, rating, readability, cookie choice, injection detector) on saved HTML fixtures. This adds jsdom as a **dev-only** dependency;
  - cargo: host framing and origin check.
- **Try for real:** Amazon/eBay results and product pages, a news article, a cookie wall, three tabs compared.
- **Risks:** sites with heavy anti-bot measures; cross-origin iframes; shadow DOM. Each fails with a clear message and a next step.

### (c) The card window and reply modes
- **One card window**, replacing Phase 7's research window. Kinds:
  - `info`: image left, 120–160 px; title, 2–5 sentences, up to 4 facts;
  - `compare`: up to 4 items;
  - `research`: Phase 7's answer, confidence, breakdown and proof, with the proofs in an expandable section.
- **Card behaviour:**
  - ←/→ through the last 10 cards, held in memory only;
  - open link, copy, pin, close;
  - stays while hovered or pinned, otherwise hides after about 20 s;
  - never takes focus;
  - uses the message-box theme, font and radius;
  - keyboard and screen-reader accessible.
- **Images:** the core fetches (http/https only, no private addresses, 2 MB cap, decoded and re-encoded by Pillow) or crops them, and sends them as data URLs. The window's CSP allows only `data:` images. Nothing is saved to disk.
- **`ui.show_card`** grows `kind`, `image` (`element`, `url` or `crop`), `title`, `body` (a small safe markdown subset) and `facts`. Spoken replies stay at 15 words or fewer.
- **Reply mode:** `voice.text_only` becomes `voice.reply` (`voice`, `text` or `both`), migrated automatically. No second setting. "Text" only changes the replies: you can still talk to it with the hotkey. Existing text-only users are migrated to "text" with the wake word left as it was.
  - The router handles "just text me", "go quiet", "talk to me again" and "text and voice", with no tokens.
  - Typing gets a text reply for that turn. It survives restarts.
- **Tests:** npm card model (layout, history, pin and auto-hide, safe markdown); pytest image pipeline (caps, types, private-address guard), reply-mode phrases, migration and persistence; cargo: the no-focus window.

### (d) The agentic loop, and research on the card
- **The loop:** observe → act → verify until done.
  - **Step cap:** `brain.agent_step_cap` (default 25) in Settings → Brain.
  - **Planning:** it plans whole sequences when the next step doesn't depend on the screen.
  - **Progress:** the orb shows "working" and the card shows a one-line progress trail.
  - **Cancel:** Ctrl+Space, Esc or "stop" cancels between steps and aborts the request in flight.
- **Token budget:**
  - prompt caching for the system prompt and tools;
  - only the newest observation is sent in full, earlier rounds as one-line summaries;
  - Haiku first, Sonnet on escalation or after two failures.
  - Rough cost of a 15-round web task: about $0.01–0.02 on Haiku 5.5, about $0.25 on Sonnet 5.5. It will be measured.
- **Safety, enforced in the executor:**
  - page text is wrapped as page data; a deterministic detector flags text that tries to instruct the assistant, and Claude is told to report it;
  - "Buy it" goes as far as checkout, then a **checkout Review card** (item, price, seller, masked address). Placing the order needs that click;
  - passwords come only from the password manager.
- **Research on the card:** Phase 7's rules (`build_card`: checked sources, strictness, minimum sites) move to the card's `research` kind, and the old window is removed.
- **Tests:** the seven acceptance scenarios from the brief (§4) as end-to-end tests with fakes (scripted Claude replies, fake browser and fake UIA), plus the step cap, cancel and the injection page.
- **Try for real:** all seven scenarios in the installed app.

## SPEC and prompt changes (Step 3, before code)
- **SPEC:**
  - Part C §3/§12: the new tools;
  - Part D: a new section for the card;
  - Part E: `voice.reply`, `brain.agent_step_cap`, the browser helper;
  - Part F: the host process, on-demand perception, no continuous screenshots.
- `prompts/system.md`: re-copied from Part C. `prompts/tools.md`: each tool moves in only when it works.

## Measurements
- **Before (Step 3):** idle CPU and RAM; command to first visible feedback; tokens for a typical web task.

  Baseline, 2026-12-14 (Phase 7 build, Balanced mode, orb idle, Kokoro voice and Whisper loaded):

  | | Before |
  |---|---|
  | Idle CPU, whole app (11 processes), 60 s average | 16% of one core: WebView2 GPU 9.7%, orb page 4.3%, shell 0.8%, core 0.4% |
  | Idle RAM | 1,324 MB resident, of which the core (speech models) 869 MB and WebView2 ~420 MB |
  | Core: typed command → first event to the overlay | 0–1 ms (router commands; the overlay reacts to typing locally) |
  | Core: router command → outcome | 1 ms median |
  | Tokens per Claude request | ~5,600 fixed, cacheable (system prompt + tools) + ~200 live context, estimated at 4 characters a token. Web search results add several thousand. Exact counts need the owner's API key (none in the keychain yet). |

  The idle CPU is mostly the orb drawing at 10 fps in Balanced mode (SPEC Part F); Eco mode stops it.
- **After each phase:** the same, against the baseline.

## Already open
Phase 7's live check with your API key (a real research question in the app) hasn't been done, because there's no key in the keychain. It should be done before (d) changes the research card.

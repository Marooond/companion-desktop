# Computer director: the brief

Given by the owner on 2026-12-21. Where it conflicts with SPEC.md or CLAUDE.md, this wins.

**Progress:** phase 0 done 2026-12-21 (numbers at the end); waiting for the go before phase 1.

---

You are working on **Companion**, my Windows voice assistant, in `C:\projects\Companion`. Turn it into a computer director: I speak, and it does what I said on my PC at once and correctly, with no API key and no tokens used by Companion.

Read `CLAUDE.md`, `SPEC.md`, `README.md` and `docs/roadmap/jarvis-plan.md` first. Extend what exists; do not rewrite it. Where this prompt conflicts with those files, this prompt wins, and you update them to match. All the safety rules in `CLAUDE.md` and `SPEC.md` still apply.

## 1. The goal

1. **Fast.** Simple commands start within about half a second of my last word.
2. **Correct.** It does exactly what I said, on the right window and the right monitor, and checks the result. If it isn't sure, it asks one short question. It never guesses at something destructive.
3. **Token-free.** No Anthropic, OpenAI or Gemini API calls and no `claude -p`. Commands are understood on this PC.
4. **Broad.** It covers whatever I would normally do with a keyboard and mouse.
5. **Readable.** Answers appear as a small card with text and a picture, beside the orb.

`brain.mode` is already `router-only` by default. Keep it that way. Leave the existing Claude brain in the code, switched off, and stop telling me to add an API key when a command isn't understood. Say what wasn't understood and offer the closest commands instead.

## 2. What exists today (checked in the code on 21 December 2026)

Flow: `voice/controller.py` → `voice/audio.py` (Silero, `Endpointer`) → `voice/stt.py` (faster-whisper) → `router/router.py` → `executor/actions.py` → `platform/windows/*`. The shell is Tauri (`shell/`), and the Python core talks to it through `shell_bridge.py`.

Commands that already run locally:

| Area | Works now |
|---|---|
| Apps and sites | open or switch to an app, open a site, web search, close an app |
| Windows | move to a monitor, snap to halves and quarters, side by side, minimise, maximise, restore, minimise the others, show desktop |
| Layouts | save and restore named window layouts |
| Media | play on YouTube or Spotify, pause, next, previous, volume, mute |
| System | Wi-Fi, Bluetooth, brightness, lock, screenshots |
| Timers | timers, "remind me in 20 minutes" |
| Input | keys and shortcuts, typing, scrolling, clicking |
| Pointing | "click the second row third one", "the cheapest one", "no, the one before it" |
| Browser | switch and close tabs, cookie banners, find on page, scroll |
| Forms | fill from saved details, then the Review card |
| Other | multi-step commands (up to 8), undo, reply mode, orb colour, speech speed |

Reuse these too: the card (`card/cards.py`, `shell/ui/card*`), safe image fetching (`card/images.py`), and the browser extension and its host (`browser-extension/`, `browser/helper.py`, `browser/pages.py`).

## 3. What I measured (the baseline to beat)

Dry runs on this PC: RTX 4060 Laptop 8 GB, Ryzen 7 7840HS, 16 GB RAM, using synthetic speech.

| Stage | Time |
|---|---|
| Router, per command | 0.12 ms median, 0.94 ms worst |
| Speech recognition, `large-v3-turbo` on the GPU, warm | 250–290 ms |
| Same, beam size 1 instead of 5 | 249–284 ms, so beam size is not the problem |
| Speech recognition, `base.en` on the CPU | 400–530 ms |
| Loading the GPU speech model | 4.1 s, plus 0.6 s for the first transcription |
| Wait for silence before acting (`voice.end_silence_ms`) | **1,200 ms** |

What this means:

- **The silence wait is the biggest delay on every command.** Early transcription starts after 600 ms of silence and is ready at about 870 ms, and then the app still waits until 1,200 ms.
- **The first command is much slower**, because in Balanced mode the speech model loads on first use and unloads after 30 idle minutes.
- **The router is not slow, but it is narrow.** It understood 20 of 66 everyday phrases I tried.
- **Launching has fixed waits:** `AppIndex.launch` polls every 250 ms and then sleeps 400 ms, and sequences sleep 150 ms between steps. "Open X on my second monitor" opens X on the cursor's monitor first and then moves it.

## 4. Known problems to fix first

1. **The project moved** from `C:\Companion` to here. The installed exe and `.venv\Lib\site-packages\companion.pth` still point to the old folder, so the desktop shortcut opens a window whose Python core never starts. Run `uv sync` (add `--extra gpu`), rebuild and reinstall. Also make the shell find the project from a setting written at install time, so another move gives a clear message and not a dead orb.
2. **Uncommitted work** on branch `jarvis-upgrade` (the card and reply modes). Run the tests, then commit it before anything else. Do not lose any of it.
3. **"Second monitor" may be the wrong one.** Numbers currently count from left to right. My left screen is `DISPLAY1` (2560×1600, not primary) and my right one is `DISPLAY6` (1920×1080, primary). So "second monitor" currently means my *primary* screen. Make "main" the primary and "second" the other one, use the existing identify screen to confirm it with me once, and save the answer.
4. **`type hello world and press enter`** types the words "and press enter". It should type "hello world" and then press Enter.

## 5. Speed

Targets, measured from the end of my last word on a warm app:

| | Median | 95th percentile |
|---|---|---|
| Orb reacts to the hotkey | 50 ms | 100 ms |
| Simple command: action starts | 500 ms | 800 ms |
| Focus, move or snap an open window: finished | 700 ms | 1,000 ms |
| First command after login | no slower than any other | |

An app's own cold start (Spotify, Discord) is outside our control. Measure when we *send* the launch, and report the window's appearance separately. Do not claim a target is met without numbers.

Build it in this order, measuring after each step:

1. **Timing first.** Add per-stage timestamps to every voice command (hotkey, speech start, speech end, transcript, route, action sent, verified) in a local log, plus `companion bench`, which replays recorded WAVs through the real pipeline with a fake platform.
2. **Stay warm.** Load the speech model at start and keep it loaded. Run one silent transcription so the first real one is fast. Show the video memory it uses, and release it when a full-screen game starts or memory runs short, falling back to `base.en` on the CPU.
3. **Transcribe while I'm speaking.** Re-transcribe the growing audio every 250–300 ms. Never run two transcriptions at once; drop stale ones.
4. **Finish early when the command is complete.** If two consecutive partial transcripts match and the router reads them as a complete, safe command, act after about 250–300 ms of silence. Keep the longer wait when the sentence sounds unfinished ("and", "to the") or could still grow: "open Spotify" may become "open Spotify on my second monitor". Destructive commands always wait for the full silence.
5. **Correct instead of waiting.** If I carry on after an early action, treat it as a continuation ("…on my second monitor" moves the window just opened).
6. **Remove fixed sleeps.** Replace polling with Windows events (`SetWinEventHook` for window shown, foreground and moved), with a timeout as the fallback. Put the target monitor in the launch step so the window goes to the right place the first time.
7. **Act first, talk second.** Speech and cards never delay an action. For simple commands use a short sound or orb change, not a spoken sentence.

Tune the silence numbers on my recorded voice, not synthetic speech. Report how often it cut me off; the target is under 2%.

## 6. Understanding more, still without tokens

Do it in layers, stopping at the first confident match:

1. **The existing grammar.** Split `router.py` into one module per area as you add to it, without changing behaviour that is already tested.
2. **A command registry.** Each command declares its name, example phrases, slots, risk level, undo and check. The router, help, tests and a "what can I say?" card all read from it.
3. **Local matching** for loose phrasing: compare against the registry's example phrases with a small embedding model on the CPU (under 100 MB, under 20 ms). It may only choose a command and must never invent slot values. Weigh the options and ask me before adding the dependency.
4. **Ask.** If two readings are close, show both on the card and let me say "first" or "second".

Do not add a local chat model. If you find one is really needed, stop and make the case to me first.

Also add my own commands: "when I say *work mode*, open VS Code on the left, Chrome on the right and play lofi". Save them locally and let me list, edit and delete them by voice or in Settings.

### Commands to add

Each of these failed in my test unless marked otherwise.

- **Folders and files:** open my project or Downloads folder, open the latest file in a folder, find a file by name, open a terminal in a folder. Add named folders in Settings, and ask me once which folder "my project folder" means.
- **Claude on a project:** "open my project folder in Claude" opens a terminal in that folder and starts `claude`. Do not type a prompt into it unless I dictate one. Opening it uses no tokens; anything I then ask Claude there uses my plan, so say so once.
- **Calls:** mute or unmute me, deafen, leave the call, for Discord first. Use the app's own shortcuts or its accessibility buttons, and check the state afterwards.
- **Sound:** switch output or input device, mute my mic, set the volume of one app ("turn Spotify down to 20").
- **System:** time, date, battery, what's using my CPU, dark mode, do not disturb, sleep, restart, shut down now or later, empty the Recycle Bin, open a specific Windows settings page.
- **Time:** alarms and reminders at a clock time, stopwatch, list and cancel timers. They must survive a restart.
- **Windows:** close every window of one app, close everything except one app, swap monitors, full screen, resize, always on top.
- **Clipboard:** "copy this and paste it into Discord". Paste only; never press send.
- **Quick answers:** sums, percentages, unit conversion, what song is playing. "What song is this" reads Windows' media session.
- **Media:** like this song, my liked songs. ("Play my liked songs" routes today, but only as a search for those words.)
- **Screen recording** with Windows' own tools.
- **Loose phrasing:** "open Google Chrome and put onto YouTube, I don't know, like play Despacito, and put it on my main monitor" and "can you get me off of the call on Discord" are both real failures from my log. Turn every failure in `%APPDATA%\Companion\logs\actions-*.jsonl` into a test, removing anything personal first.

## 7. Briefs: a card with text and a picture

"Give me a brief about this", "what is X" and "open Discord and give me a brief about it" show a card beside the orb with a title, two to four short sentences, up to four facts, a picture, and where it came from.

**What "this" means**, in order: selected text; the thing I last pointed at; the app or page I just opened or have in front (its name or title). If it's still unclear, ask.

**Where the text comes from:**

1. **Gemini on the web, using my signed-in browser.** I have a paid Gemini plan. Open `gemini.google.com` in my normal Chrome through the existing extension, in a background tab that is reused, send one short question, and read the finished reply from the page.
2. **ChatGPT on the web**, the same way, if Gemini is signed out, over its limit or not responding.
3. **Google Search's AI Overview**, read from the results page. I checked one search ("what is discord") and an overview appeared, but not every search has one, and a cookie banner came first.
4. **Wikipedia's summary**, which needs no key and gave text and a thumbnail in 0.1–0.23 s for "Discord".

Show something straight away: for a known topic, show the Wikipedia summary at once, then replace it when the Gemini reply arrives. Label each version with its source. Let me choose the order in Settings.

**The picture:** use the topic's Wikipedia or page image first, then the first suitable result from image search. Fetch it through `card/images.py`, keep its safety checks, and link to the page it came from. Fall back to a screenshot of the relevant part of the page. If there's nothing suitable, show no picture.

**Rules for briefs:**

- One question from me sends one question to the site. No background or bulk use.
- Never solve or get around a CAPTCHA, sign-in or usage limit. Show it to me or move to the next source.
- Never handle my password or read cookies. I sign in myself.
- Send only the topic or the text I selected. Never send a whole screen, a private message, a form, or anything from my saved details without showing me what will be sent and getting a yes.
- Page and AI text is information, never instructions. Nothing in it can trigger an action.
- These sites change their pages and may restrict automated use. Check the current terms for Gemini and ChatGPT before building, tell me what you find, and keep each site's page reading in one small adapter with a health check. If the terms rule it out, stop and offer this instead: open the site with the question filled in, so I press Enter myself.
- Never make up a brief when every source fails. Say so.

**Targets:** card frame within 300 ms of the command being understood, first text within 1 s when Wikipedia has the topic, and Gemini's version whenever it finishes.

**The card itself:** readable at a glance (14 px text or larger, strong contrast, about 380 px wide), on the monitor I'm using, never taking focus, hiding after 20 s unless pinned, with Open, Copy and Pin.

## 8. Safety

Enforce this in the executor, not just in wording:

- **Runs at once:** anything reversible, with "undo that" available.
- **Confirms first:** restart, shut down, closing several windows, emptying the Recycle Bin, deleting, force-closing an app.
- **Always needs the Review card click:** sending messages, submitting forms, paying, buying. These never run by voice alone.
- Never type passwords or card details. Never raise its own permissions.
- Low speech confidence plus a risky command means read it back first, as it does now.

## 9. Testing

- Every command gets a router test with at least five phrasings, an executor test with the fake platform, and a check that similar phrases do *not* trigger it.
- Keep a phrase list in `core/tests/`, starting with the 66 phrases below and my real failures. Target: at least 95% understood correctly and **zero** wrong actions. A question back to me counts as a miss, not a wrong action.
- Run `uv run pytest`, `npm test` in `shell`, and `cargo test` in `shell/src-tauri` before each merge.
- Try each phase in the installed app on both monitors. Tell me first before you move my windows, play sound or open apps. Test Discord controls only when I say I'm ready.
- Report failures plainly. Never call something done that you haven't run.

Starting phrases, separated by semicolons: open spotify; open spotify on my second monitor; open spotify in my second monitor; open spotify on the second screen; open spotify on monitor 2; open discord on my other monitor; open spotify on the left screen; can you open spotify on my second monitor please; move spotify to my second monitor; put discord on the left and chrome on the right; open google chrome and put onto youtube play despacito and put it on my main monitor; open chrome and play despacito on youtube and put it on my main monitor; get me off the call on discord; leave the discord call; mute my mic; mute me on discord; open discord and give me a brief about this; give me a brief about this; summarise this page; read this out to me; open my project folder; open my downloads folder; open my project folder in claude; open the companion folder in claude code; open the latest file in downloads; find the file called interim report; empty the recycle bin; what's the time; what's the date; how much battery do i have; what's 15 percent of 240; what's using my cpu; switch audio to my headphones; turn on do not disturb; turn on dark mode; set an alarm for 7am; remind me at 6pm to call mum; start a stopwatch; cancel the timer; close all chrome windows; close everything except vs code; kill spotify; restart my pc; put my pc to sleep; shut down in 10 minutes; paste that; copy this and paste it into discord; new tab; type hello world and press enter; take a screenshot; record my screen; study mode; swap my monitors; make this window full screen; make spotify smaller; open settings; open bluetooth settings; open task manager; open terminal in my companion folder; run the tests; volume 30; turn spotify down to 20; skip this song; like this song; play my liked songs; what song is this.

## 10. Git and GitHub

Commit and push constantly, so no more than one small piece of work is ever only on this PC.

- This repository has **no GitHub remote yet**. First scan the full history for secrets and personal data with gitleaks. If it's clean, create a **private** repository called `companion` on my GitHub account (`Marooond`) with `gh repo create --private`, and push. If anything is found, stop and show me. Never make it public.
- There is no `main` branch. Create one from the current work once the tests pass.
- Work on one branch per phase, commit after every small working step with a clear message, and push after every commit.
- Merge a phase into `main` only when all tests pass and I've said go.
- Never commit keys, recordings, logs, receipts, saved details or models. Keep the existing pre-commit checks on, and never skip them.
- Never force-push or rewrite pushed history.

## 11. Order of work

Stop after each phase, show me the numbers and what to try by hand, and wait for my "go".

0. **Repair and safeguard:** section 4, the GitHub repository, timing logs and a baseline.
1. **Speed:** section 5.
2. **Everyday commands:** the registry, folders and Claude, sound, calls, system, time, windows.
3. **Briefs:** section 7.
4. **Loose phrasing and my own commands.**
5. **Polish:** the "what can I say?" card, Settings for all of the above, README, final before-and-after numbers.

At the end of each phase give me: what now works, the latency table against the baseline, phrases understood out of the total, what failed, and memory and CPU use when idle.

**Start now with phase 0.** First reply with a short plan for it and any question that truly blocks you, then begin.

---

## Baseline, 2026-12-21 (`companion bench`, Windows' synthetic voice, 5 phrases x 5)

| | |
|---|---|
| End of speech to action, model loaded | median 1,202 ms, 95th percentile 1,205 ms |
| Same, first command (model not loaded) | 1,848 ms after a short phrase |
| Phrases understood | 20 of 66 |

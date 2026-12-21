# Companion

A desktop assistant for Windows that can do anything you can do with a keyboard and mouse. A fast
local router handles everyday commands instantly, with no network and no AI tokens. Claude handles
only the requests that need real understanding.

> **Status: Phase 7.** The local router, executor, voice, the floating orb, the setup wizard,
> Settings, the Claude integration, form filling, the Review & Confirm card and research mode
> work, and it installs as a desktop app (see [SPEC.md](SPEC.md)).

## What works now

Say these (press **Ctrl+Space** from any app) or type them (press **Alt+Shift+Space**):

| Say | What happens |
|---|---|
| `open spotify`, `launch vs code`, `open you too` | Brings the app to the front if it's already open; otherwise launches it on your current monitor. Misheard names still work. |
| `play lofi on youtube`, `open youtube and play X` | Types your search into YouTube's search box, skips ads and Shorts, plays the first real video, and checks that it's playing. |
| `play bohemian rhapsody on spotify` | The same in the Spotify app: types the search and presses play on the top result. |
| `pause`, `next`, `volume 30`, `mute`, `a bit louder`, `turn it down to half` | Media and volume control. |
| `move this to my second monitor`, `move this to my other monitor`, `snap left`, `put it in the top right` | Moves and snaps windows to monitors, halves or quarters. |
| `minimise this and put it on the left so I can see both` | Runs both steps on the same window. |
| `press ctrl shift t`, `type hello`, `scroll down`, `copy`, `new tab`, `alt tab` | Keyboard and mouse input. |
| `timer 10 minutes`, `remind me in 20 mins to take the pizza out` | Timers with a Windows notification. |
| `wifi off`, `bluetooth on`, `brightness 50`, `make the screen darker`, `lock pc` | System settings. |
| `screenshot this`, `screenshot main monitor` | Saves to your Screenshots folder and copies to the clipboard. |
| `save this layout as study`, `study mode` | Saves and restores where your windows are. |
| `be purple`, `talk faster` | Changes appearance and voice settings. |
| `undo that` | Reverses the last action that can be undone. |
| `open spotify, no, youtube`, `never mind`, `thanks` | Corrections mid-sentence and small talk. |
| `open spotify, play some lofi and snap it to the left` | Several steps in one go, in order (up to 8), all on this PC. |
| `put vs code on the left screen and chrome on the right one` | "it" and borrowed verbs work across steps. |
| `open notepad and chrome side by side`, `open teams on my laptop screen and maximise it` | Opening and arranging together. |
| `open discord and minimise everything else`, `open terminal, type git status and press enter` | Typed text keeps its capitals, commas and "and"s. |
| `click the second row third one`, `click the cheapest one`, `click the red one`, `no, the one before it` | Clicks things on the screen by where they are or what they are (see Pointing below). A ring shows what it's about to click. |
| `click the third icon in the toolbar`, `right click the second file`, `show me the fourth one` | Toolbars, file lists and app lists too. "Show me" only highlights it. |
| `switch to the amazon tab`, `go to the second tab`, `close the youtube tab` | Tabs by name, site or number. "Undo" brings a closed tab back. If no tab matches, it opens the site. |
| `reject cookies`, `get rid of the cookie banner` | Turns the banner down with its least-permissive choice. If it only offers Accept, it leaves it for you. |
| `find wireless on the page`, `page down`, `scroll to the bottom`, `keep going` | Finding and scrolling in the page. |
| `what's the cheapest one I can see?`, `compare these tabs`, `summarise this page` | Answers from the page itself (the last two need Claude). Instructions written in a page are never followed, and you're told if a page contains any. |
| `fill in this form`, `fill this in with my details`, `autofill this` | Fills the form in your browser with the details saved in Settings → Personal details, then shows the Review card. Nothing is sent until you click Confirm. |
| `just text me`, `talk to me again`, `use both` | How it replies: in words on screen, out loud, or both. Text mode never speaks, but the shortcut and wake word still work. Also in Settings → Voice → Replies. |

If any part of a multi-step command isn't understood, nothing runs and it tells you which part. With
Claude switched on, Claude plans the whole thing instead.

## Using it

A small animated orb sits in the bottom-right corner of your screen. Everything else on the screen
stays clickable: only the orb itself takes clicks.

- **Talk:** press **Ctrl+Space** anywhere, or click the orb, and speak. It stops listening when you
  pause, answers out loud, then listens for about 4 more seconds so you can follow up ("and snap it
  left", "a bit louder") without pressing anything. Press Ctrl+Space again to cut it off.
- Long instructions are fine: pause to think and carry on. If you stop mid-thought ("open spotify
  and…", "move it to the…") it waits up to 3 seconds for the rest instead of acting on half of it.
- **Type:** press **Alt+Shift+Space** (or click the tray icon). A search bar opens in the middle of
  the screen with the orb above it; replies appear underneath. Press Enter to send, ↑ for earlier
  commands, Esc to close. "This" still means the app you were in.
- **Move it:** drag the orb anywhere; it remembers. Right-click it for options (speak replies on or
  off, undo, move back to the corner, Settings, hide, quit).
- If it isn't sure it heard you right and the action matters, it reads it back first ("Did you
  say…?"): answer yes or no.
- The orb hides itself while a full-screen game, video or presentation is showing.
- Speech recognition (faster-whisper), the voice that talks back and speech detection (Silero) all
  run on your PC, and your voice never leaves it. Only the text of requests the router can't handle
  goes to Claude, and only if you've switched Claude on. The models (about 670 MB in Balanced mode,
  plus about 350 MB for the voice) download the first time you talk.
- **Voices** (Settings → Voice): eight natural-sounding British and American voices from
  [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) (Apache 2.0; the default is Emma), and
  lighter, more robotic [Piper](https://github.com/OHF-Voice/piper1-gpl) voices, including a
  Scottish and a Northern English one.
- **Scottish and Irish voices** (optional, NVIDIA graphics card only): Isla and Callum (Scottish)
  and Cian (Irish), made with [Chatterbox Turbo](https://github.com/resemble-ai/chatterbox) (MIT;
  its output carries Resemble AI's inaudible Perth watermark) from about 15 seconds each of
  volunteer speakers in the [OpenSLR 83](https://www.openslr.org/83/) recordings (CC BY-SA 4.0;
  those recordings have no Irish woman). Install them with the button in Settings → Voice, or
  `uv run companion voices install`. They need about 9 GB in `%LOCALAPPDATA%\Companion\accent-voices`
  (their own Python environment, since Chatterbox needs older libraries than the app) and about 3 GB
  of graphics memory while loaded. They warm up in about 30 seconds, during which replies use Emma,
  then start speaking about 2 seconds after a reply is ready (Kokoro: under 1 second). They close
  after the same idle time as speech recognition. Speed and pitch don't apply to them.
  `uv run companion voices remove` deletes the lot.
- **With an NVIDIA graphics card**, install the GPU extra (`uv sync --extra gpu`, about 1.25 GB of
  NVIDIA libraries) and speech recognition switches to the much more accurate large-v3-turbo model
  on the graphics card (a further 1.6 GB download), at about a quarter of a second per command.
  Settings → Performance shows which engine is in use. Eco mode keeps it on the processor.
- **Settings** (orb menu or tray, and by itself the first time you start it as a short setup
  wizard): name and shortcuts, wake word, mic and speaker test, voice, the orb's look, the message
  box, personality, your API key, monitor names, safety, personal details for forms, apps,
  research and performance. Changes apply at once. Safety and personal details are locked: only a
  click in Settings changes them, never a voice command. If a shortcut clashes with another app
  (Ctrl+Space is VS Code's suggest shortcut, for example), record a new one there.

Anything else goes to **Claude**, once you've added your own Anthropic API key in Settings → Brain:

- Questions and conversation: "what's the capital of Mongolia", "no, the other one", "what about
  tomorrow?". It remembers the last few turns, and the reply starts speaking as soon as its first
  words arrive.
- Anything the router has no phrase for, planned from the same actions: "put Spotify on the right
  and Chrome on the left", "press ctrl shift t", "scroll down a bit", "call me Alex from now on",
  "what's on my screen?" (it takes one look, only when it needs to).
- It answers with Claude Haiku 5.5 and steps up to a stronger model (Sonnet 5.5 by default) only
  for hard requests. You can turn that off. A monthly spending cap in pounds stops it, with a
  warning at 80%.

- Forms with more to them: "sign me up for this, I'm in second year". Claude reads the form,
  fills what you said and what your saved details answer (it never sees their values: it writes a
  placeholder and the app fills the real value on your PC), asks once for anything required that
  it has no answer for, then shows the Review card.

- Questions that need the web: "how old is Yone from League of Legends", "when does the new
  iPhone come out", "what's the best-rated budget mouse right now". With Claude on, it searches,
  reads the pages and opens the research card (see below).

Not yet: emails, calendar, files, payments and deleting. Claude says so instead of trying.

### Filling in forms and the Review card

Open the form in **Chrome or Edge** (any Chromium browser; Firefox isn't supported yet) and say
"fill in this form". It reads the page through Windows' accessibility interface, so it doesn't type
keystrokes or move your mouse, and sites see ordinary input.

- It fills only fields your saved details clearly answer, and never writes over something that's
  already there. **Passwords** are never filled or read (use your password manager), and card or
  bank details are never filled (type them yourself).
- Marketing boxes are left **unticked**. Terms, consent and declaration boxes are never ticked for
  you: they're on the card for you to tick.
- The **Review card** opens on top: every field with its value (personal ones masked, 👁 shows one
  for a few seconds), where each came from (saved, you said, guessed ⚠), what still needs you, and
  a screenshot of the filled form. **Edit** changes fields in place and shows the card again.
- **Confirm** stays off for a second after the card appears and until everything required is
  filled. Only a click on the card sends the form: not your voice, not Claude, not the page. While
  the card is open, Enter and clicks in that page are refused, and if the page changes before you
  confirm, you see the card again. A total over your money limit (Settings → Safety) needs the
  button held. Esc or closing the card cancels; Ctrl+Enter confirms if you allow the hotkey in
  Settings → Safety.
- After it sends, it checks the page: a thank-you page means done, and a screenshot receipt is
  saved to `%APPDATA%\Companion\receipts\`. If the site rejects a field, shows a CAPTCHA or
  doesn't react, it says so and leaves it to you.

### Research mode

Ask a question whose answer is on the web, and Claude searches (usually 1 to 3 searches), reads
the pages it needs, and says the short answer with how sure it is. The **research card** opens
beside the orb:

- **Answer** and **confidence**: high, medium or low, with why. If the official sources don't say,
  the answer is "Not officially stated" plus the best evidence, rather than a guess.
- **Breakdown**: the facts behind the answer. Anything Claude worked out rather than read is
  tagged *inference*. Sources that disagree are listed.
- **Proof**: up to four sources, each with the exact passage it relies on, the kind of source
  (official, reference, news, community) and an **Open** button. A local copy of Chrome (or Edge
  if Chrome isn't installed, or if you picked Edge), running hidden, opens each page and screenshots the passage highlighted. If the passage isn't on
  the page, or the page won't load, the card says so instead of hiding it.

The app checks Claude's work rather than trusting it. A source counts as checked only if it really
came up in this search; any other is marked unchecked and can't support the answer. "High"
confidence needs at least the number of different sites set in Settings → Research (2 by
default). Sources outside your strictness setting (official and reference by default) are
flagged, and confidence comes down if one is needed. Settings → Research also turns the
screenshots off. The card is described under "The card" below.

Simple facts that don't change ("what's the capital of France") are answered without searching.

### The card

Detail goes on a card beside the orb, so the spoken reply can stay one short line. The card opens
without taking the focus from what you're doing, and hides after 20 seconds unless you pin it
(the pin button or P), hover over it or click into it.

- **Info**: a title, a short paragraph, up to four facts and a picture: for example the product you
  just opened, with its price and rating. **Compare** puts two to four things side by side.
  **Research** is the card above.
- Pictures only come from what's on your screen or in the page the assistant read: a crop of the
  screen, or a picture the page itself listed. They're downloaded on your PC (pictures only, up to
  2 MB, never from your own network), shrunk, and kept in memory with the card. A picture that
  can't be had is left out.
- **Reply mode** (Settings → Voice → Replies, or say `just text me`): with **both**, Claude's
  answers always go on a card as well as being said; with **text**, a long answer goes on a card
  and a short one shows in the message box. When an answer is on the card, only its first sentence
  is said.
- The last 10 cards are kept until the app closes: ◀ ▶ (or ← →) go back through them. **Open**
  (O or Enter) opens the page in your browser, **Copy** (C) copies the text, Esc or ✕ hides it.

### Pointing at things

Say it the way you would to someone next to you: "click the second row third one", "the cheapest
one", "the red one", "the last one in the top row", "right click the second file", "click the third
icon in the toolbar". Then "no, the one before it" or "the one below it" moves on from there.

- It reads the window through Windows' accessibility interface (or, in the browser, through the
  browser helper when it's set up), works out the rows, columns,
  toolbars and lists, and counts the way you would. Common phrasing runs on your PC without Claude;
  Claude handles anything looser.
- A ring flashes around the thing just before it's clicked, so you can see what it's about to
  press. The ring never appears in screenshots.
- On shopping pages it reads each tile's price, rating and number of reviews, so "cheapest", "best
  rated" and "most reviews" work. Only what's on screen counts: scroll first to include more.
- It checks before clicking. If the thing has moved, it clicks where it is now. If it's gone, or a
  window or dialog is in the way, it says so instead of clicking.
- Clicks that would buy, book, send, post, submit, delete or run a downloaded program are refused
  for now. So are clicks in a page whose form Review card is open.
- Apps that don't describe their contents to Windows (some games and custom-drawn apps) need
  Claude: it looks at a screenshot with numbered boxes or a grid over it and picks from that.
- It says "Clicked", not "done": it can't always tell whether the page reacted. The first look at a
  browser page takes about half a second while the browser builds its description. Chrome's stacked
  toolbars count as one row. Firefox isn't tested yet.

### Browsing and the browser helper

Companion uses **Chrome** for sites and links unless you pick Edge or the Windows default in
Settings → Apps → Browser.

The **browser helper** is a small extension that lets it read and use pages exactly: what's on the
page rather than what Windows' accessibility interface reports, so pointing is quicker and more
precise, and tabs, cookie banners, finding, reading and comparing pages work. Set it up once:

1. Settings → Apps → Browser helper → **Set up**. Chrome's extensions page and the helper's folder
   open.
2. In Chrome, turn on **Developer mode** (top right), click **Load unpacked** and pick that folder.
3. The card changes to **Connected**. Chrome may show a notice about developer-mode extensions;
   that's expected.

The extension only talks to a small program from Companion on your PC, and that program only talks
to the running app, over a channel only your Windows account can open. Pages are read only when
you ask for something. Without the helper, the browser commands still work through Windows'
accessibility interface, with less detail, and say so.

## Install and run

Requirements: Windows 10/11, [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org/) and
[Rust](https://rustup.rs/). The orb uses Windows' built-in WebView2.

```powershell
uv sync                    # Python 3.12 environment for the assistant's core
                           # (NVIDIA graphics card: uv sync --extra gpu, see "Using it")
cd shell
npm install                # once: the build tool for the orb
npm run build              # builds the app (a few minutes the first time)
cd ..
uv run companion install   # adds "Companion" to your Start menu and desktop
```

Then start **Companion** from the Start menu or the desktop, like any app. Its tray icon (by the
clock) has **Start with Windows** if you want it running from login, and **Quit**.
`uv run companion uninstall` removes the app, its shortcuts and the Start-with-Windows entry.
Nothing needs admin rights, and everything goes in your own user folders.

The app runs its core from this project folder, which `companion install` records beside the app. If
you move the folder, run `uv sync` and `uv run companion install` in its new place; until then the
orb says it can't find it. A standalone installer comes in a later phase.

For development:

```powershell
cd shell; npm run dev                   # run the orb without installing it
uv run companion devbox                 # the old test box: type, see how each command is read
uv run companion route "open you too"   # show how a command is read; does nothing
uv run companion run "volume 30"        # run one command
uv run companion apps                   # the apps the router knows about
uv run companion bench                  # time the voice pipeline; nothing on the PC is touched
uv run companion bench C:\my-wavs       # the same with your own recordings (16-bit mono WAV)
uv run pytest                           # core tests (no real windows are touched)
cd shell; npm test                      # the orb page's and Settings' logic, the orb engine's shapes
cd shell/src-tauri; cargo test          # window placement
uv run python tools/make_icon.py        # redraw the app icon (every size drawn on its own)
```

To see the orb itself, open `orb/orb-demo.html` in a browser: every style, state and shape, at
preview size and at the real overlay size.

## Privacy and your data

- The router and all the speech models run on your PC. The microphone is only open while it's
  listening (after the hotkey, or briefly after it speaks). Audio is never saved. What the
  assistant says is made on your PC too; no text is sent anywhere to be spoken.
- Installing the Scottish and Irish voices downloads from PyPI, download.pytorch.org, Hugging Face
  and openslr.org. Nothing about you is sent; the speech engine runs with Hugging Face telemetry off.
- **What goes to Claude**, only for requests the router can't handle, and only with your key: what
  you asked, the last few turns, how your screens are laid out, the titles of open windows, and a
  short clipboard preview. Email addresses, card and phone numbers and keys are taken out of the
  titles and clipboard first. A screenshot is sent only when Claude asks to look, and it's never
  saved. Built-in commands never reach Claude.
- Your settings, layouts and the action log are stored in `%APPDATA%\Companion\`, never in this
  folder. The log redacts anything that looks like a key, an email address or a card number.
- Personal details you add for filling in forms are encrypted (`vault.enc` in the same folder), with
  the key in Windows Credential Manager. Claude only ever sees which details exist, never
  their values.
- You can paste **your own** Anthropic API key in Settings → Brain. It's kept in Windows Credential
  Manager, never in a file, and any usage costs go to your own Anthropic account. The spend shown
  in Settings is an estimate from token counts; the Anthropic Console has the exact bill. Without a
  key the app keeps working in router-only mode.
- **Research**: the searching is done by Anthropic's web search for your key, so your question
  goes to Anthropic and its search provider, and each search costs $0.01 on top of tokens
  (Settings → Brain counts them). Proof screenshots are taken by a hidden Chrome (or Edge) on your PC
  with a fresh, empty profile each time, so sites see a visit with no cookies or sign-ins; the
  profile is deleted afterwards, downloads are refused, and the screenshots are only kept in
  memory while the card is open.
- Sensitive actions (sending, submitting forms, paying, deleting, admin commands) always need a
  Review card. The code refuses to run them without a click on the card, whatever Claude's plan
  says; the prompt alone isn't trusted to stop them. Claude can't change locked settings either.
- When Claude fills a form, it sees the form's labels and masked values (like `s•••@example.com`),
  never your saved details. Every confirmed card is logged, masked, in
  `%APPDATA%\Companion\confirmations.jsonl`, and receipts stay in the `receipts` folder there.

## Contributing

Before your first commit, install the hooks that block secrets and personal data:

```powershell
winget install Gitleaks.Gitleaks
uv tool install pre-commit
pre-commit install
```

Never commit an API key, even for testing. If one is ever committed, revoke it in the Anthropic
Console straight away: deleting the commit doesn't remove it from git history.

# Companion

A desktop assistant for Windows that can do anything you can do with a keyboard and mouse. A fast
local router handles everyday commands instantly, with no network and no AI tokens. Claude handles
only the requests that need real understanding.

> **Status: Phase 2.** The local router, executor and voice work. You can talk to it or type into a
> test box. The floating orb, the setup wizard and the Claude integration are still to come
> (see [SPEC.md](SPEC.md)).

## What works now

Say these (press **Ctrl+Space** from any app) or type them into the test box:

| Say | What happens |
|---|---|
| `open spotify`, `launch vs code`, `open you too` | Brings the app to the front if it's already open; otherwise launches it on your current monitor. Misheard names still work. |
| `play lofi on youtube`, `open youtube and play X` | Types your search into YouTube's search box, skips ads and Shorts, plays the first real video, and checks that it's playing. |
| `play bohemian rhapsody on spotify` | The same in the Spotify app: types the search and presses play on the top result. |
| `pause`, `next`, `volume 30`, `mute`, `a bit louder`, `turn it down to half` | Media and volume control. |
| `move this to my other monitor`, `snap left`, `put it in the top right` | Moves and snaps windows to monitors, halves or quarters. |
| `minimise this and put it on the left so I can see both` | Runs both steps on the same window. |
| `press ctrl shift t`, `type hello`, `scroll down`, `copy`, `new tab`, `alt tab` | Keyboard and mouse input. |
| `timer 10 minutes`, `remind me in 20 mins to take the pizza out` | Timers with a Windows notification. |
| `wifi off`, `bluetooth on`, `brightness 50`, `make the screen darker`, `lock pc` | System settings. |
| `screenshot this`, `screenshot main monitor` | Saves to your Screenshots folder and copies to the clipboard. |
| `save this layout as study`, `study mode` | Saves and restores where your windows are. |
| `be purple`, `talk faster` | Changes appearance and voice settings. |
| `undo that` | Reverses the last action that can be undone. |
| `open spotify, no, youtube`, `never mind`, `thanks` | Corrections mid-sentence and small talk. |

## Talking to it

- Press **Ctrl+Space** anywhere (or the 🎤 button) and speak. It stops listening when you pause.
- It answers out loud and then listens for about 4 seconds, so you can follow up ("and snap it
  left", "a bit louder") without pressing anything. Press Ctrl+Space again to cut it off.
- If it isn't sure it heard you right and the action matters, it reads it back first ("Did you
  say…?"): answer yes or no.
- Speech recognition (faster-whisper), the voice (Piper) and speech detection (Silero) all run on
  your PC. Nothing you say leaves it. The models (about 670 MB in Balanced mode) download the
  first time you talk.
- Change the hotkey with `assistant.push_to_talk` in `%APPDATA%\Companion\settings.json` if
  Ctrl+Space clashes with another app (it's VS Code's suggest shortcut, for example).

Anything else, such as questions, emails, forms, purchases, deletions or unclear requests, is
marked for Claude. Claude isn't connected yet, so for now those requests just report that.

## Run it

Requirements: Windows 10/11, [uv](https://docs.astral.sh/uv/).

```powershell
uv sync                 # creates .venv with Python 3.12 and the dependencies
uv run companion        # opens the test box
```

Press Ctrl+Space from any app and speak, or click into the window you want to control, then click
into the test box and type a command.
"This" means the window you were using just before the box. Tick **Dry run** to see how a command
would be understood without doing anything.

Other commands:

```powershell
uv run companion route "open you too"   # show how a command is read; does nothing
uv run companion run "volume 30"        # run one command
uv run companion repl                   # type commands in the terminal
uv run companion apps                   # the apps the router knows about
uv run pytest                           # tests (no real windows are touched)
```

## Privacy and your data

- **Nothing is sent anywhere yet.** The router and all the speech models run on your PC. The
  microphone is only open while it's listening (after the hotkey, or briefly after it speaks).
  Audio is never saved.
- Your settings, layouts and the action log are stored in `%APPDATA%\Companion\`, never in this
  folder. The log redacts anything that looks like a key, an email address or a card number.
- When Claude is added, you'll paste **your own** Anthropic API key into the setup wizard. It's kept
  in Windows Credential Manager, never in a file, and any usage costs go to your own Anthropic
  account. Without a key, the app keeps working in router-only mode.
- Sensitive actions (sending, submitting forms, paying, deleting, admin commands) will always show
  a Review card. The code refuses to run them without your click; the prompt alone isn't trusted
  to stop them.

## Contributing

Before your first commit, install the hooks that block secrets and personal data:

```powershell
winget install Gitleaks.Gitleaks
uv tool install pre-commit
pre-commit install
```

Never commit an API key, even for testing. If one is ever committed, revoke it in the Anthropic
Console straight away: deleting the commit doesn't remove it from git history.

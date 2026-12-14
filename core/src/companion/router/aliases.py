"""Known sites, spoken/misheard name variants and colour names.

Misheard variants are applied to a *name slot* (the "X" in "open X"), never to the whole
sentence, so "play you too on spotify" still searches Spotify for "you too" (the band U2).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    name: str          # canonical key, e.g. "youtube"
    url: str
    title_hint: str    # text the browser tab title should contain once loaded


SITES: dict[str, Site] = {s.name: s for s in [
    Site("youtube", "https://www.youtube.com", "YouTube"),
    Site("gmail", "https://mail.google.com", "Gmail"),
    Site("google", "https://www.google.com", "Google"),
    Site("google drive", "https://drive.google.com", "Drive"),
    Site("google docs", "https://docs.google.com", "Docs"),
    Site("google calendar", "https://calendar.google.com", "Calendar"),
    Site("google maps", "https://maps.google.com", "Maps"),
    Site("google translate", "https://translate.google.com", "Translate"),
    Site("outlook", "https://outlook.office.com/mail/", "Outlook"),
    Site("github", "https://github.com", "GitHub"),
    Site("reddit", "https://www.reddit.com", "Reddit"),
    Site("netflix", "https://www.netflix.com", "Netflix"),
    Site("twitch", "https://www.twitch.tv", "Twitch"),
    Site("amazon", "https://www.amazon.co.uk", "Amazon"),
    Site("bbc", "https://www.bbc.co.uk", "BBC"),
    Site("bbc news", "https://www.bbc.co.uk/news", "BBC News"),
    Site("wikipedia", "https://en.wikipedia.org", "Wikipedia"),
    Site("whatsapp", "https://web.whatsapp.com", "WhatsApp"),
    Site("spotify", "https://open.spotify.com", "Spotify"),
    Site("discord", "https://discord.com/app", "Discord"),
    Site("linkedin", "https://www.linkedin.com", "LinkedIn"),
    Site("instagram", "https://www.instagram.com", "Instagram"),
    Site("x", "https://x.com", "X"),
    Site("claude", "https://claude.ai", "Claude"),
    Site("chatgpt", "https://chatgpt.com", "ChatGPT"),
]}

# spoken / misheard variant -> canonical name (site key or installed-app name, lower-case)
NAME_ALIASES: dict[str, str] = {
    # youtube
    "you too": "youtube", "you tube": "youtube", "u tube": "youtube", "yu tube": "youtube",
    "you to": "youtube", "youtube dot com": "youtube", "yt": "youtube",
    # gmail / google
    "g mail": "gmail", "gee mail": "gmail", "g-mail": "gmail", "jeemail": "gmail",
    "my email": "gmail", "my emails": "gmail", "email": "gmail",
    "google docs": "google docs", "docs": "google docs", "drive": "google drive",
    "calendar": "google calendar", "maps": "google maps", "google map": "google maps",
    "translate": "google translate",
    # other sites
    "git hub": "github", "red it": "reddit", "read it": "reddit", "net flicks": "netflix",
    "netflicks": "netflix", "twitter": "x", "chat gpt": "chatgpt", "chat g p t": "chatgpt",
    "what's app": "whatsapp", "whats app": "whatsapp", "linked in": "linkedin",
    "insta": "instagram", "b b c": "bbc", "wiki": "wikipedia",
    # apps (canonical = the installed app's Start-menu name, lower-case)
    "vs code": "visual studio code", "v s code": "visual studio code", "vscode": "visual studio code",
    "vee ess code": "visual studio code", "visual studio code": "visual studio code",
    "chrome": "google chrome", "google chrome": "google chrome", "crome": "google chrome",
    "edge": "microsoft edge", "microsoft edge": "microsoft edge",
    "spot if i": "spotify", "spot a fi": "spotify", "spotty fi": "spotify", "spotfy": "spotify",
    "disc cord": "discord", "this cord": "discord", "discourse": "discord",
    "file explorer": "file explorer", "explorer": "file explorer", "my files": "file explorer",
    "files": "file explorer",
    "calculator": "calculator", "calc": "calculator",
    "settings": "settings", "windows settings": "settings",
    "task manager": "task manager", "terminal": "terminal", "command prompt": "command prompt",
    "cmd": "command prompt", "power shell": "windows powershell", "powershell": "windows powershell",
    "word": "word", "microsoft word": "word", "excel": "excel", "microsoft excel": "excel",
    "powerpoint": "powerpoint", "power point": "powerpoint", "notepad": "notepad",
    "note pad": "notepad", "steam": "steam", "teams": "microsoft teams",
    "microsoft teams": "microsoft teams", "obs": "obs studio",
}

# names that are both a site and an installed app: the app wins unless the user says
# "website", "in the browser", "go to", etc.
SITE_WORDS = ("website", "site", "web", "in the browser", "in my browser", "in chrome", "online", "web app")

COLOURS: dict[str, str] = {
    "cyan": "#38E1FF", "blue": "#3D7BFF", "light blue": "#7CC4FF", "navy": "#2A3F9E",
    "purple": "#A47CFF", "violet": "#8F6BFF", "lilac": "#C4A8FF", "pink": "#FF6FB5",
    "magenta": "#FF4FD8", "red": "#FF5C5C", "orange": "#FF9A3C", "amber": "#FFB547",
    "yellow": "#FFE15C", "gold": "#FFC93C", "green": "#45F29A", "lime": "#A6FF4D",
    "mint": "#7DFFCB", "teal": "#2FD3C1", "turquoise": "#3FE0D0", "white": "#F2F5FA",
    "silver": "#C9D1DE", "grey": "#9AA4B8", "gray": "#9AA4B8",
}

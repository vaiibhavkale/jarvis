"""The tool set: every action Jarvis can take, with its safety tier.

Each tool takes a context and keyword arguments and returns the sentence to speak
(or "" to stay quiet). Raise ToolError for a failure the user should hear about.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .backend import App, Backend
from .matching import best, best_window, norm, score


class ToolError(Exception):
    pass


@dataclass
class Tool:
    name: str
    fn: Callable
    description: str
    params: dict[str, str] = field(default_factory=dict)   # name -> description (for the LLM)
    tier: str = "safe"                                      # safe | sensitive
    llm: bool = True                                        # may the LLM router call it?


@dataclass
class Ctx:
    backend: Backend
    cfg: object
    say: Callable[[str], None] = lambda text: None
    stop_speaking: Callable[[], None] = lambda: None
    sleep: Callable[[], None] = lambda: None
    set_dictation: Callable[[bool], None] = lambda on: None
    schedule: Callable[[float, str], None] = lambda seconds, label: None
    pause: Callable[[float], None] = lambda seconds: None     # waits for the screen to catch up
    memory: dict = field(default_factory=dict)                # short-term context: last contact, last app
    store: object = None                                      # long-term memory (jarvis.memory.Memory)
    persona: object = None


SITES = {
    "youtube": "https://www.youtube.com", "you tube": "https://www.youtube.com",
    "you two": "https://www.youtube.com", "u tube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "github": "https://github.com", "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com",
    "chat gpt": "https://chatgpt.com", "claude": "https://claude.ai", "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com", "google drive": "https://drive.google.com",
    "drive": "https://drive.google.com", "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com", "twitter": "https://x.com", "linkedin": "https://www.linkedin.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com",
    "amazon": "https://www.amazon.in", "netflix": "https://www.netflix.com",
    "wikipedia": "https://www.wikipedia.org", "reddit": "https://www.reddit.com",
    "stack overflow": "https://stackoverflow.com", "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com", "google meet": "https://meet.google.com",
    "hugging face": "https://huggingface.co", "hacker news": "https://news.ycombinator.com",
}

SEARCH = {
    "google": "https://www.google.com/search?q={q}", "youtube": "https://www.youtube.com/results?search_query={q}",
    "bing": "https://www.bing.com/search?q={q}", "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}", "github": "https://github.com/search?q={q}",
    "maps": "https://www.google.com/maps/search/{q}", "google maps": "https://www.google.com/maps/search/{q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}", "stack overflow": "https://stackoverflow.com/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}", "spotify": "https://open.spotify.com/search/{q}",
}

USER_FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures",
                "music": "Music", "videos": "Videos", "home": "", "home folder": "", "user folder": ""}

SETTINGS = {
    "settings": "ms-settings:", "windows settings": "ms-settings:", "wifi settings": "ms-settings:network-wifi",
    "wi-fi settings": "ms-settings:network-wifi", "network settings": "ms-settings:network",
    "bluetooth settings": "ms-settings:bluetooth", "bluetooth": "ms-settings:bluetooth",
    "display settings": "ms-settings:display", "sound settings": "ms-settings:sound",
    "windows update": "ms-settings:windowsupdate", "battery settings": "ms-settings:batterysaver",
    "notification settings": "ms-settings:notifications",
}

# Spoken shorthand -> Start-menu name. User aliases from config.toml are checked first.
APP_ALIASES = {
    "chrome": "Google Chrome", "browser": "Google Chrome", "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code", "code": "Visual Studio Code", "edge": "Microsoft Edge",
    "explorer": "File Explorer", "files": "File Explorer", "file manager": "File Explorer",
    "cmd": "Command Prompt", "command line": "Command Prompt", "powershell": "Windows PowerShell",
    "calc": "Calculator", "word": "Word", "excel": "Excel", "powerpoint": "PowerPoint", "outlook": "Outlook",
    "teams": "Microsoft Teams", "store": "Microsoft Store", "photos": "Photos", "camera": "Camera",
    "snipping tool": "Snipping Tool", "clock": "Clock", "whatsapp": "WhatsApp",
}

# Always-available Windows programs, used when the Start-menu index has no match.
BUILTIN_APPS = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe", "file explorer": "explorer.exe",
    "command prompt": "cmd.exe", "task manager": "taskmgr.exe", "terminal": "wt.exe",
    "windows powershell": "powershell.exe", "control panel": "control.exe", "wordpad": "write.exe",
}

_app_cache: tuple[float, dict[str, App]] = (0.0, {})


def app_index(ctx: Ctx, refresh: bool = False) -> dict[str, App]:
    """Display name -> App, rebuilt at most every two minutes."""
    global _app_cache
    stamp, apps = _app_cache
    if refresh or not apps or time.monotonic() - stamp > 120:
        apps = {a.name: a for a in ctx.backend.list_apps()}
        for name, exe in BUILTIN_APPS.items():
            if not any(norm(n) == name for n in apps):
                apps[name.title()] = App(name.title(), exe)
        _app_cache = (time.monotonic(), apps)
    return apps


def _strip(target: str) -> str:
    t = re.sub(r"^(?:the|my|a|an)\s+", "", target.strip().lower())
    return re.sub(r"\s+(?:app|application|program|website|site|page)$", "", t)


def _as_url(spoken: str) -> str | None:
    """'github dot com slash anthropics', 'example.com' -> https URL."""
    s = spoken.strip().lower()
    s = re.sub(r"\s+dot\s+", ".", s)
    s = re.sub(r"\s+slash\s+", "/", s)
    s = re.sub(r"^(?:https?://)", "", s)
    if re.fullmatch(r"[a-z0-9-]+(?: [a-z0-9-]+)*\.[a-z]{2,}(?:\.[a-z]{2,})?(?:/\S*)?", s):
        return "https://" + s.replace(" ", "")
    return None


def resolvable(ctx: Ctx, target: str, browser: str = "") -> bool:
    """True when "open <target>" clearly names one known app, site, folder or address.

    "open chrome" does; "open new chat in claude" does not, and is better handed to the AI model.
    """
    t = _strip(target)
    if not t:
        return False
    cfg = ctx.cfg
    if t in cfg.sites or t in cfg.folders or t in SITES or t in SETTINGS or _as_url(t):
        return True
    if re.sub(r"\s+(?:folder|directory)$", "", t) in USER_FOLDERS:
        return True
    if browser:
        return len(t.split()) == 1
    wanted = cfg.aliases.get(t) or APP_ALIASES.get(t) or t
    return best(wanted, app_index(ctx), cutoff=88) is not None


# ---------------------------------------------------------------- the tools
def t_open(ctx: Ctx, target: str, prefer: str = "", browser: str = "") -> str:
    t = _strip(target)
    if not t:
        raise ToolError("Open what?")
    cfg = ctx.cfg
    if browser:                              # "open youtube in chrome": a page, in that browser
        url = cfg.sites.get(t) or SITES.get(t) or _as_url(t)
        if url is None and len(t.split()) == 1:
            url = "https://www." + re.sub(r"[^a-z0-9-]", "", t) + ".com"
        if url is None:                          # "my profile vibrant": search for it rather than guess a site
            ctx.backend.open_url(SEARCH["google"].format(q=urllib.parse.quote_plus(target)), browser)
            return f"Searching for {target} in {browser}."
        ctx.backend.open_url(url, browser)
        return f"Opening {t} in {browser}."

    if t in cfg.sites:
        ctx.backend.open_url(cfg.sites[t])
        return f"Opening {t}."
    if t in cfg.folders:
        ctx.backend.open_path(cfg.folders[t])
        return f"Opening {t}."
    url = _as_url(t)
    if url:
        ctx.backend.open_url(url)
        return f"Opening {url.split('//', 1)[1]}."

    folder_key = re.sub(r"\s+(?:folder|directory)$", "", t)
    if folder_key in USER_FOLDERS and (folder_key != t or t not in ("music", "videos", "pictures", "home")):
        ctx.backend.open_path(str(Path.home() / USER_FOLDERS[folder_key]))
        return f"Opening {folder_key}."
    if t in SETTINGS:
        ctx.backend.open_url(SETTINGS[t])
        return f"Opening {t}."

    apps = app_index(ctx)
    wanted = cfg.aliases.get(t) or APP_ALIASES.get(t) or t
    strong = best(wanted, apps, cutoff=88)
    if strong and prefer != "url":
        ctx.backend.launch(strong)
        return f"Opening {strong.name}."
    if t in SITES:
        ctx.backend.open_url(SITES[t])
        return f"Opening {t}."
    if folder_key in USER_FOLDERS:
        ctx.backend.open_path(str(Path.home() / USER_FOLDERS[folder_key]))
        return f"Opening {folder_key}."
    if prefer == "url":
        ctx.backend.open_url("https://www." + re.sub(r"[^a-z0-9-]", "", t) + ".com")
        return f"Opening {t}."
    weak = strong or best(wanted, apps, cutoff=72)
    if weak:
        ctx.backend.launch(weak)
        return f"Opening {weak.name}."
    raise ToolError(f"I couldn't find anything called {target}.")


def t_open_file(ctx: Ctx, query: str) -> str:
    hits = ctx.backend.find_files(_strip(query))
    if not hits:
        raise ToolError(f"I couldn't find a file called {query}.")
    ctx.backend.open_path(hits[0])
    return f"Opening {os.path.basename(hits[0])}."


_SELECTION = {"this", "that", "it", "this text", "the selected text", "selected text", "the selection",
              "selection", "what i selected", "the highlighted text", "this word", "these words"}


def _resolve(ctx: Ctx, query: str) -> str:
    """'this' / 'the selected text' -> whatever is highlighted on screen right now."""
    if query.strip().lower() not in _SELECTION:
        return query
    text = " ".join(ctx.backend.selected_text().split())
    if not text:
        raise ToolError("Nothing is selected. Highlight some text first, or tell me what to search for.")
    return text[:300]


def t_web_search(ctx: Ctx, query: str, engine: str = "google", browser: str = "") -> str:
    query = _resolve(ctx, query)
    template = SEARCH.get(engine.lower(), SEARCH["google"])
    ctx.backend.open_url(template.format(q=urllib.parse.quote_plus(query)), browser)
    ctx.memory.pop("youtube_window", None)
    ctx.memory.pop("youtube_video", None)
    ctx.memory["youtube_search"] = (query, browser, time.monotonic()) if engine.lower() == "youtube" else None
    return f"Searching {engine} for {query[:60]}."


def t_open_video_result(ctx: Ctx) -> str:
    saved = ctx.memory.get("youtube_window")
    current = ctx.backend.active_window()
    if saved and (not current or current.handle != saved.handle):
        ctx.backend.focus_window(saved)
        current = ctx.backend.active_window()
        if not current or current.handle != saved.handle:
            raise ToolError("I couldn't return to the YouTube results window.")
    screen = ctx.backend.describe_screen()
    title = screen.get("window", "").lower()
    if "youtube" not in title:
        raise ToolError("Bring the YouTube results window to the front.")
    items = screen.get("items", [])
    selected = ctx.memory.get("youtube_video")
    if selected:
        items = [item for item in items if item.get("name") == selected]
    for item in items:
        if item.get("kind") == "Hyperlink" and (selected or item.get("href") and "/watch?" in item["href"]):
            if ctx.backend.click_control(item["name"], kinds=("video_link",)):
                return "Opening the video."
        url = urllib.parse.urlsplit(item.get("href", ""))
        if url.scheme != "https" or url.hostname not in {"www.youtube.com", "youtube.com", "m.youtube.com"}:
            continue
        video = urllib.parse.parse_qs(url.query).get("v", [""])[0]
        if url.path == "/watch" and re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            ctx.backend.hotkey("ctrl+l")
            ctx.backend.type_text("https://www.youtube.com/watch?v=" + video)
            ctx.backend.hotkey("enter")
            return "Opening the video."
    raise ToolError("I couldn't identify a video link in the current results.")


# ------------------------------------------------- working inside other apps
# How to reach "find a person / thing" in apps that have their own search.
#   search: keys that focus the app's search box (tried if no search box is found by name)
#   pick:   keys that open the first result once the name is typed
APP_RECIPES = {
    "whatsapp": {"app": "WhatsApp", "search": "ctrl+f", "pick": "enter"},
    "slack": {"app": "Slack", "search": "ctrl+k", "pick": "enter"},
    "discord": {"app": "Discord", "search": "ctrl+k", "pick": "enter"},
    "telegram": {"app": "Telegram", "search": "ctrl+f", "pick": "enter"},
    "teams": {"app": "Microsoft Teams", "search": "ctrl+e", "pick": "enter"},
    "microsoft teams": {"app": "Microsoft Teams", "search": "ctrl+e", "pick": "enter"},
}
BROWSERS = {"chrome", "google chrome", "edge", "microsoft edge", "firefox", "brave", "opera"}


def searchable_app(app: str) -> bool:
    """True when t_app_search has a dedicated way to search in this app."""
    key = _strip(app)
    return key in APP_RECIPES or key in BROWSERS or key in SEARCH or key in (
        "spotify", "browser", "my browser", "the browser", "file explorer", "explorer", "files", "my files",
        "this pc", "my computer", "start", "start menu", "windows")


def _bring_up(ctx: Ctx, app: str, timeout: float = 10.0) -> None:
    """Focus the app's window, starting the app first if it is not running."""
    w = _find_window(ctx, app)
    if w is None:
        t_open(ctx, app)
        waited = 0.0
        while w is None and waited < timeout:
            ctx.pause(0.5)
            waited += 0.5
            w = _find_window(ctx, app)
            if ctx.backend.name == "dry-run":
                break
        ctx.pause(1.5)                       # let it finish drawing
    if w is not None:
        ctx.backend.focus_window(w)
        ctx.pause(0.6)


def _focus_search(ctx: Ctx, fallback_keys: str) -> None:
    if not ctx.backend.click_control("search", kinds=("edit",)):
        ctx.backend.hotkey(fallback_keys)
    ctx.pause(0.4)
    ctx.backend.hotkey("ctrl+a")             # replace whatever was typed there before


def t_open_chat(ctx: Ctx, name: str, app: str = "whatsapp") -> str:
    key = _strip(app) or "whatsapp"
    recipe = APP_RECIPES.get(key)
    if recipe is None:
        raise ToolError(f"I don't know how to open chats in {app} yet.")
    name = re.sub(r"'s$", "", name.strip())
    if name.lower() in ("him", "her", "them", "that person", "the same person"):   # "tell him ..."
        name = ctx.memory.get("contact", "")
        if app in ("", "whatsapp") and ctx.memory.get("chat_app"):
            key, recipe = ctx.memory["chat_app"], APP_RECIPES.get(ctx.memory["chat_app"])
        if not name:
            raise ToolError("I'm not sure who you mean. Say the name.")
    if name.lower() in ("this", "that", "it", "the", ""):
        raise ToolError("Whose chat? Say the name, like: open Rahul's chat in WhatsApp.")
    ctx.memory["contact"], ctx.memory["chat_app"] = name, key
    _bring_up(ctx, recipe["app"])
    _focus_search(ctx, recipe["search"])
    ctx.backend.type_text(name)
    ctx.pause(1.1)                           # results appear
    if not ctx.backend.click_control(name, kinds=("item",)):
        ctx.backend.hotkey(recipe["pick"])
    ctx.pause(0.6)
    return f"Opening {name.title()} in {recipe['app']}."


def t_message(ctx: Ctx, name: str, text: str, app: str = "whatsapp", send: bool = False) -> str:
    t_open_chat(ctx, name, app)
    ctx.pause(0.6)
    ctx.backend.type_text(text)
    who = ctx.memory.get("contact", name).title()
    if send:                                     # the owner said "send ...": they asked for it to go
        ctx.pause(0.3)
        ctx.backend.hotkey("enter")
        return f"Sent to {who}."
    who = ctx.memory.get("contact", name).title()
    return f"I've typed it for {who}. Say send it to send."


def t_app_search(ctx: Ctx, query: str, app: str) -> str:
    key = _strip(app)
    query = _resolve(ctx, query)
    if key in BROWSERS or key in ("browser", "my browser", "the browser"):
        return t_web_search(ctx, query, "google", key if key in BROWSERS else "")
    if key in SEARCH and key != "spotify":
        return t_web_search(ctx, query, key)
    if key == "spotify":
        ctx.backend.open_url("spotify:search:" + urllib.parse.quote(query))
        return f"Searching Spotify for {query}."
    if key in ("file explorer", "explorer", "files", "my files", "this pc", "my computer"):
        ctx.backend.open_url("search-ms:query=" + urllib.parse.quote(query))
        return f"Searching your files for {query}."
    if key in ("start", "start menu", "windows"):
        ctx.backend.hotkey("win")
        ctx.pause(0.6)
        ctx.backend.type_text(query)
        return ""
    recipe = APP_RECIPES.get(key)
    _bring_up(ctx, recipe["app"] if recipe else app)
    _focus_search(ctx, recipe["search"] if recipe else "ctrl+f")
    ctx.backend.type_text(query)
    ctx.pause(0.3)
    if not recipe:
        ctx.backend.hotkey("enter")
    return ""


def _find_window(ctx: Ctx, target: str):
    windows = ctx.backend.list_windows()
    t = _strip(target)
    wanted = ctx.cfg.aliases.get(t) or APP_ALIASES.get(t) or t
    return best_window(wanted, windows) or (best_window(t, windows) if wanted != t else None)


def t_focus_window(ctx: Ctx, target: str) -> str:
    w = _find_window(ctx, target)
    if not w:
        # Not open yet: "switch to Spotify" should still get you there.
        return t_open(ctx, target)
    ctx.backend.focus_window(w)
    return ""


def t_close_window(ctx: Ctx, target: str = "") -> str:
    w = _find_window(ctx, target) if target else ctx.backend.active_window()
    if not w:
        raise ToolError(f"I don't see a {target} window." if target else "There's no window to close.")
    ctx.backend.close_window(w)
    return ""


def t_window_state(ctx: Ctx, state: str, target: str = "") -> str:
    w = _find_window(ctx, target) if target else ctx.backend.active_window()
    if not w:
        raise ToolError(f"I don't see a {target} window." if target else "There's no active window.")
    ctx.backend.set_window_state(w, state)
    return ""


def t_list_windows(ctx: Ctx) -> str:
    windows = ctx.backend.list_windows()
    if not windows:
        return "Nothing is open."
    names = []
    for w in windows[:8]:
        name = w.title.split(" - ")[-1].strip() or w.process
        if name and name not in names:
            names.append(name)
    return f"You have {len(windows)} windows open: " + ", ".join(names) + "."


def t_describe_window(ctx: Ctx) -> str:
    w = ctx.backend.active_window()
    return f"You're in {w.title}." if w and w.title else "I can't tell which window is active."


def t_press_keys(ctx: Ctx, keys: str) -> str:
    ctx.backend.hotkey(keys.lower().replace(" ", ""))
    return ""


def t_type_text(ctx: Ctx, text: str, send: bool = False, app: str = "") -> str:
    if app:
        w = _find_window(ctx, app)
        if w is None:
            raise ToolError(f"{app.title()} is not open.")
        ctx.backend.focus_window(w)
        ctx.pause(0.5)
    ctx.backend.type_text(text)
    if send:
        ctx.pause(0.3)
        ctx.backend.hotkey("enter")
        return "Sent."
    return ""


def t_move_pointer(ctx: Ctx, direction: str, pixels: int = 120) -> str:
    vectors = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
    dx, dy = vectors[direction]
    distance = int(pixels)
    if distance < 1:
        raise ValueError("Choose a positive distance in pixels.")
    ctx.backend.move_pointer(dx * distance, dy * distance)
    return "Moved."


def t_scroll(ctx: Ctx, direction: str = "down", amount: int = 6) -> str:
    ctx.backend.scroll(int(amount) if direction == "up" else -int(amount))
    return ""


def t_click_element(ctx: Ctx, name: str, button: str = "left") -> str:
    hit = ctx.backend.click_control(name, button)
    if hit:
        return ""
    # Nothing in the accessibility tree: look for the words on screen instead.
    q = norm(name)
    top, top_score = None, 0.0
    for item in ctx.backend.ocr(active_only=True):
        s = 100.0 if norm(item.text) == q else 90.0 if q and q in norm(item.text) else score(q, item.text)
        if s > top_score:
            top, top_score = item, s
    if top and top_score >= 80 and (top.x or top.y):
        ctx.backend.click_at(top.x, top.y, button)
        return ""
    raise ToolError(f"I can't see {name} on screen.")


def t_read_screen(ctx: Ctx) -> str:
    texts = [t for t in ctx.backend.window_texts() if t and len(t.strip()) > 1]
    if len(texts) < 4:
        texts = [i.text for i in ctx.backend.ocr(active_only=True) if len(i.text.strip()) > 1]
    if not texts:
        return "I can't read anything on this screen."
    out, seen, length = [], set(), 0
    for t in texts:
        t = t.strip()
        if t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(t)
        length += len(t)
        if length > 450:
            break
    w = ctx.backend.active_window()
    where = f"In {w.title.split(' - ')[-1]}: " if w and w.title else ""
    return where + ". ".join(out) + "."


def t_screenshot(ctx: Ctx) -> str:
    folder = Path.home() / "Pictures" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screenshot-{dt.datetime.now():%Y%m%d-%H%M%S}.png"
    ctx.backend.screenshot(str(path))
    return "Screenshot saved to Pictures."


def t_volume(ctx: Ctx, change: int = 0, set: int | None = None, mute: bool = False) -> str:  # noqa: A002
    if mute:
        ctx.backend.volume_mute()
    elif set is not None:
        ctx.backend.volume_set(max(0, min(100, int(set))))
    elif change:
        ctx.backend.volume_change(int(change))
    return ""


def t_media(ctx: Ctx, key: str) -> str:
    if key not in ("playpause", "nexttrack", "prevtrack"):
        raise ToolError("I don't know that media key.")
    ctx.backend.media_key(key)
    return ""


def t_lock(ctx: Ctx) -> str:
    ctx.backend.lock()
    return ""


def t_power(ctx: Ctx, action: str) -> str:
    if action not in ("shutdown", "restart", "hibernate"):
        raise ToolError("I can only shut down, restart or hibernate.")
    ctx.backend.power(action)
    return {"shutdown": "Shutting down.", "restart": "Restarting.", "hibernate": "Hibernating."}[action]


def t_system_status(ctx: Ctx, what: str = "all") -> str:
    s = ctx.backend.system_status()
    battery = None
    if s.get("battery") is not None:
        battery = f"Battery at {s['battery']} percent" + (", charging" if s.get("plugged") else ", on battery")
    if what == "battery":
        return (battery or "This computer has no battery") + "."
    parts = [battery] if battery else []
    parts.append(f"processor at {s['cpu']} percent" if parts else f"Processor at {s['cpu']} percent")
    parts.append(f"memory at {s['memory']} percent")
    verdict = "All systems nominal." if s["cpu"] < 85 and s["memory"] < 90 else "The system is under load."
    return ", ".join(parts) + ". " + verdict


def t_weather(ctx: Ctx, place: str = "") -> str:
    query = "weather " + place if place else "weather today"
    ctx.backend.open_url(SEARCH["google"].format(q=urllib.parse.quote_plus(query)))
    return "Here is the forecast" + (f" for {place.title()}" if place else "") + "."


def t_lookup(ctx: Ctx, question: str) -> str:
    """A question Jarvis cannot answer itself: show the answer in the browser."""
    ctx.backend.open_url(SEARCH["google"].format(q=urllib.parse.quote_plus(question)))
    return ctx.persona.looking_up(question) if ctx.persona else f"Searching for {question}."


def t_thanks(ctx: Ctx) -> str:
    return ctx.persona.thanks() if ctx.persona else "You're welcome."


def t_how_are_you(ctx: Ctx) -> str:
    return ctx.persona.how_are_you() if ctx.persona else "All good."


def t_joke(ctx: Ctx) -> str:
    return ctx.persona.joke() if ctx.persona else "I don't know any jokes."


# ------------------------------------------------------------- long-term memory
def t_remember(ctx: Ctx, text: str) -> str:
    if ctx.store is None:
        raise ToolError("My memory is switched off.")
    text = re.sub(r"^(?:that|this)\s+", "", text.strip(), flags=re.I)
    if not text:
        raise ToolError("Remember what?")
    ctx.store.remember(text)
    return "I'll remember that."


def t_recall(ctx: Ctx, query: str = "") -> str:
    if ctx.store is None:
        raise ToolError("My memory is switched off.")
    if not query.strip():
        facts = ctx.store.facts(8)
        return ("Here is what I remember: " + "; ".join(facts) + ".") if facts else "I have nothing saved yet."
    hits = [h for h in ctx.store.search(query, limit=4) if h["kind"] == "fact"] or ctx.store.search(query, limit=2)
    if not hits:
        return f"I don't remember anything about {query}."
    return "; ".join(h["text"] for h in hits) + "."


def t_forget(ctx: Ctx, about: str) -> str:
    if ctx.store is None:
        raise ToolError("My memory is switched off.")
    n = ctx.store.forget(about)
    return "Forgotten." if n else f"I had nothing saved about {about}."


# ------------------------------------------------------------------ developer
def _known_projects(ctx: Ctx) -> dict:
    """Projects the owner has opened through Jarvis before (folder name -> path)."""
    return ctx.memory.setdefault("projects", {})


def _current_project(ctx: Ctx, name: str = "") -> str:
    from . import dev
    if name and name.lower() not in ("this", "this project", "it", "current", "the current project", "here"):
        path = dev.match_project(ctx.cfg, name, _known_projects(ctx))
        if not path:
            raise ToolError(f"I couldn't find a project called {name}.")
        return path
    w = ctx.backend.active_window()
    path = dev.project_from_window(ctx.cfg, w.title) if w is not None and dev.editor_in_front(w) else None
    path = path or ctx.memory.get("project")
    if not path:
        raise ToolError("Which project? Say its name, like: open the hands free assistant project.")
    return path


def t_open_project(ctx: Ctx, name: str, editor: str = "") -> str:
    from . import dev
    path = _current_project(ctx, name)
    key = dev.editor_key(editor) or dev.editor_key(getattr(ctx.cfg, "editor", "")) or "vscode"
    try:
        ctx.backend.open_in_editor(key, path)
    except FileNotFoundError:
        raise ToolError(f"{dev.EDITOR_NAMES.get(key, editor)} doesn't seem to be installed.") from None
    ctx.memory["project"], ctx.memory["editor"] = path, key
    _known_projects(ctx)[Path(path).name] = path
    return f"Opening {Path(path).name} in {dev.EDITOR_NAMES.get(key, key)}."


def t_editor_chat(ctx: Ctx, text: str = "", send: bool = False, editor: str = "") -> str:
    """Open the AI chat of the editor in front (Copilot in VS Code, Cursor's chat ...) and type into it."""
    from . import dev
    wanted = dev.editor_key(editor)
    if wanted:
        target = _find_window(ctx, dev.EDITOR_NAMES[wanted])
        if target is None:
            raise ToolError(f"{dev.EDITOR_NAMES[wanted]} is not open.")
        ctx.backend.focus_window(target)
        ctx.pause(0.5)
    w = ctx.backend.active_window()
    key = wanted or dev.editor_in_front(w) or ctx.memory.get("editor", "")
    if not key:
        raise ToolError("Bring your editor to the front first.")
    keys = (getattr(ctx.cfg, "editor_chat", {}) or {}).get(key) or dev.CHAT_KEYS.get(key, "")
    if not keys:
        raise ToolError(f"I don't know the chat shortcut for {dev.EDITOR_NAMES.get(key, key)}.")
    ctx.backend.hotkey(keys)
    ctx.pause(0.8)
    if text:
        ctx.backend.type_text(text)
        if send:
            ctx.pause(0.2)
            ctx.backend.hotkey("enter")
            return "Sent to the chat."
    return ""


def _git(ctx: Ctx, path: str, *args: str, timeout: float = 60) -> str:
    code, out = ctx.backend.run_git(path, list(args), timeout=timeout)
    if code != 0:
        line = next((l for l in out.splitlines() if l.strip().lower().startswith(("fatal", "error", "hint"))), out[:160])
        raise ToolError(f"Git said: {line.strip()}")
    return out


def t_git_status(ctx: Ctx, project: str = "") -> str:
    from . import dev
    path = _current_project(ctx, project)
    return dev.summarize_status(_git(ctx, path, "status", "--porcelain"))


def t_git_pull(ctx: Ctx, project: str = "") -> str:
    path = _current_project(ctx, project)
    out = _git(ctx, path, "pull", "--ff-only", timeout=120)
    return "Already up to date." if "up to date" in out.lower() else "Pulled the latest changes."


def t_git_commit(ctx: Ctx, message: str = "", project: str = "") -> str:
    from . import dev
    path = _current_project(ctx, project)
    status = _git(ctx, path, "status", "--porcelain")
    if not status.strip():
        return "Nothing to commit."
    message = message.strip() or "Update " + dev.summarize_status(status).split(": ", 1)[-1].rstrip(".")
    _git(ctx, path, "add", "-A")
    _git(ctx, path, "commit", "-m", message[:200])
    return f"Committed: {message[:80]}."


def t_git_push(ctx: Ctx, project: str = "") -> str:
    path = _current_project(ctx, project)
    out = _git(ctx, path, "push", timeout=120)
    return "Everything was already pushed." if "up-to-date" in out.lower() else "Pushed."


def t_read_page(ctx: Ctx) -> str:
    """For the AI model: the readable text of the active window, much longer than read_screen gives."""
    w = ctx.backend.active_window()
    text = ctx.backend.page_text(4500)
    return (f"Window: {w.title}\n" if w else "") + (text or "(no readable text)")


def t_tell_time(ctx: Ctx) -> str:
    return "It's " + dt.datetime.now().strftime("%I:%M %p").lstrip("0") + "."


def t_tell_date(ctx: Ctx) -> str:
    now = dt.datetime.now()
    return f"It's {now:%A}, {now.day} {now:%B %Y}."


def t_timer(ctx: Ctx, seconds: int, label: str = "") -> str:
    seconds = int(seconds)
    if seconds <= 0 or seconds > 24 * 3600:
        raise ToolError("Timers can be up to 24 hours.")
    ctx.schedule(seconds, label)
    if seconds >= 3600 and seconds % 3600 == 0:
        span = f"{seconds // 3600} hour" + ("s" if seconds != 3600 else "")
    elif seconds >= 60 and seconds % 60 == 0:
        span = f"{seconds // 60} minute" + ("s" if seconds != 60 else "")
    else:
        span = f"{seconds} seconds"
    return f"Timer set for {span}."


def t_say(ctx: Ctx, text: str) -> str:
    return text


def t_dictation(ctx: Ctx, on: bool = True) -> str:
    ctx.set_dictation(bool(on))
    return "Dictation on. Say stop dictation when you're done." if on else "Dictation off."


def t_stop_speaking(ctx: Ctx) -> str:
    ctx.stop_speaking()
    return ""


def t_sleep(ctx: Ctx) -> str:
    ctx.sleep()
    return ctx.persona.sleep() if ctx.persona else ""


def t_help(ctx: Ctx) -> str:
    return ("You can ask me to open or close apps and websites, switch windows, search the web, type or "
            "dictate, press keys, scroll, click things by name, read the screen, change the volume, take "
            "a screenshot, set a timer, or lock the computer. Chain them with 'and'.")


def t_greet(ctx: Ctx) -> str:
    if ctx.persona:
        return ctx.persona.greeting()
    hour = dt.datetime.now().hour
    return ("Good morning." if hour < 12 else "Good afternoon." if hour < 17 else "Good evening.") + \
        " What do you need?"


def t_whoami(ctx: Ctx) -> str:
    if ctx.persona:
        return ctx.persona.who()
    return f"I'm {ctx.cfg.name}, your assistant. Everything I hear stays on this computer."


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("open", t_open, "Open an app, website, folder or settings page by name.",
         {"target": "what to open, e.g. 'chrome', 'youtube', 'downloads', 'github.com'",
          "browser": "optional, for websites: chrome | edge | firefox | brave"}),
    Tool("open_file", t_open_file, "Find a file by name in the user's folders and open it.",
         {"query": "part of the file name"}),
    Tool("open_video_result", t_open_video_result, "Open a video from the current YouTube search.", llm=False),
    Tool("web_search", t_web_search, "Search the web in the default browser.",
         {"query": "search words, or 'this' for the selected text",
          "engine": "google | youtube | wikipedia | amazon | github | maps",
          "browser": "optional: chrome | edge | firefox | brave"}),
    Tool("open_chat", t_open_chat, "Open a person's or group's chat inside a messaging app.",
         {"name": "contact or group name", "app": "whatsapp | slack | discord | telegram | teams"}),
    Tool("message", t_message, "Open a chat and type a message into it (the user sends it by saying 'send it').",
         {"name": "contact or group name", "text": "the message", "app": "whatsapp | slack | discord | telegram | teams",
          "send": "true only if the owner explicitly said to send it"}),
    Tool("app_search", t_app_search, "Search inside a specific app (Spotify, File Explorer, WhatsApp, a browser ...).",
         {"query": "search words, or 'this' for the selected text", "app": "app name"}),
    Tool("focus_window", t_focus_window, "Switch to an open window or app.", {"target": "app or window name"}),
    Tool("close_window", t_close_window, "Close a window. Empty target closes the active one.",
         {"target": "app or window name, or empty"}),
    Tool("window_state", t_window_state, "Minimize, maximize or restore a window.",
         {"state": "minimize | maximize | restore", "target": "app or window name, or empty"}),
    Tool("list_windows", t_list_windows, "Say which windows are open."),
    Tool("describe_window", t_describe_window, "Say which window is active."),
    Tool("press_keys", t_press_keys, "Press a key or shortcut.", {"keys": "e.g. 'enter', 'ctrl+s', 'alt+tab'"}),
    Tool("type_text", t_type_text, "Type text into the focused field.",
         {"text": "the text", "send": "true to press Enter afterwards (only if the owner asked to send)",
          "app": "optional: bring this app to the front first"}),
    Tool("move_pointer", t_move_pointer, "Move the mouse pointer without clicking.", {"direction": "left | right | up | down", "pixels": "positive pixel distance, default 120"}),
    Tool("scroll", t_scroll, "Scroll the active window.", {"direction": "up | down", "amount": "1-20"}),
    Tool("click_element", t_click_element, "Click a button, link or menu by its visible name.",
         {"name": "visible label", "button": "left | right | double"}),
    Tool("read_screen", t_read_screen, "Read out the text in the active window."),
    Tool("screenshot", t_screenshot, "Save a screenshot to Pictures."),
    Tool("volume", t_volume, "Change, set or mute the volume.",
         {"change": "percent, negative to lower", "set": "0-100", "mute": "true to toggle mute"}),
    Tool("media", t_media, "Media control.", {"key": "playpause | nexttrack | prevtrack"}),
    Tool("lock", t_lock, "Lock the computer."),
    Tool("power", t_power, "Shut down, restart or hibernate the computer.",
         {"action": "shutdown | restart | hibernate"}, tier="sensitive"),
    Tool("system_status", t_system_status, "Report battery, processor and memory.", {"what": "all | battery"}),
    Tool("weather", t_weather, "Show the weather forecast.", {"place": "optional city"}),
    Tool("lookup", t_lookup, "Look a question up on the web.", {"question": "the question"}, llm=False),
    Tool("thanks", t_thanks, "Respond to thanks.", llm=False),
    Tool("how_are_you", t_how_are_you, "Respond to 'how are you'.", llm=False),
    Tool("joke", t_joke, "Tell a joke.", llm=False),
    Tool("remember", t_remember, "Save a lasting fact about the owner (people, places, preferences, where things are).",
         {"text": "the fact, as a short sentence"}),
    Tool("recall", t_recall, "Look up saved facts.", {"query": "what to look up, or empty for a summary"}),
    Tool("forget", t_forget, "Delete a saved fact.", {"about": "what to forget"}),
    Tool("open_project", t_open_project, "Open a code project folder in an editor.",
         {"name": "project name, or 'this' for the current one",
          "editor": "optional: vs code | cursor | windsurf | intellij | pycharm"}),
    Tool("editor_chat", t_editor_chat, "Open the AI chat in the editor in front (Copilot, Cursor chat) and type into it.",
         {"text": "what to type, or empty", "send": "true to submit it", "editor": "optional: cursor | vs code ..."}),
    Tool("git_status", t_git_status, "Say what has changed in a project.", {"project": "optional project name"}),
    Tool("git_pull", t_git_pull, "Pull the latest changes.", {"project": "optional project name"}),
    Tool("git_commit", t_git_commit, "Commit all changes.", {"message": "commit message", "project": "optional"}),
    Tool("git_push", t_git_push, "Push commits to the remote.", {"project": "optional project name"}, tier="sensitive"),
    Tool("read_page", t_read_page, "Read the text of the active window or web page (to answer questions about it)."),
    Tool("tell_time", t_tell_time, "Say the current time."),
    Tool("tell_date", t_tell_date, "Say today's date."),
    Tool("timer", t_timer, "Set a timer.", {"seconds": "duration in seconds", "label": "optional reminder text"}),
    Tool("say", t_say, "Speak a short answer to the user.", {"text": "what to say"}),
    Tool("dictation", t_dictation, "Turn dictation mode on or off.", {"on": "true | false"}),
    Tool("stop_speaking", t_stop_speaking, "Stop talking.", llm=False),
    Tool("sleep", t_sleep, "Stop listening until the wake word.", llm=False),
    Tool("help", t_help, "Explain what the assistant can do.", llm=False),
    Tool("greet", t_greet, "Greet the user.", llm=False),
    Tool("whoami", t_whoami, "Introduce the assistant.", llm=False),
]}


def describe(tool: str, args: dict) -> str:
    """Plain-words description of an action, for confirmations."""
    if tool == "git_push":
        return "push your commits"
    if tool == "power":
        return {"shutdown": "shut down the computer", "restart": "restart the computer",
                "hibernate": "hibernate the computer"}.get(args.get("action", ""), "change the power state")
    return tool.replace("_", " ")

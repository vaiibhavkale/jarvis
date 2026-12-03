"""What the assistant can do to a computer, as an interface.

`WindowsBackend` (backend_windows.py) does it for real. `DryRunBackend` records
the calls instead, for tests and for trying Jarvis without it touching anything.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class App:
    name: str
    launch: str          # AppUserModelID, .lnk path, exe name or URI


@dataclass
class Window:
    handle: int
    title: str
    process: str = ""    # e.g. "chrome"


@dataclass
class ScreenText:
    text: str
    x: int = 0           # screen coordinates of the text's centre (0 if unknown)
    y: int = 0


class Backend:
    name = "base"

    # apps, files, web
    def list_apps(self) -> list[App]: raise NotImplementedError
    def launch(self, app: App) -> None: raise NotImplementedError
    def open_path(self, path: str) -> None: raise NotImplementedError
    def open_url(self, url: str, browser: str = "") -> None: raise NotImplementedError
    def find_files(self, query: str, limit: int = 5) -> list[str]: raise NotImplementedError

    # windows
    def list_windows(self) -> list[Window]: raise NotImplementedError
    def active_window(self) -> Window | None: raise NotImplementedError
    def focus_window(self, w: Window) -> None: raise NotImplementedError
    def close_window(self, w: Window) -> None: raise NotImplementedError
    def set_window_state(self, w: Window, state: str) -> None: raise NotImplementedError

    # input
    def hotkey(self, keys: str) -> None: raise NotImplementedError       # "ctrl+shift+t"
    def type_text(self, text: str) -> None: raise NotImplementedError
    def move_pointer(self, dx: int, dy: int) -> None: raise NotImplementedError
    def scroll(self, clicks: int) -> None: raise NotImplementedError     # + up, - down
    def click_at(self, x: int, y: int, button: str = "left") -> None: raise NotImplementedError
    def selected_text(self) -> str: raise NotImplementedError            # what is highlighted right now

    # system
    def volume_change(self, percent: int) -> None: raise NotImplementedError
    def volume_set(self, percent: int) -> None: raise NotImplementedError
    def volume_mute(self) -> None: raise NotImplementedError
    def media_key(self, key: str) -> None: raise NotImplementedError
    def lock(self) -> None: raise NotImplementedError
    def power(self, action: str) -> None: raise NotImplementedError
    def screenshot(self, path: str | None = None, active_only: bool = False): raise NotImplementedError

    def open_in_editor(self, editor: str, path: str) -> None:
        """Open a folder in an editor (key from actions.dev.EDITORS). Raises FileNotFoundError if not installed."""
        raise NotImplementedError

    def run_git(self, path: str, args: list[str], timeout: float = 60) -> tuple[int, str]:
        """Run git in `path`; returns (exit code, combined output)."""
        raise NotImplementedError

    def page_text(self, max_chars: int = 4000) -> str:
        """As much readable text of the active window as fits in `max_chars`."""
        raise NotImplementedError

    def system_status(self) -> dict:
        """{'battery': 0-100 or None, 'plugged': bool or None, 'cpu': percent, 'memory': percent}"""
        raise NotImplementedError

    # screen awareness
    def click_control(self, name: str, button: str = "left", kinds: tuple = ()) -> str | None:
        """Click a named control in the active window via accessibility. Returns its name, or None.
        `kinds` narrows the search, e.g. ('edit',) for text boxes or ('item',) for list entries."""
        raise NotImplementedError

    def window_texts(self, limit: int = 60) -> list[str]:
        """Visible text of the active window from the accessibility tree."""
        raise NotImplementedError

    def ocr(self, active_only: bool = True) -> list[ScreenText]:
        """Text found on screen by OCR, with positions."""
        raise NotImplementedError

    def describe_screen(self) -> dict:
        """What the AI model sees when it looks:
        {'window': title, 'items': [{'kind', 'name', 'x', 'y'}], 'text': [...]}  (x, y = where to click)"""
        raise NotImplementedError


class DryRunBackend(Backend):
    """Pretends to act and keeps a log. Ships with a small fake desktop."""
    name = "dry-run"

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.apps = [App(n, n) for n in (
            "Google Chrome", "Visual Studio Code", "Notepad", "Calculator", "File Explorer", "Microsoft Edge",
            "Spotify", "Word", "Excel", "PowerPoint", "Terminal", "Settings", "WhatsApp", "Paint",
            "Command Prompt", "Task Manager", "LM Studio", "Blender", "Postman", "Slack")]
        self.windows = [Window(1, "Inbox - Gmail - Google Chrome", "chrome"),
                        Window(2, "main.py - hands-free-assistant - Visual Studio Code", "Code"),
                        Window(3, "Untitled - Notepad", "notepad")]
        self.controls = ["File", "Edit", "View", "Save", "Save As", "Cancel", "OK", "Settings", "Compose",
                         "Send", "Reply", "Sign in", "Search"]
        self.texts = ["Inbox", "Compose", "Quarterly report is ready for review", "Meeting moved to 3 pm"]
        self.selection = "quantum error correction"
        self.chats = ["Rahul Sharma", "Mom", "Design Team", "Priya"]
        self.ocr_texts = [ScreenText("Submit", 400, 300), ScreenText("Download now", 640, 480)]

    def _log(self, *call) -> None:
        self.calls.append(call)

    def list_apps(self): return self.apps
    def launch(self, app): self._log("launch", app.name)
    def open_path(self, path): self._log("open_path", path)
    def open_url(self, url, browser=""): self._log(*(("open_url", url, browser) if browser else ("open_url", url)))
    def find_files(self, query, limit=5): return [f"C:/Users/you/Documents/{query}.docx"]
    def list_windows(self): return self.windows
    def active_window(self): return self.windows[0] if self.windows else None
    def focus_window(self, w): self._log("focus", w.title)
    def close_window(self, w): self._log("close", w.title)
    def set_window_state(self, w, state): self._log("window_state", w.title, state)
    def hotkey(self, keys): self._log("hotkey", keys)
    def type_text(self, text): self._log("type", text)
    def move_pointer(self, dx, dy): self._log("move_pointer", dx, dy)
    def scroll(self, clicks): self._log("scroll", clicks)
    def click_at(self, x, y, button="left"): self._log("click_at", x, y, button)
    def selected_text(self): return self.selection
    def volume_change(self, percent): self._log("volume_change", percent)
    def volume_set(self, percent): self._log("volume_set", percent)
    def volume_mute(self): self._log("volume_mute")
    def media_key(self, key): self._log("media", key)
    def lock(self): self._log("lock")
    def power(self, action): self._log("power", action)
    def screenshot(self, path=None, active_only=False): self._log("screenshot", path); return None
    def window_texts(self, limit=60): return self.texts[:limit]
    def system_status(self): return {"battery": 82, "plugged": True, "cpu": 14, "memory": 61}
    def open_in_editor(self, editor, path): self._log("editor", editor, path)
    def page_text(self, max_chars=4000): return "\n".join(self.texts)[:max_chars]

    def run_git(self, path, args, timeout=60):
        self._log("git", path, *args)
        replies = {"status": " M jarvis/engine.py\n?? jarvis/memory.py\n", "push": "To github.com:me/repo.git\n   1a2b..3c4d  main -> main\n",
                   "pull": "Already up to date.\n", "commit": "[main 3c4d] update\n 2 files changed\n", "add": "",
                   "rev-parse": "main\n", "log": "3c4d update\n1a2b first\n", "diff": " 2 files changed, 40 insertions(+)\n"}
        return 0, replies.get(args[0], "")
    def ocr(self, active_only=True): return self.ocr_texts

    def describe_screen(self):
        w = self.active_window()
        items = [{"kind": "Field" if c == "Search" else "Button", "name": c, "x": 100 + 10 * n, "y": 50}
                 for n, c in enumerate(self.controls)]
        return {"window": w.title if w else "", "text": self.texts[:10], "items": items}

    def click_control(self, name, button="left", kinds=()):
        from .matching import best
        pool = self.chats if "item" in kinds else ["Search"] if "edit" in kinds else self.controls + self.chats
        hit = best(name, {c: c for c in pool}, cutoff=80)
        if hit:
            self._log("click_control", hit, button)
        return hit

"""Real actions on Windows 10/11. Imported only on Windows."""
from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

import psutil
import pyautogui
import pyperclip

from .backend import App, Backend, ScreenText, Window
from .matching import score

log = logging.getLogger("jarvis.windows")

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.02

try:  # so window rectangles and screenshots use real pixels on scaled displays
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

WS_EX_TOOLWINDOW = 0x80
SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE = 3, 6, 9
WM_CLOSE = 0x0010
NO_WINDOW = 0x08000000   # CREATE_NO_WINDOW

OWN_TITLES = {"Jarvis overlay", "Jarvis pill", "Program Manager", "Windows Input Experience"}

CLICKABLE = {"ButtonControl", "MenuItemControl", "HyperlinkControl", "TabItemControl", "ListItemControl",
             "CheckBoxControl", "RadioButtonControl", "TreeItemControl", "SplitButtonControl", "EditControl",
             "ComboBoxControl", "MenuBarControl", "DataItemControl"}
INVOKABLE = {"ButtonControl", "MenuItemControl", "HyperlinkControl", "SplitButtonControl"}
READABLE = {"TextControl", "DocumentControl", "HyperlinkControl", "EditControl", "ListItemControl",
            "DataItemControl", "HeaderItemControl", "TitleBarControl"}

_KEY_NAMES = {"win": "win", "esc": "esc", "pageup": "pageup", "pagedown": "pagedown"}


def _window(hwnd) -> Window | None:
    n = user32.GetWindowTextLengthW(hwnd)
    if n == 0:
        return None
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc = ""
    try:
        proc = psutil.Process(pid.value).name().rsplit(".", 1)[0]
    except Exception:
        pass
    return Window(int(hwnd), buf.value, proc)


class WindowsBackend(Backend):
    name = "windows"

    def __init__(self) -> None:
        self._ocr = None

    # ------------------------------------------------------- apps and files
    def list_apps(self) -> list[App]:
        apps: dict[str, App] = {}
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, timeout=30, creationflags=NO_WINDOW)
            data = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
            for item in data if isinstance(data, list) else [data]:
                name, appid = (item.get("Name") or "").strip(), (item.get("AppID") or "").strip()
                low = name.lower()
                if not name or not appid or appid.lower().startswith("http"):
                    continue
                if any(w in low for w in ("uninstall", "readme", "release notes", "documentation", "license")):
                    continue
                apps.setdefault(name, App(name, appid))
        except Exception as e:
            log.warning("Get-StartApps failed (%s); falling back to Start Menu shortcuts", e)
        if not apps:
            roots = [Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
                     Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
            for root in roots:
                if root.is_dir():
                    for lnk in root.rglob("*.lnk"):
                        if "uninstall" not in lnk.stem.lower():
                            apps.setdefault(lnk.stem, App(lnk.stem, str(lnk)))
        log.info("indexed %d apps", len(apps))
        return list(apps.values())

    def launch(self, app: App) -> None:
        target = app.launch
        low = target.lower()
        if low.endswith((".exe", ".lnk", ".url")) or low.startswith("ms-") or os.path.exists(target):
            os.startfile(target)   # noqa: S606 - names come from the Start menu index
        else:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"], creationflags=NO_WINDOW)

    def open_path(self, path: str) -> None:
        os.startfile(os.path.normpath(path))

    def open_url(self, url: str, browser: str = "") -> None:
        exe = {"chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
               "firefox": "firefox", "brave": "brave", "opera": "opera"}.get(browser.lower())
        if exe:
            # ShellExecute resolves the browser through Windows' App Paths; no shell parsing of the URL.
            if ctypes.windll.shell32.ShellExecuteW(None, "open", exe, url, None, 1) > 32:
                return
            log.warning("could not start %s; using the default browser", exe)
        os.startfile(url)

    def selected_text(self) -> str:
        """Copy the current selection and return it; the clipboard is put back afterwards."""
        try:
            previous = pyperclip.paste()
        except Exception:
            previous = None
        marker = "\u2063jarvis\u2063"
        pyperclip.copy(marker)
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.25)
        try:
            text = pyperclip.paste()
        except Exception:
            text = ""
        if previous is not None:
            try:
                pyperclip.copy(previous)
            except Exception:
                pass
        return "" if text == marker else text.strip()

    def find_files(self, query: str, limit: int = 5) -> list[str]:
        home = Path.home()
        roots = [home / d for d in ("Desktop", "Documents", "Downloads")]
        roots += [p / d for p in home.glob("OneDrive*") for d in ("Desktop", "Documents")]
        skip = {"node_modules", ".git", "__pycache__", ".venv", "venv", "AppData", "$RECYCLE.BIN"}
        hits: list[tuple[float, float, str]] = []
        seen, deadline = 0, time.monotonic() + 4
        for root in roots:
            if not root.is_dir():
                continue
            base_depth = len(root.parts)
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
                if len(Path(dirpath).parts) - base_depth >= 4:
                    dirnames[:] = []
                for name in filenames + dirnames:
                    seen += 1
                    s = score(query, Path(name).stem.replace("_", " ").replace("-", " "))
                    if s >= 78:
                        full = os.path.join(dirpath, name)
                        try:
                            hits.append((s, os.path.getmtime(full), full))
                        except OSError:
                            pass
                if seen > 60000 or time.monotonic() > deadline:
                    break
        hits.sort(key=lambda h: (round(h[0] / 5), h[1]), reverse=True)
        return [h[2] for h in hits[:limit]]

    # -------------------------------------------------------------- windows
    def list_windows(self) -> list[Window]:
        found: list[Window] = []

        def visit(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetWindowLongW(hwnd, -20) & WS_EX_TOOLWINDOW:
                return True
            cloaked = wintypes.DWORD()
            dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
            w = _window(hwnd)
            if w and w.title not in OWN_TITLES:
                found.append(w)
            return True

        user32.EnumWindows(_EnumProc(visit), 0)
        return found   # front-to-back order

    def active_window(self) -> Window | None:
        hwnd = user32.GetForegroundWindow()
        w = _window(hwnd) if hwnd else None
        if w and w.title in OWN_TITLES:
            others = self.list_windows()
            return others[0] if others else None
        return w

    def focus_window(self, w: Window) -> None:
        if user32.IsIconic(w.handle):
            user32.ShowWindow(w.handle, SW_RESTORE)
        # Windows only lets the foreground process change focus; an Alt tap lifts that restriction.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(w.handle)

    def close_window(self, w: Window) -> None:
        user32.PostMessageW(w.handle, WM_CLOSE, 0, 0)

    def set_window_state(self, w: Window, state: str) -> None:
        user32.ShowWindow(w.handle, {"minimize": SW_MINIMIZE, "maximize": SW_MAXIMIZE}.get(state, SW_RESTORE))

    def _rect(self, hwnd) -> tuple[int, int, int, int] | None:
        r = wintypes.RECT()
        if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
            return max(r.left, 0), max(r.top, 0), r.right, r.bottom
        return None

    # ---------------------------------------------------------------- input
    def hotkey(self, keys: str) -> None:
        parts = [_KEY_NAMES.get(k, k) for k in keys.split("+") if k]
        if keys.endswith("++") or keys == "+":
            parts.append("+")
        if len(parts) == 1:
            pyautogui.press(parts[0])
        elif parts:
            pyautogui.hotkey(*parts)

    def type_text(self, text: str) -> None:
        # Paste through the clipboard: fast, and correct for any language or symbol.
        try:
            previous = pyperclip.paste()
        except Exception:
            previous = None
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
        if previous is not None:
            try:
                pyperclip.copy(previous)
            except Exception:
                pass

    def move_pointer(self, dx: int, dy: int) -> None:
        start = pyautogui.position()
        pyautogui.moveRel(dx, dy, duration=0.18)
        if pyautogui.position() == start:
            raise RuntimeError("The pointer stayed in place. Check the screen edge or active Windows desktop.")

    def scroll(self, clicks: int) -> None:
        # Windows scrolls whatever is under the pointer, so bring the pointer into the active window.
        rect = self._rect(user32.GetForegroundWindow())
        if rect:
            x, y = pyautogui.position()
            left, top, right, bottom = rect
            if not (left <= x <= right and top <= y <= bottom):
                pyautogui.moveTo((left + right) // 2, (top + bottom) // 2)
        pyautogui.scroll(int(clicks) * 120)

    def click_at(self, x: int, y: int, button: str = "left") -> None:
        if button == "double":
            pyautogui.doubleClick(x, y)
        else:
            pyautogui.click(x, y, button="right" if button == "right" else "left")

    # --------------------------------------------------------------- system
    def volume_change(self, percent: int) -> None:
        pyautogui.press("volumeup" if percent > 0 else "volumedown", presses=max(1, round(abs(percent) / 2)))

    def volume_set(self, percent: int) -> None:
        pyautogui.press("volumedown", presses=50)
        if percent > 0:
            pyautogui.press("volumeup", presses=round(percent / 2))

    def volume_mute(self) -> None:
        pyautogui.press("volumemute")

    def media_key(self, key: str) -> None:
        pyautogui.press(key)

    def lock(self) -> None:
        user32.LockWorkStation()

    def power(self, action: str) -> None:
        args = {"shutdown": ["/s", "/t", "5"], "restart": ["/r", "/t", "5"], "hibernate": ["/h"]}[action]
        subprocess.Popen(["shutdown", *args], creationflags=NO_WINDOW)

    def open_in_editor(self, editor: str, path: str) -> None:
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        programs = [Path(os.environ.get("ProgramFiles", "C:/Program Files")),
                    Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))]
        exe_dirs = {
            "vscode": [local / "Programs/Microsoft VS Code/Code.exe"] + [p / "Microsoft VS Code/Code.exe" for p in programs],
            "cursor": [local / "Programs/cursor/Cursor.exe", local / "Programs/Cursor/Cursor.exe"],
            "windsurf": [local / "Programs/Windsurf/Windsurf.exe"],
            "kiro": [local / "Programs/Kiro/Kiro.exe"],
            "antigravity": [local / "Programs/Antigravity/Antigravity.exe"],
        }
        jetbrains = {"intellij": ("IntelliJ IDEA*", "idea64.exe"), "pycharm": ("PyCharm*", "pycharm64.exe"),
                     "webstorm": ("WebStorm*", "webstorm64.exe"), "android-studio": ("Android Studio*", "studio64.exe")}
        candidates = list(exe_dirs.get(editor, []))
        if editor in jetbrains:
            pattern, exe = jetbrains[editor]
            for base in [local / "Programs", local / "JetBrains/Toolbox/apps"] + [p / "JetBrains" for p in programs] + programs:
                if base.is_dir():
                    candidates += sorted(base.glob(f"{pattern}/bin/{exe}"), reverse=True)
                    candidates += sorted(base.glob(f"*/*/{pattern.rstrip('*')}*/bin/{exe}"), reverse=True)
        cli = {"vscode": "code", "cursor": "cursor", "windsurf": "windsurf", "kiro": "kiro", "intellij": "idea",
               "pycharm": "pycharm", "webstorm": "webstorm", "antigravity": "antigravity"}.get(editor)
        for exe in candidates:
            if Path(exe).is_file():
                subprocess.Popen([str(exe), path], creationflags=NO_WINDOW)
                return
        found = shutil.which(cli) if cli else None
        if found:
            subprocess.Popen([found, path], creationflags=NO_WINDOW, shell=found.lower().endswith((".cmd", ".bat")))
            return
        raise FileNotFoundError(editor)

    def run_git(self, path: str, args: list[str], timeout: float = 60) -> tuple[int, str]:
        git = shutil.which("git")
        if not git:
            return 127, "Git is not installed or not on PATH."
        try:
            done = subprocess.run([git, "-C", path, *args], capture_output=True, timeout=timeout,
                                  creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                                  env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        except subprocess.TimeoutExpired:
            return 124, "Git took too long (it may be waiting for a password)."
        out = (done.stdout or b"").decode("utf-8", "replace") + (done.stderr or b"").decode("utf-8", "replace")
        return done.returncode, out.strip()

    def page_text(self, max_chars: int = 4000) -> str:
        texts = self.window_texts(limit=500)
        if len(texts) < 15:                  # the window exposes little: read its pixels instead
            texts = [t.text for t in self.ocr(active_only=True)]
        out, size = [], 0
        for t in texts:
            t = " ".join(t.split())
            if t and size + len(t) < max_chars:
                out.append(t)
                size += len(t) + 1
        return "\n".join(out)

    def system_status(self) -> dict:
        battery = psutil.sensors_battery()
        return {"battery": round(battery.percent) if battery else None,
                "plugged": bool(battery.power_plugged) if battery else None,
                "cpu": round(psutil.cpu_percent(interval=0.4)),
                "memory": round(psutil.virtual_memory().percent)}

    def screenshot(self, path: str | None = None, active_only: bool = False):
        from PIL import ImageGrab
        bbox = self._rect(user32.GetForegroundWindow()) if active_only else None
        image = ImageGrab.grab(bbox=bbox)
        if path:
            image.save(path)
        return image

    # ----------------------------------------------------- screen awareness
    def _walk(self, budget: float = 4.0, max_nodes: int = 5000):
        """Yield accessibility controls of the active window, within a time budget."""
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread(debug=False):
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return
            root = auto.ControlFromHandle(hwnd)
            if root is None:
                return
            deadline = time.monotonic() + budget
            for n, (ctrl, _depth) in enumerate(auto.WalkControl(root, includeTop=False, maxDepth=40)):
                if n > max_nodes or time.monotonic() > deadline:
                    break
                yield ctrl

    def click_control(self, name: str, button: str = "left", kinds: tuple = ()) -> str | None:
        best_ctrl, best_score, best_name = None, 0.0, ""
        wanted = set()
        if "video_link" in kinds:
            wanted.add("HyperlinkControl")
        if "edit" in kinds:
            wanted |= {"EditControl", "ComboBoxControl", "DocumentControl"}
        if "item" in kinds:
            wanted |= {"ListItemControl", "DataItemControl", "TreeItemControl", "ButtonControl", "HyperlinkControl"}
        try:
            for ctrl in self._walk():
                try:
                    label = ctrl.Name
                    if not label:
                        continue
                    kind = ctrl.ControlTypeName
                    if wanted and kind not in wanted:
                        continue
                    label = label.strip()[:120] if wanted else label
                    if len(label) > 120:
                        continue
                    if "video_link" in kinds:
                        label = " ".join(label.split())[:70]
                        if label != name:
                            continue
                    if "item" in kinds:
                        # chat rows read like 'Rahul Sharma 10:42 see you then 2 unread': match on the start
                        label = " ".join(label.split()[:max(1, len(name.split()) + 1)])
                    s = score(name, label) + (5 if kind in CLICKABLE else 0)
                    if s > best_score:
                        rect = ctrl.BoundingRectangle
                        if rect.width() <= 0 or rect.height() <= 0:
                            continue
                        best_ctrl, best_score, best_name = ctrl, s, label
                        if s >= 105:
                            break
                except Exception:
                    continue
            if best_ctrl is None or best_score < 82:
                return None
            if button == "left" and (best_ctrl.ControlTypeName in INVOKABLE or "video_link" in kinds):
                try:
                    pattern = best_ctrl.GetInvokePattern()
                    if pattern is not None:
                        pattern.Invoke()
                        return best_name
                except Exception:
                    pass
            if "video_link" in kinds:
                return None
            rect = best_ctrl.BoundingRectangle
            self.click_at((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2, button)
            return best_name
        except Exception:
            log.exception("accessibility click failed")
            return None

    def describe_screen(self) -> dict:
        """What can be clicked or typed into in the active window (with screen positions), plus some text."""
        w = self.active_window()
        items, text = self._scan()
        if len(items) < 4:                   # browsers and Electron apps switch accessibility on lazily
            time.sleep(0.7)
            items, text = self._scan()
        if len(items) < 8:
            for t in self.ocr(active_only=True)[:60]:
                if len(t.text.strip()) > 1 and (t.x or t.y):
                    items.append({"kind": "Text", "name": t.text.strip()[:70], "x": t.x, "y": t.y})
        return {"window": w.title if w else "", "items": items, "text": text}

    def _scan(self) -> tuple[list[dict], list[str]]:
        fields = {"EditControl", "ComboBoxControl", "DocumentControl"}
        items, text, seen = [], [], set()
        try:
            for ctrl in self._walk(budget=3.0, max_nodes=6000):
                try:
                    kind = ctrl.ControlTypeName
                    if kind not in CLICKABLE and kind not in READABLE:
                        continue
                    label = " ".join((ctrl.Name or "").split())[:70]
                    if kind in CLICKABLE or kind in fields:
                        rect = ctrl.BoundingRectangle
                        if rect.width() <= 2 or rect.height() <= 2 or rect.right <= 0 or rect.bottom <= 0:
                            continue
                        if not label and kind not in fields:
                            continue
                        shown = "Field" if kind in fields else kind.replace("Control", "")
                        mark = (label.lower(), shown, rect.left // 8, rect.top // 8)
                        if mark in seen or len(items) >= 120:
                            continue
                        seen.add(mark)
                        href = ""
                        if kind == "HyperlinkControl":
                            try:
                                href = ctrl.GetValuePattern().Value or ""
                            except Exception:
                                pass
                        items.append({"href": href, "kind": shown, "name": label or "(text field)",
                                      "x": (rect.left + rect.right) // 2, "y": (rect.top + rect.bottom) // 2})
                    elif label and len(text) < 30 and label.lower() not in seen:
                        seen.add(label.lower())
                        text.append(label)
                except Exception:
                    continue
        except Exception:
            log.exception("could not read the screen")
        return items, text

    def window_texts(self, limit: int = 60) -> list[str]:
        texts: list[str] = []
        seen: set[str] = set()
        try:
            for ctrl in self._walk(budget=3.0):
                try:
                    if ctrl.ControlTypeName not in READABLE:
                        continue
                    label = (ctrl.Name or "").strip()
                    if 1 < len(label) <= 300 and label.lower() not in seen:
                        seen.add(label.lower())
                        texts.append(label)
                        if len(texts) >= limit:
                            break
                except Exception:
                    continue
        except Exception:
            log.exception("accessibility read failed")
        return texts

    def ocr(self, active_only: bool = True) -> list[ScreenText]:
        try:
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
            if self._ocr is None:
                self._ocr = RapidOCR()
            rect = self._rect(user32.GetForegroundWindow()) if active_only else None
            image = self.screenshot(active_only=active_only).convert("RGB")
            result, _ = self._ocr(np.asarray(image))
        except Exception:
            log.exception("screen text recognition is unavailable")
            return []
        ox, oy = (rect[0], rect[1]) if rect else (0, 0)
        out = []
        for box, text, conf in result or []:
            if float(conf) < 0.5:
                continue
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            out.append(ScreenText(text, int(ox + sum(xs) / 4), int(oy + sum(ys) / 4)))
        return out

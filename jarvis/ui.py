"""Desktop shell.

  Popup        a small pill that appears above the taskbar when Jarvis wakes, shows what it
               heard and what it is doing, then fades away. It never takes keyboard focus.
  MainWindow   the app window (Home, Settings, Help). Closing it keeps Jarvis running in
               the background; it lives in the system tray.
  Tray icon and global hotkeys (Ctrl+Alt+J mute, Ctrl+Alt+Space wake).
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

from .config import APP_DIR, CONFIG_PATH, LOGS_DIR, ROOT

log = logging.getLogger("jarvis.ui")

FONT = "Segoe UI"
KEY = "#010203"                 # colour made transparent around the pill
PILL, PILL_EDGE = "#12151c", "#2b3242"
WHITE, DIM = "#f2f5fa", "#98a2b3"
STATE_COLOR = {"asleep": "#566074", "listening": "#38bdf8", "thinking": "#f5a524", "speaking": "#34d399",
               "dictating": "#a78bfa", "muted": "#ef4444"}


def _icon_path() -> str | None:
    for p in (APP_DIR / "jarvis.ico", ROOT / "packaging" / "jarvis.ico"):
        if p.exists():
            return str(p)
    return None


def _open(path) -> None:
    try:
        os.startfile(str(path))          # Windows only
    except Exception:
        log.debug("could not open %s", path, exc_info=True)


# ---------------------------------------------------------------------- popup
class Popup:
    W, H = 470, 78

    def __init__(self, root, cfg, level_fn) -> None:
        self.cfg, self.level_fn = cfg, level_fn
        self.state = "asleep"
        self.alpha, self.target = 0.0, 0.0
        self.hide_at = 0.0               # tick count at which to fade out
        self.ticks = 0
        self.bars_now = [0.0] * 5
        self.on_click = lambda: None
        self.on_menu = lambda x, y: None

        self.win = win = tk.Toplevel(root)
        win.title("Jarvis overlay")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        try:
            win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.sw, self.sh = win.winfo_screenwidth(), win.winfo_screenheight()
        self.x, self.y = (self.sw - self.W) // 2, self.sh - self.H - 96
        win.geometry(f"{self.W}x{self.H}+{self.x}+{-4000}")     # parked off-screen until needed

        c = self.canvas = tk.Canvas(win, width=self.W, height=self.H, bg=KEY, highlightthickness=0)
        c.pack()
        self._pill(c, 1, 1, self.W - 2, self.H - 2, 30, fill=PILL, outline=PILL_EDGE)
        self.bars = [c.create_line(0, 0, 0, 0, width=6, capstyle="round", fill=STATE_COLOR["listening"])
                     for _ in range(5)]
        self.title = c.create_text(104, 28, anchor="w", text="", fill=WHITE, font=(FONT + " Semibold", 12))
        self.detail = c.create_text(104, 51, anchor="w", text="", fill=DIM, font=(FONT, 10), width=self.W - 130)
        c.bind("<Button-1>", lambda e: self.on_click())
        c.bind("<Button-3>", lambda e: self.on_menu(e.x_root, e.y_root))
        win.after(200, self._no_focus)

    @staticmethod
    def _pill(c, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return c.create_polygon(pts, smooth=True, **kw)

    def _no_focus(self) -> None:
        """Ask Windows never to activate this window, so it cannot steal focus from what you type into."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.GetParent.restype = ctypes.c_void_p
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            style = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080)   # NOACTIVATE | TOOLWINDOW
        except Exception:
            log.debug("could not set no-activate style", exc_info=True)

    # -- content
    def set_state(self, state: str) -> None:
        self.state = state
        name = self.cfg.name
        titles = {"listening": "Listening", "thinking": "On it", "speaking": name,
                  "dictating": "Dictating", "muted": "Microphone off", "asleep": name}
        self.canvas.itemconfigure(self.title, text=titles.get(state, name))
        color = STATE_COLOR.get(state, STATE_COLOR["asleep"])
        for bar in self.bars:
            self.canvas.itemconfigure(bar, fill=color)
        if state in ("listening", "thinking", "speaking", "dictating"):
            self.show()
            if state == "dictating":
                self.set_detail("Everything you say is typed. Say “stop dictation” to finish.")
        elif state == "muted":
            self.flash("Microphone off", "Press Ctrl+Alt+J to turn it back on.", seconds=2.5)
        else:
            self.hide(delay=1.4)

    def set_detail(self, text: str, bright: bool = False) -> None:
        text = " ".join(text.split())
        if len(text) > 110:
            text = text[:107] + "..."
        self.canvas.itemconfigure(self.detail, text=text, fill=WHITE if bright else DIM)

    def show(self) -> None:
        self.target = 1.0
        self.hide_at = 0

    def hide(self, delay: float = 0.0) -> None:
        self.hide_at = self.ticks + int(delay * 30) + 1

    def flash(self, title: str, detail: str = "", seconds: float = 3.0) -> None:
        self.canvas.itemconfigure(self.title, text=title)
        self.set_detail(detail)
        self.target = 1.0
        self.hide(delay=seconds)

    # -- animation (about 30 frames a second)
    def tick(self) -> None:
        self.ticks += 1
        if self.hide_at and self.ticks >= self.hide_at:
            self.target, self.hide_at = 0.0, 0
        if self.alpha != self.target:
            step = 0.16 if self.target > self.alpha else -0.12
            self.alpha = max(0.0, min(1.0, self.alpha + step))
            if abs(self.alpha - self.target) < 0.05:
                self.alpha = self.target
            try:
                self.win.attributes("-alpha", 0.97 * self.alpha)
            except tk.TclError:
                pass
            y = self.y + int((1 - self.alpha) * 16) if self.alpha > 0 else -4000
            self.win.geometry(f"+{self.x}+{y}")
        if self.alpha <= 0:
            return
        level = min(1.0, max(0.0, self.level_fn()) * 2.2)
        t = self.ticks / 30.0
        for i, bar in enumerate(self.bars):
            if self.state in ("listening", "dictating"):
                want = 0.12 + level * (0.55 + 0.45 * math.sin(t * 9 + i * 1.7) ** 2)
            elif self.state == "thinking":
                want = 0.2 + 0.6 * max(0.0, math.sin(t * 5 - i * 0.9)) ** 2
            elif self.state == "speaking":
                want = 0.25 + 0.55 * abs(math.sin(t * 7 + i * 1.3))
            else:
                want = 0.12
            self.bars_now[i] += (want - self.bars_now[i]) * 0.45
            h = 5 + self.bars_now[i] * 30
            x = 38 + i * 11
            self.canvas.coords(bar, x, self.H / 2 - h / 2, x, self.H / 2 + h / 2)


# ---------------------------------------------------------------- main window
EXAMPLES = [
    ("Open things", "“{n}, open Chrome and Notepad”"),
    ("Chats", "“{n}, open Rahul's chat in WhatsApp”"),
    ("Search", "“{n}, search this in Chrome”  (select text first)"),
    ("On screen", "“{n}, click Save”  ·  “read this”"),
    ("Type", "“{n}, type hello world”  ·  “send it”"),
    ("Windows", "“{n}, switch to VS Code”  ·  “close this”"),
]


class App:
    def __init__(self, cfg, engine, bus, set_muted, restart, level_fn, start_hidden: bool) -> None:
        self.cfg, self.engine, self.set_muted = cfg, engine, set_muted
        self._restart = restart
        self.events: queue.Queue = queue.Queue()
        self.tray = None
        self.told_background = False
        self.ready = False

        self.root = root = tk.Tk()
        root.title(cfg.name)
        root.minsize(720, 560)
        icon = _icon_path()
        if icon:
            try:
                root.iconbitmap(icon)
            except tk.TclError:
                pass
        from .onboarding import _style
        _style(root)
        w, h = 780, 600
        root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{max(20, (root.winfo_screenheight() - h) // 2 - 30)}")
        root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.popup = Popup(root, cfg, level_fn)
        self.popup.on_click = self.show_window
        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label=f"Open {cfg.name}", command=self.show_window)
        self.menu.add_command(label="Wake  (Ctrl+Alt+Space)", command=engine.wake)
        self.menu.add_command(label="Microphone on / off  (Ctrl+Alt+J)", command=self.toggle_mute)
        self.menu.add_command(label="Dictation on / off", command=self.toggle_dictation)
        self.menu.add_separator()
        self.menu.add_command(label=f"Quit {cfg.name}", command=self.quit)
        self.popup.on_menu = lambda x, y: self.menu.tk_popup(x, y)

        self._build()
        bus.on("*", self.events.put)             # engine threads -> UI thread
        self._set_state(engine.state)
        if start_hidden:
            root.withdraw()
        root.after(33, self._tick)

    # ------------------------------------------------------------- layout
    def _build(self) -> None:
        root, cfg = self.root, self.cfg
        header = ttk.Frame(root, padding=(28, 22, 28, 10))
        header.pack(fill="x")
        self.orb = tk.Canvas(header, width=44, height=44, highlightthickness=0, bg=ttk.Style().lookup("TFrame", "background") or "#ffffff")
        self.orb.pack(side="left")
        self.orb_halo = self.orb.create_oval(2, 2, 42, 42, outline="", fill="#e6eef7")
        self.orb_dot = self.orb.create_oval(12, 12, 32, 32, outline="", fill=STATE_COLOR["asleep"])
        titles = ttk.Frame(header)
        titles.pack(side="left", padx=(14, 0))
        self.status = ttk.Label(titles, text="Starting ...", style="H1.TLabel")
        self.status.pack(anchor="w")
        self.substatus = ttk.Label(titles, text="Loading speech models", style="Muted.TLabel")
        self.substatus.pack(anchor="w")
        self.mute_btn = ttk.Button(header, text="Turn microphone off", command=self.toggle_mute)
        self.mute_btn.pack(side="right")

        tabs = ttk.Notebook(root)
        tabs.pack(fill="both", expand=True, padx=20, pady=(6, 18))
        self.tabs = tabs

        # -- Home
        home = ttk.Frame(tabs, padding=(22, 18))
        tabs.add(home, text="  Home  ")
        ttk.Label(home, text="Try saying", style="H2.TLabel").pack(anchor="w")
        grid = ttk.Frame(home)
        grid.pack(fill="x", pady=(6, 14))
        for i, (label, line) in enumerate(EXAMPLES):
            ttk.Label(grid, text=label, style="Muted.TLabel", width=12).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Label(grid, text=line.format(n=cfg.name)).grid(row=i, column=1, sticky="w", pady=3)
        ttk.Label(home, text="Recent activity", style="H2.TLabel").pack(anchor="w", pady=(4, 6))
        box = ttk.Frame(home)
        box.pack(fill="both", expand=True)
        self.activity = ttk.Treeview(box, columns=("time", "heard", "did"), show="headings", height=7)
        for col, title, width in (("time", "Time", 70), ("heard", "You said", 300), ("did", "Result", 300)):
            self.activity.heading(col, text=title, anchor="w")
            self.activity.column(col, width=width, anchor="w", stretch=col != "time")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.activity.yview)
        self.activity.configure(yscrollcommand=scroll.set)
        self.activity.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._row = None

        # -- Settings
        from .onboarding import Settings
        settings = ttk.Frame(tabs)
        tabs.add(settings, text="  Settings  ")
        Settings(settings, cfg, on_restart=lambda: self.restart(False), on_rerun_setup=lambda: self.restart(True),
                 embed=True)

        # -- Help
        help_tab = ttk.Frame(tabs, padding=(22, 18))
        tabs.add(help_tab, text="  Help  ")
        ttk.Label(help_tab, text="How it works", style="H2.TLabel").pack(anchor="w")
        for line in [
            f"Say “{cfg.name}” and the command in one breath, or say “{cfg.name}”, wait for “Yes?”, then speak.",
            "After a command it keeps listening for a few seconds, so follow-ups need no name.",
            "A message is typed but never sent until you say “send it”.",
            f"Closing this window keeps {cfg.name} running. Find it in the system tray, next to the clock.",
            "Ctrl+Alt+J turns the microphone off and on. Ctrl+Alt+Space wakes it without the name.",
            "Your voice is recognised on this computer. No audio is saved or sent anywhere.",
        ]:
            ttk.Label(help_tab, text="•  " + line, wraplength=660, justify="left").pack(anchor="w", pady=3)
        buttons = ttk.Frame(help_tab)
        buttons.pack(anchor="w", pady=(18, 0))
        manual = next((p for p in (APP_DIR / "Manual.md", ROOT / "docs" / "INSTALL.md",
                                   APP_DIR.parent / "Manual.md") if p.exists()), None)
        if manual:
            ttk.Button(buttons, text="Open the manual", command=lambda: _open(manual)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Run setup again", command=lambda: self.restart(True)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Open logs folder", command=lambda: _open(LOGS_DIR)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Edit config file", command=lambda: _open(CONFIG_PATH)).pack(side="left")

    # ------------------------------------------------------------ actions
    def show_window(self, tab: int | None = None) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        if tab is not None:
            self.tabs.select(tab)

    def hide_window(self) -> None:
        self.root.withdraw()
        if not self.told_background:
            self.told_background = True
            self.popup.flash(f"{self.cfg.name} is still running",
                             f"Say “{self.cfg.name}” any time. Quit from the tray icon.", seconds=4)

    def open_settings(self) -> None:
        self.show_window(tab=1)

    def toggle_mute(self) -> None:
        self.set_muted(not self.engine.muted)

    def toggle_dictation(self) -> None:
        self.engine.set_dictation(not self.engine.dictating)

    def restart(self, rerun_setup: bool = False) -> None:
        self._restart(self, rerun_setup)

    def quit(self) -> None:
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    # ------------------------------------------------------------- render
    def _set_state(self, state: str) -> None:
        name = self.cfg.name
        color = STATE_COLOR.get(state, STATE_COLOR["asleep"])
        self.orb.itemconfigure(self.orb_dot, fill=color)
        if self.ready or state != "asleep":
            text = {"asleep": f"Waiting for “{name}”", "listening": "Listening", "thinking": "Working",
                    "speaking": "Speaking", "dictating": "Dictating", "muted": "Microphone off"}.get(state, name)
            sub = {"asleep": "Running in the background. Say the name to wake it.",
                   "listening": "Go ahead.", "thinking": "Carrying out your command.",
                   "speaking": "", "dictating": "Everything you say is typed. Say “stop dictation” to finish.",
                   "muted": "It hears nothing until you turn the microphone back on."}.get(state, "")
            self.status.configure(text=text)
            self.substatus.configure(text=sub)
        self.mute_btn.configure(text="Turn microphone on" if state == "muted" else "Turn microphone off")
        self.popup.set_state(state)

    def _log_row(self, heard: str) -> None:
        self._row = self.activity.insert("", 0, values=(dt.datetime.now().strftime("%H:%M:%S"), heard, ""))
        rows = self.activity.get_children()
        for extra in rows[60:]:
            self.activity.delete(extra)

    def _log_result(self, text: str) -> None:
        if self._row is not None and self.activity.exists(self._row):
            current = self.activity.set(self._row, "did")
            self.activity.set(self._row, "did", (current + "  " + text).strip()[:200])

    def _tick(self) -> None:
        try:
            while True:
                e = self.events.get_nowait()
                kind = e["event"]
                if kind == "state":
                    self._set_state(e["state"])
                elif kind == "heard" and e["accepted"]:
                    self.popup.set_detail("“" + e["text"] + "”")
                    self._log_row(e["text"])
                elif kind == "reply":
                    self.popup.set_detail(e["text"], bright=True)
                    self._log_result(e["text"])
                elif kind == "action":
                    if not e.get("message"):
                        self._log_result(("Done: " if e["ok"] else "Failed: ") + e["tool"].replace("_", " "))
                elif kind == "status":
                    self.substatus.configure(text=e["text"])
                    if e["text"].startswith("Could not"):
                        self.status.configure(text="Something is wrong")
                        self.popup.flash("Jarvis could not start listening", e["text"], seconds=6)
                elif kind == "ready":
                    self.ready = True
                    self._set_state(self.engine.state)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.popup.tick()
        if self.popup.ticks % 15 == 0 and _show_requested():
            self.show_window()
        try:
            self.root.after(33, self._tick)
        except tk.TclError:
            pass


from .desktop import request_show, show_requested as _show_requested  # noqa: E402,F401


# ----------------------------------------------------------- tray and hotkeys
def _start_tray(app: App) -> None:
    try:
        import pystray
        from PIL import Image, ImageDraw
    except Exception as e:
        log.info("tray icon unavailable: %s", e)
        return
    try:
        icon = _icon_path()
        image = Image.open(icon) if icon else None
    except Exception:
        image = None
    if image is None:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.ellipse((4, 4, 60, 60), fill=(15, 18, 24, 255))
        draw.ellipse((18, 18, 46, 46), fill=(56, 189, 248, 255))
    on_ui = lambda fn: (lambda icon=None, item=None: app.root.after(0, fn))  # noqa: E731
    menu = pystray.Menu(
        pystray.MenuItem(f"Open {app.cfg.name}", on_ui(app.show_window), default=True),
        pystray.MenuItem("Wake", on_ui(app.engine.wake)),
        pystray.MenuItem("Microphone on / off", on_ui(app.toggle_mute)),
        pystray.MenuItem("Dictation on / off", on_ui(app.toggle_dictation)),
        pystray.MenuItem("Settings", on_ui(app.open_settings)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(f"Quit {app.cfg.name}", on_ui(app.quit)),
    )
    app.tray = pystray.Icon("jarvis", image, app.cfg.name, menu)
    app.tray.run_detached()


def _start_hotkeys(app: App) -> None:
    """Ctrl+Alt+J = microphone on/off, Ctrl+Alt+Space = wake. Windows only."""
    if sys.platform != "win32":
        return

    def loop():
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x0312
        ok1 = user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x4A)   # J
        ok2 = user32.RegisterHotKey(None, 2, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x20)   # Space
        if not (ok1 and ok2):
            log.warning("could not register global hotkeys (already in use?)")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                if msg.wParam == 1:
                    app.root.after(0, app.toggle_mute)
                elif msg.wParam == 2:
                    app.root.after(0, app.engine.wake)

    threading.Thread(target=loop, name="hotkeys", daemon=True).start()


def run_ui(cfg, engine, bus, set_muted, restart, on_ready=None, start_hidden=False, level_fn=None) -> None:
    app = App(cfg, engine, bus, set_muted, restart, level_fn or (lambda: 0.0), start_hidden)
    _show_requested()                    # create the event so a second launch can signal us
    _start_tray(app)
    if cfg.hotkeys_enabled:
        _start_hotkeys(app)
    if on_ready is not None:
        on_ready(app)
    app.root.mainloop()

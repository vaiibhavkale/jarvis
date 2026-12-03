"""The desktop interface: an app window and the wake pill, both drawn with web technology
inside native windows (WebView2 through pywebview).

  app window   jarvis/web/app.html  - home, what to say, settings, help, first-run setup
  pill         jarvis/web/pill.html - small always-on-top capsule above the taskbar

Python talks to the pages by calling `window.jarvisEvent({...})`; the pages call back
through the `Api` / `PillApi` objects below.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import sys
import threading
import time
from pathlib import Path

from . import __version__, config, models
from .config import APP_DIR, CONFIG_PATH, DATA_DIR, LOGS_DIR, ROOT
from .desktop import MicFeed, Trial, get_autostart, input_devices, set_autostart

log = logging.getLogger("jarvis.webui")

WEB = Path(__file__).resolve().parent / "web"
PILL_TITLE = "Jarvis pill"
IDLE = (64, 14)           # pill size while idle, in CSS pixels. The window itself is the pill.
AWAKE = (170, 52)         # awake with no text yet: just the moving bars


def pill_size(text: str) -> tuple[int, int]:
    """Pill size for the text it has to show: wider for longer text, taller when it wraps to two lines."""
    text = (text or "").strip()
    if not text:
        return AWAKE
    if len(text) <= 58:
        return (min(600, 150 + int(len(text) * 7.4)), 52)
    return (600, 72)
ACTIVE_STATES = ("listening", "thinking", "speaking", "dictating")


def available() -> bool:
    try:
        import webview  # noqa: F401  (checks the package is installed)
        return (WEB / "app.html").exists()
    except Exception as e:
        log.info("web interface unavailable: %s", e)
        return False


def _icon() -> str | None:
    for p in (APP_DIR / "jarvis.ico", ROOT / "packaging" / "jarvis.ico"):
        if p.exists():
            return str(p)
    return None



def _ollama_models(cfg) -> list[str]:
    """Models to offer in Settings: whatever Ollama has installed, plus the ones chosen now."""
    from . import ollama
    have = [m[:-7] if m.endswith(":latest") else m for m in (ollama.installed(timeout=1.5) or [])]
    chosen = [cfg.talk_model, cfg.agent_model, cfg.deep_model]
    out = []
    for m in chosen + list(config.OLLAMA_MODELS) + sorted(have):
        if m and m not in out and (m in have or m in chosen or not have):
            out.append(m)
    return out

class Shell:
    def __init__(self, cfg, engine, bus, runtime, start_hidden: bool) -> None:
        self.cfg, self.engine, self.bus, self.runtime = cfg, engine, bus, runtime
        self.start_hidden = start_hidden
        self.events: queue.Queue = queue.Queue()
        self.main = self.pill = self.tray = None
        self.main_ready = self.pill_ready = False
        self.quitting = False
        self.booted = False
        self.scale = 1.0                 # window pixels per CSS pixel, measured when the pill loads
        self.pill_awake = False
        self.pill_text = ""
        self._pill_heard = ("", 0.0)       # words heard just before the pill woke up, shown once it does
        self.native = None               # the natively drawn pill (Windows); the web pill is the fallback
        self.pill_generation = 0
        self.state = "asleep"
        self.mic = MicFeed()             # used only during setup; the engine has its own microphone
        self.trial = Trial(cfg, self.mic, self.events.put, runtime.parts.get("recognizer"))
        self.needs_setup = (not config.read_state().get("onboarded")) or bool(models.missing(models.needed(cfg)))
        bus.on("*", self.events.put)

    # ------------------------------------------------------------ windows
    def run(self) -> None:
        import webview
        screen = webview.screens[0]
        self.screen = (screen.width, screen.height)
        show_main = self.needs_setup or not self.start_hidden
        self.main = webview.create_window(
            self.cfg.name, url=str(WEB / "app.html"), js_api=Api(self), width=1040, height=700,
            frameless=True, easy_drag=False, resizable=False, hidden=not show_main,
            background_color="#080b10", text_select=True)
        if sys.platform == "win32":
            try:
                from .pillwin import NativePill
                self.native = NativePill(on_click=self.show_main).start()
                self.native.set_idle_visible(self.cfg.pill_idle and not self.needs_setup)
                log.info("native pill started")
            except Exception:
                log.exception("native pill unavailable; using the web pill")
                self.native = None
        if self.native is None:
            self.pill = webview.create_window(
                PILL_TITLE, url=str(WEB / "pill.html"), js_api=PillApi(self), width=IDLE[0], height=IDLE[1],
                x=int((self.screen[0] - IDLE[0]) / 2), y=int(self.screen[1] - IDLE[1] - 54), frameless=True,
                easy_drag=False, resizable=False, on_top=True, background_color="#0a0a0b", focus=False,
                shadow=False, min_size=(10, 10))
            self.pill.events.loaded += self._pill_loaded_event
        self.main.events.closing += self._on_closing
        self.main.events.loaded += self._main_loaded
        (DATA_DIR / "webview").mkdir(parents=True, exist_ok=True)
        webview.start(self._started, icon=_icon(), private_mode=False, storage_path=str(DATA_DIR / "webview"))

    def _started(self) -> None:
        """Runs on a worker thread once the windows exist."""
        self._start_tray()
        if self.cfg.hotkeys_enabled:
            self._start_hotkeys()
        threading.Thread(target=self._pump, name="ui-events", daemon=True).start()
        if not self.needs_setup:
            self._boot()

    def _boot(self) -> None:
        if self.booted:
            return
        self.booted = True
        self.engine._wake |= {w.lower() for w in self.cfg.wake_words}
        if self.trial.recognizer is not None:
            self.runtime.parts["recognizer"] = self.trial.recognizer
        threading.Thread(target=self.runtime.boot, name="boot", daemon=True).start()

    def _main_loaded(self, *_):
        self.main_ready = True

    def _on_closing(self, *_):
        if self.quitting:
            return True
        if self.needs_setup and not self.booted:       # setup abandoned: nothing to keep running
            threading.Thread(target=self.quit, daemon=True).start()
            return False
        self.main.hide()
        self.flash(f"{self.cfg.name} is still running. Say “{self.cfg.name}” any time.", 4)
        return False

    def show_main(self, view: str | None = None) -> None:
        try:
            self.main.show()
            self.main.restore()
        except Exception:
            log.debug("could not show the app window", exc_info=True)
        if view:
            self.events.put({"event": "show", "view": view})

    def quit(self) -> None:
        self.quitting = True
        if self.native is not None:
            self.native.close()
        self.trial.stop()
        self.mic.close()
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        for w in (self.pill, self.main):
            if w is None:
                continue
            try:
                w.destroy()
            except Exception:
                pass

    # --------------------------------------------------------------- pill
    def _pill_hwnd(self):
        """The pill's native window on Windows, or None."""
        if sys.platform != "win32":
            return None
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            return user32.FindWindowW(None, PILL_TITLE) or None
        except Exception:
            return None

    def _pill_place(self, size, show: bool = True) -> None:
        """Size the pill and sit it just above the taskbar, centred, without taking focus.

        On Windows this talks to the window directly, in real pixels, so display scaling
        (125%, 150% ...) cannot push it off screen.
        """
        hwnd = self._pill_hwnd()
        if hwnd:
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.windll.user32
                user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
                try:
                    user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
                    dpi = user32.GetDpiForWindow(hwnd) or 96
                except Exception:
                    dpi = 96
                scale = dpi / 96.0
                area = wintypes.RECT()
                user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)      # desktop minus the taskbar
                if area.right - area.left < 200:
                    area.left, area.top, area.right, area.bottom = 0, 0, self.screen[0], self.screen[1]
                w, h = int(size[0] * scale), int(size[1] * scale)
                x = area.left + (area.right - area.left - w) // 2
                y = area.bottom - h - int(4 * scale)
                flags = 0x0010 | (0x0040 if show else 0)                            # NOACTIVATE [| SHOWWINDOW]
                user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, y, w, h, flags)   # -1 = always on top
                # Clip the window to a capsule. This is what makes it a pill; no transparency is involved.
                gdi32 = ctypes.windll.gdi32
                gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
                user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
                radius = h if size[1] <= 52 else int(34 * scale)
                user32.SetWindowRgn(hwnd, gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius, radius), True)
                log.info("pill placed at %d,%d size %dx%d (dpi %d, shown=%s)", x, y, w, h, dpi, show)
                return
            except Exception:
                log.exception("could not place the pill natively")
        try:
            w, h = int(size[0] * self.scale), int(size[1] * self.scale)
            sw, sh = self.screen
            self.pill.resize(w, h)
            self.pill.move(int((sw - w) / 2), int(sh - h - 54 * self.scale))
            if show:
                self.pill.show()
        except Exception:
            log.debug("could not place the pill", exc_info=True)

    def _pill_hide(self) -> None:
        hwnd = self._pill_hwnd()
        try:
            if hwnd:
                import ctypes
                ctypes.windll.user32.ShowWindow(ctypes.c_void_p(hwnd), 0)
            else:
                self.pill.hide()
        except Exception:
            log.debug("could not hide the pill", exc_info=True)

    def pill_loaded(self, inner_width: float = 0) -> None:
        """Called when the pill page has loaded (by the page itself, or by the window's loaded event)."""
        if self.pill_ready:
            return
        if inner_width and inner_width > 10:
            self.scale = max(0.8, min(3.0, IDLE[0] / float(inner_width)))
        self.pill_ready = True
        self._tool_window()
        self._js(self.pill, {"event": "config", "name": self.cfg.name})
        visible = self.cfg.pill_idle and not self.needs_setup
        self._pill_place(IDLE, show=visible)
        if not visible:
            self._pill_hide()

    def _pill_loaded_event(self, *_):
        def later():
            time.sleep(1.0)              # give the page's own call a moment; this is the safety net
            self.pill_loaded(0)
        threading.Thread(target=later, daemon=True).start()

    def _tool_window(self) -> None:
        """Keep the pill out of the taskbar and Alt+Tab."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            hwnd = user32.FindWindowW(None, PILL_TITLE)
            if hwnd:
                style = user32.GetWindowLongW(hwnd, -20)
                user32.SetWindowLongW(hwnd, -20, (style | 0x80 | 0x08000000) & ~0x40000)
        except Exception:
            log.debug("could not restyle the pill window", exc_info=True)

    def _pill_state(self, state: str) -> None:
        if not self.pill_ready:
            return
        awake = state in ACTIVE_STATES
        self.pill_generation += 1
        generation = self.pill_generation
        if awake and not self.pill_awake:
            self.pill_awake = True
            self.pill_text = ""
            self._pill_place(AWAKE)
            heard, at = self._pill_heard
            if heard and time.monotonic() - at < 2.0:      # the words that woke it arrived a moment earlier
                self.pill_text = heard
                self._pill_place(pill_size(heard))
                self._js(self.pill, {"event": "heard", "text": heard.strip("\u201c\u201d"), "accepted": True})
        if awake or not self.pill_awake:
            self._js(self.pill, {"event": "state", "state": state})
        if not awake and self.pill_awake:
            def settle():
                time.sleep(1.6)                        # leave the last reply readable for a moment
                if generation != self.pill_generation:
                    return
                self._js(self.pill, {"event": "state", "state": "asleep"})
                time.sleep(0.35)
                if generation != self.pill_generation:
                    return
                self.pill_awake = False
                self._pill_place(IDLE, show=self.cfg.pill_idle)
                if not self.cfg.pill_idle:
                    self._pill_hide()
            threading.Thread(target=settle, daemon=True).start()

    def flash(self, text: str, seconds: float = 3.0) -> None:
        if self.native is not None:
            self.native.flash(text, seconds)
            return
        if not self.pill_ready:
            return
        self.pill_generation += 1
        generation = self.pill_generation
        if not self.pill_awake:
            self._pill_place(pill_size(text))
        self._js(self.pill, {"event": "flash", "text": text, "seconds": seconds})

        def settle():
            time.sleep(seconds + 0.4)
            if generation == self.pill_generation and not self.pill_awake:
                self._pill_place(IDLE, show=self.cfg.pill_idle)
                if not self.cfg.pill_idle:
                    self._pill_hide()
        threading.Thread(target=settle, daemon=True).start()

    # ------------------------------------------------------------- events
    def _js(self, window, payload: dict) -> None:
        try:
            window.evaluate_js("window.jarvisEvent && window.jarvisEvent(" + json.dumps(payload) + ")")
        except Exception:
            log.debug("could not reach a window", exc_info=True)

    def _pump(self) -> None:
        """Forwards engine events to the pages and feeds the level meters."""
        from .desktop import show_requested as _show_requested
        last_level = 0.0
        tick = 0
        while not self.quitting:
            try:
                e = self.events.get(timeout=0.06)
            except queue.Empty:
                e = None
            if e is not None:
                kind = e.get("event")
                if kind == "state":
                    self.state = e["state"]
                    if self.native is not None:
                        self.native.set_state(e["state"])
                    self._pill_state(e["state"])
                elif kind == "partial":
                    words = "\u201c" + e.get("text", "") + "\u2026\u201d"
                    if self.native is not None:
                        self.native.set_text(words, dim=True)
                    elif self.pill_ready and self.pill_awake:
                        self._js(self.pill, {"event": "heard", "text": e.get("text", "") + "\u2026", "accepted": True})
                elif kind in ("heard", "reply") and self.native is not None:
                    if kind == "reply":
                        self.native.set_text(e.get("text", ""))
                    elif e.get("accepted"):
                        self.native.set_text("\u201c" + e.get("text", "") + "\u201d", dim=True)
                elif kind in ("heard", "reply") and self.pill_ready:
                    if kind == "heard" and e.get("accepted") and not self.pill_awake:
                        self._pill_heard = ("\u201c" + e.get("text", "") + "\u201d", time.monotonic())
                    if self.pill_awake and (kind == "reply" or e.get("accepted")):
                        shown = e.get("text", "") if kind == "reply" else "\u201c" + e.get("text", "") + "\u201d"
                        if pill_size(shown) != pill_size(self.pill_text):
                            self._pill_place(pill_size(shown))       # grow or shrink to fit the words
                        self.pill_text = shown
                    self._js(self.pill, e)
                if self.main_ready and kind != "level":
                    self._js(self.main, e)
            now = time.monotonic()
            if now - last_level >= 0.06:
                last_level = now
                tick += 1
                setup_mic = self.mic.is_open
                level = self.mic.level if setup_mic else self.runtime.level()
                if self.native is not None:
                    self.native.set_level(level)
                if self.pill_ready and self.pill_awake:
                    self._js(self.pill, {"event": "level", "level": round(level, 3)})
                if self.main_ready and (setup_mic or self.state in ("listening", "dictating")):
                    self._js(self.main, {"event": "level", "level": round(level, 3), "error": bool(self.mic.error)})
                if tick % 8 == 0 and _show_requested():      # Jarvis was launched again: bring the window up
                    self.show_main()

    # ---------------------------------------------------- tray and hotkeys
    def _start_tray(self) -> None:
        try:
            import pystray
            from PIL import Image
            icon = _icon()
            image = Image.open(icon) if icon else Image.new("RGBA", (64, 64), (56, 189, 248, 255))
        except Exception as e:
            log.info("tray icon unavailable: %s", e)
            return
        do = lambda fn: (lambda icon=None, item=None: fn())  # noqa: E731
        menu = pystray.Menu(
            pystray.MenuItem(f"Open {self.cfg.name}", do(self.show_main), default=True),
            pystray.MenuItem("Wake", do(self.engine.wake)),
            pystray.MenuItem("Microphone on / off", do(self.toggle_mute)),
            pystray.MenuItem("Dictation on / off", do(lambda: self.engine.set_dictation(not self.engine.dictating))),
            pystray.MenuItem("Settings", do(lambda: self.show_main("settings"))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(f"Quit {self.cfg.name}", do(self.quit)),
        )
        self.tray = pystray.Icon("jarvis", image, self.cfg.name, menu)
        self.tray.run_detached()

    def _start_hotkeys(self) -> None:
        if sys.platform != "win32":
            return

        def loop():
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            user32.RegisterHotKey(None, 1, 0x1 | 0x2 | 0x4000, 0x4A)     # Ctrl+Alt+J
            user32.RegisterHotKey(None, 2, 0x1 | 0x2 | 0x4000, 0x20)     # Ctrl+Alt+Space
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    if msg.wParam == 1:
                        self.toggle_mute()
                    elif msg.wParam == 2:
                        self.engine.wake()

        threading.Thread(target=loop, name="hotkeys", daemon=True).start()

    def toggle_mute(self) -> None:
        self.runtime.set_muted(not self.engine.muted)
        if self.engine.muted:
            self.flash("Microphone off. Ctrl+Alt+J turns it back on.", 2.5)


class PillApi:
    def __init__(self, shell: Shell) -> None:
        self._shell = shell

    def pill_ready(self, inner_width=0, inner_height=0):
        self._shell.pill_loaded(inner_width)

    def open_app(self):
        self._shell.show_main()


class Api:
    """Everything the app window can ask for. Methods run on pywebview worker threads."""

    def __init__(self, shell: Shell) -> None:
        self._shell = shell

    # -- start-up
    def boot_info(self):
        s, cfg = self._shell, self._shell.cfg
        todo = models.missing(models.needed(cfg))
        return {
            "name": cfg.name, "address": cfg.address, "version": __version__,
            "onboarded": bool(config.read_state().get("onboarded")),
            "needs_download": bool(todo), "download_mb": sum(models.MANIFEST[n][2] for n in todo),
            "ready": s.runtime.parts.get("mic") is not None, "state": s.engine.state,
            "llm": s.engine.router.model if s.engine.router and s.engine.router.base else "",
            "voice": s.runtime.parts["voice"].status() if s.runtime.parts.get("voice") else None,
            "brain": {"local": cfg.local_brain, "models": _ollama_models(cfg), "selected": cfg.agent_model,
                      "talk": cfg.talk_model, "agent": cfg.agent_model, "deep": cfg.deep_model,
                      "has_openai": bool(cfg.openai_key), "enabled": cfg.brain_enabled,
                      "provider": s.engine.brain.provider if s.engine.brain else "",
                      "model": s.engine.brain.model if s.engine.brain else "",
                      "error": s.engine.brain.last_error if s.engine.brain else ""},
            "devices": [list(d) for d in input_devices()],
            "settings": {
                "input_device": cfg.input_device, "stt_model": models.stt_name(cfg), "tts_engine": cfg.tts_engine,
                "persona": cfg.persona, "follow_up_seconds": int(cfg.follow_up_seconds),
                "require_wake_word": cfg.require_wake_word, "tts_enabled": cfg.tts_enabled,
                "speak_confirmations": cfg.speak_confirmations, "pill_idle": cfg.pill_idle,
                "confirm_sensitive": cfg.confirm_sensitive, "llm_enabled": cfg.llm_enabled,
                "brain_enabled": cfg.brain_enabled, "voice_match": cfg.voice_match,
                "noise_removal": cfg.noise_removal,
                "autostart": get_autostart(),
            },
        }

    # -- window
    def minimize_window(self):
        self._shell.main.minimize()

    def hide_window(self):
        self._shell._on_closing()

    def quit_app(self):
        self._shell.quit()

    def open_item(self, kind):
        target = {"logs": LOGS_DIR, "config": CONFIG_PATH}.get(kind)
        if kind == "manual":
            target = next((p for p in (APP_DIR / "docs" / "INSTALL.md", ROOT / "docs" / "INSTALL.md") if p.exists()),
                          None)
        if target is not None:
            try:
                os.startfile(str(target))
            except Exception:
                log.debug("could not open %s", target, exc_info=True)

    # -- talking to Jarvis
    def run_command(self, text):
        text = (text or "").strip()
        if text and self._shell.booted:
            self._shell.engine.submit_text(text)

    def toggle_mute(self):
        self._shell.toggle_mute()

    # -- first-run setup
    def start_download(self):
        shell = self._shell
        wanted = models.needed(shell.cfg)
        sizes = {n: models.MANIFEST[n][2] * 1048576 for n in models.missing(wanted)}
        grand = sum(sizes.values()) or 1
        seen = {"bytes": 0, "name": ""}

        def progress(name, done, total):
            if seen["name"] != name:
                seen["bytes"] += sizes.get(seen["name"], 0)
                seen["name"] = name
            got = seen["bytes"] + max(done, 0)
            shell.events.put({"event": "download", "phase": "unpacking" if done < 0 else "downloading",
                              "percent": round(min(99.0, got * 100 / grand), 1),
                              "done_mb": int(min(got, grand)) >> 20, "total_mb": int(grand) >> 20})

        def work():
            try:
                models.ensure(wanted, progress)
                shell.events.put({"event": "download", "phase": "done", "percent": 100})
            except Exception as e:
                log.exception("download failed")
                shell.events.put({"event": "download", "phase": "error", "error": str(e)})

        threading.Thread(target=work, name="download", daemon=True).start()

    def mic_open(self, value):
        shell = self._shell
        shell.cfg.input_device = value or ""
        config.set_value("audio", "input_device", shell.cfg.input_device)
        shell.mic.open(shell.cfg.input_device)

    def mic_close(self):
        if self._shell.mic.on_audio is None:
            self._shell.mic.close()

    def trial_start(self):
        self._shell.trial.start()

    def trial_stop(self):
        self._shell.trial.stop()

    def finish_onboarding(self, autostart=None):
        shell = self._shell
        shell.trial.stop()
        shell.mic.close()
        if autostart is not None:
            set_autostart(bool(autostart))
        config.write_state(onboarded=True)
        shell.needs_setup = False
        shell.events.put({"event": "onboarded"})
        if shell.native is not None:
            shell.native.set_idle_visible(shell.cfg.pill_idle)
        if shell.cfg.pill_idle and shell.pill_ready:
            shell._pill_place(IDLE)
        shell._boot()

    # -- settings
    def save_settings(self, s):
        cfg = self._shell.cfg
        name = str(s.get("name") or "Jarvis").strip()[:20] or "Jarvis"
        config.set_value("assistant", "name", name)
        config.set_value("assistant", "address", str(s.get("address", "")).strip()[:20])
        config.set_value("assistant", "persona", "plain" if s.get("persona") == "plain" else "jarvis")
        config.set_value("assistant", "require_wake_word", bool(s.get("require_wake_word", True)))
        config.set_value("assistant", "follow_up_seconds", max(0, min(30, int(s.get("follow_up_seconds", 8)))))
        config.set_value("assistant", "speak_confirmations", bool(s.get("speak_confirmations", True)))
        config.set_value("audio", "input_device", str(s.get("input_device", "")))
        if s.get("stt_model") in ("parakeet", "whisper", "moonshine"):
            config.set_value("stt", "model", s["stt_model"])
        config.set_value("tts", "enabled", bool(s.get("tts_enabled", True)))
        config.set_value("tts", "engine", s.get("tts_engine") if s.get("tts_engine") in ("indian", "female", "kokoro", "piper", "ryan") else "indian")
        vm = s.get("voice_match")
        config.set_value("audio", "voice_match", vm if vm in ("off", "relaxed", "normal", "strict") else "normal")
        config.set_value("audio", "noise_removal", bool(s.get("noise_removal", True)))
        config.set_value("safety", "confirm_sensitive", bool(s.get("confirm_sensitive", True)))
        config.set_value("llm", "enabled", bool(s.get("llm_enabled", True)))
        config.set_value("ui", "pill_idle", bool(s.get("pill_idle", True)))
        config.set_value("brain", "enabled", bool(s.get("brain_enabled", True)))
        openai_key = str(s.get("openai_key") or "").strip()
        if cfg.local_brain:
            known = set(_ollama_models(cfg))
            for role in ("talk", "agent", "deep"):
                chosen = str(s.get(f"{role}_model") or "")
                if chosen in known:
                    config.set_value("brain", f"{role}_model", chosen)
        if openai_key and not cfg.local_brain:
            config.write_key(openai_key)
        if name.lower() not in cfg.wake_words:
            config.set_value("assistant", "wake_words", [name.lower()] + cfg.wake_words)
        set_autostart(bool(s.get("autostart")))
        self._shell.runtime.restart(False)
        self._shell.quit()

    # -- voice match
    def voice_teach(self, phrases=5):
        gate = self._shell.runtime.parts.get("voice")
        if gate is None:
            return {"error": "Voice matching is off or still starting. Turn on “Only my voice”, save, and try again."}
        gate.start_enrollment(max(3, min(8, int(phrases or 5))))
        return gate.status()

    def voice_forget(self):
        gate = self._shell.runtime.parts.get("voice")
        if gate is None:
            return None
        gate.forget()
        return gate.status()

    def rerun_setup(self):
        self._shell.runtime.restart(True)
        self._shell.quit()


def run_shell(cfg, engine, bus, runtime, start_hidden: bool = False) -> None:
    """Blocks until the user quits. Raises if the web interface cannot start."""
    Shell(cfg, engine, bus, runtime, start_hidden).run()

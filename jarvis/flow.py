"""Use Flow's Windows hands-free shortcut with a temporary command field."""
import logging
import threading
import time


log = logging.getLogger(__name__)


class FlowCapture:
    def __init__(self, backend, engine):
        self.backend = backend
        self.engine = engine
        self.active = threading.Event()
        self.finished = threading.Event()
        self.cancelled = threading.Event()
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self._wake_pending = False
        self._recover = None

    def take_wake(self, text, overlapped, partial=False):
        woke, rest = self.engine.split_wake(text)
        if not woke or self.engine.muted:
            return False
        if rest.lower().strip(" .,!?") not in ("", "again"):
            return False
        speaker = self.engine.speaker
        if overlapped and speaker and speaker.spoken:
            # A wake word in Jarvis's own reply can come back through the microphone.
            if self.engine.split_wake(speaker.spoken[-1])[0] or "jarvis" in speaker.spoken[-1].lower():
                return False
        return self.start_turn(partial)

    def start_turn(self, partial=False):
        if self.engine.muted:
            return False
        with self._lock:
            if self.active.is_set():
                return True
            self._recover = None
            self.finished.clear()
            self.cancelled.clear()
            self.ready.clear()
            self._wake_pending = partial
            self.active.set()
            self.engine.flow_listening.set()
            self.engine._stop_speaking()
            threading.Thread(target=self._capture, daemon=True, name="wispr-flow").start()
        return True

    def consume_wake_tail(self):
        with self._lock:
            if self.active.is_set() and self._wake_pending:
                self._wake_pending = False
                return True
            return False

    def end_phrase(self, recover=None):
        with self._lock:
            if not self.active.is_set():
                return False
            if self._wake_pending:
                self._wake_pending = False
            elif self.ready.is_set() and not self.finished.is_set():
                self._recover = recover
                self.finished.set()
            return True

    def _capture(self):
        root = previous = None
        recording = False
        text = ""
        failure = "Wispr Flow did not return any text."
        try:
            import ctypes
            import tkinter as tk
            import pyautogui
            previous = self.backend.active_window()
            root = tk.Tk()
            root.withdraw()
            root.title("Jarvis dictation")
            # Flow needs a mapped, focusable field. Set opacity before first mapping.
            root.overrideredirect(True)
            root.geometry("360x60+0+0")
            root.attributes("-alpha", 0.0)
            entry = tk.Text(root, height=2, width=48)
            entry.pack()
            root.protocol("WM_DELETE_WINDOW", self.cancelled.set)
            root.deiconify()
            root.update()
            user = ctypes.windll.user32
            hwnd = user.GetAncestor(entry.winfo_id(), 2)  # GA_ROOT: actual top-level window
            foreground = user.GetForegroundWindow()
            other = user.GetWindowThreadProcessId(foreground, None)
            own = ctypes.windll.kernel32.GetCurrentThreadId()
            ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
            ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
            attached = other and other != own and user.AttachThreadInput(own, other, True)
            try:
                for _ in range(12):
                    user.SetForegroundWindow(hwnd)
                    entry.focus_force()
                    root.update()
                    if user.GetForegroundWindow() == hwnd:
                        break
                    time.sleep(0.04)
            finally:
                if attached:
                    user.AttachThreadInput(own, other, False)
            if ctypes.windll.user32.GetForegroundWindow() != hwnd:
                raise RuntimeError("Windows did not focus the dictation field.")
            pyautogui.hotkey("ctrl", "winleft", "space")
            recording = True
            log.info("Flow capture started")
            self.ready.set()
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and not self.cancelled.is_set():
                root.update()
                text = entry.get("1.0", "end-1c").strip()
                if text and (not recording or self.finished.is_set()):
                    recording = False
                    break
                if ctypes.windll.user32.GetForegroundWindow() != hwnd:
                    raise RuntimeError("The dictation field lost focus.")
                if recording and self.finished.is_set():
                    pyautogui.hotkey("ctrl", "winleft", "space")
                    recording = False
                    log.info("Flow capture ended, awaiting transcript")
                    deadline = time.monotonic() + 12
                if not recording:
                    text = entry.get("1.0", "end-1c").strip()
                    if text:
                        break
                time.sleep(0.04)
        except Exception:
            failure = "The dictation window could not keep focus."
            log.exception("Flow capture failed")
        finally:
            try:
                if recording:
                    pyautogui.press("esc")
                if root is not None:
                    root.destroy()
                if not text and self._recover and not self.cancelled.is_set() and not self.engine.muted:
                    log.warning("No Flow transcript delivered; recovering this utterance locally")
                    try:
                        text = self._recover().strip()
                    except Exception:
                        log.exception("Local transcript recovery failed")
                if previous and not self.cancelled.is_set():
                    current = self.backend.active_window()
                    for _ in range(5):
                        if current and current.handle == previous.handle:
                            break
                        self.backend.focus_window(previous)
                        time.sleep(0.08)
                        current = self.backend.active_window()
                    if not current or current.handle != previous.handle:
                        failure = "I couldn't return to the previous window to run your command."
                        text = ""
                self.engine.flow_listening.clear()
                if not self.engine.muted and not self.cancelled.is_set():
                    if text:
                        log.info("Dictation submitted (%d characters)", len(text))
                        self.engine.submit_text(text)
                    else:
                        log.warning("Dictation ended: %s", failure)
                        self.engine.say(failure)
            finally:
                self.engine.flow_listening.clear()
                self._recover = None
                self.active.clear()

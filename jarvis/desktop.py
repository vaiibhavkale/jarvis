"""Desktop helpers shared by the app windows: microphones, start-with-Windows, the voice trial.

Nothing here draws anything, so both the web interface and the fallback interface use it.
"""
from __future__ import annotations

import logging
import queue
import sys
import threading

from . import config, models
from .config import FROZEN, ROOT

log = logging.getLogger("jarvis.desktop")


def input_devices() -> list[tuple[str, str]]:
    """[(label shown, value stored in config)] for microphones; first entry is the Windows default."""
    out = [("Windows default microphone", "")]
    try:
        import sounddevice as sd
        devices, apis = sd.query_devices(), sd.query_hostapis()
        default_in = sd.default.device[0]
        api = devices[default_in]["hostapi"] if default_in is not None and default_in >= 0 else 0
        for d in devices:
            if d["max_input_channels"] > 0 and d["hostapi"] == api:
                out.append((d["name"], f"{d['name']}, {apis[api]['name']}"))
    except Exception as e:
        log.warning("could not list microphones: %s", e)
    return out


# ------------------------------------------------ second launch -> show window
SHOW_EVENT = "Local\\JarvisAssistantShowWindow"
_show_handle = None


def show_requested() -> bool:
    """True once each time another Jarvis.exe was started while this one runs."""
    global _show_handle
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateEventW.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        if _show_handle is None:
            _show_handle = kernel32.CreateEventW(None, False, False, SHOW_EVENT)   # auto-reset
        return bool(_show_handle) and kernel32.WaitForSingleObject(_show_handle, 0) == 0
    except Exception:
        return False


def request_show() -> None:
    """Called by a second instance: ask the running Jarvis to bring its window up."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenEventW.restype = ctypes.c_void_p
        kernel32.SetEvent.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenEventW(0x0002, False, SHOW_EVENT)      # EVENT_MODIFY_STATE
        if handle:
            kernel32.SetEvent(handle)
            kernel32.CloseHandle(handle)
    except Exception:
        log.debug("could not signal the running instance", exc_info=True)


# ------------------------------------------------------- start with Windows
def autostart_command() -> str:
    if FROZEN:
        return f'"{sys.executable}" --background'
    return f'"{ROOT / "run-background.bat"}" --background'


def get_autostart() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.QueryValueEx(key, "Jarvis")
        return True
    except Exception:
        return False


def set_autostart(on: bool) -> None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, "Jarvis", 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "Jarvis")
                except FileNotFoundError:
                    pass
    except Exception as e:
        log.warning("could not change start-with-Windows: %s", e)


# ---------------------------------------------------------------- microphone
class MicFeed:
    """Opens a microphone and reports its level; optionally hands audio chunks on."""

    def __init__(self) -> None:
        self.level = 0.0
        self.error = ""
        self._stream = None
        self.on_audio = None

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self, device) -> None:
        self.close()
        self.error = ""
        try:
            import sounddevice as sd

            def callback(indata, frames, time_info, status):
                chunk = indata[:, 0]
                peak = float(abs(chunk).max()) if len(chunk) else 0.0
                self.level = max(peak, self.level * 0.85)
                if self.on_audio is not None:
                    self.on_audio(chunk.copy())

            self._stream = sd.InputStream(samplerate=16000, channels=1, dtype="float32", blocksize=512,
                                          device=config._device(device), callback=callback)
            self._stream.start()
        except Exception as e:
            self.error = str(e)
            self._stream = None

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.level = 0.0


# --------------------------------------------------------------- voice trial
TRIAL = [("{name}, what time is it", "tell_time"),
         ("{name}, open Notepad", "open"),
         ("{name}, volume up", "volume")]


def judge(cfg, text: str, wanted: str) -> tuple[str, str]:
    """How a spoken trial line was understood.

    Returns (verdict, word): verdict is "ok", "learned" (the command was right but the name
    was heard as `word`, which is then accepted as a wake word), "no-name" or "no-command".
    """
    from .actions.backend import DryRunBackend
    from .engine import Engine
    from .nlu.parser import parse, rescue

    def tool_of(command: str) -> str:
        intents, _ = parse(command)
        if not intents and rescue(command):
            intents, _ = parse(rescue(command))
        return intents[0].tool if intents else ""

    probe = Engine(cfg, DryRunBackend())
    woke, rest = probe.split_wake(text)
    probe.shutdown()
    if woke and tool_of(rest) == wanted:
        return "ok", ""
    words = text.strip().split()
    first = "".join(ch for ch in words[0].lower() if ch.isalpha()) if words else ""
    if not woke and len(words) > 1 and len(first) >= 4 and tool_of(" ".join(words[1:])) == wanted:
        return "learned", first
    return ("no-command" if woke else "no-name"), ""


class Trial:
    """Runs the "say this" test: listens on a MicFeed and reports through `emit(dict)`."""

    def __init__(self, cfg, mic: MicFeed, emit, recognizer=None) -> None:
        self.cfg, self.mic, self.emit = cfg, mic, emit
        self.recognizer = recognizer
        self.step = 0
        self.misses = 0
        self._run = 0                     # bumped on every start/stop so stale threads exit

    def prompt(self) -> str:
        return TRIAL[self.step][0].format(name=self.cfg.name)

    def start(self) -> None:
        self._run += 1
        self.step, self.misses = 0, 0
        threading.Thread(target=self._work, args=(self._run,), daemon=True).start()

    def stop(self) -> None:
        self._run += 1
        self.mic.on_audio = None

    def _work(self, run: int) -> None:
        try:
            from .stt import Recognizer, Segmenter
            if self.recognizer is None:
                self.recognizer = Recognizer(models.stt_name(self.cfg), self.cfg.stt_threads)
            segmenter = Segmenter(self.cfg.end_of_speech_silence)
        except Exception as e:
            log.exception("could not load speech recognition")
            self.emit({"event": "trial", "status": "error", "hint": f"Speech recognition could not start: {e}"})
            return
        if run != self._run:
            return
        if not self.mic.is_open:
            self.mic.open(self.cfg.input_device)
        audio: queue.Queue = queue.Queue()
        self.mic.on_audio = audio.put
        self.emit({"event": "trial", "status": "ready", "prompt": self.prompt(), "step": self.step})
        while run == self._run:
            try:
                chunk = audio.get(timeout=0.3)
            except queue.Empty:
                continue
            for utterance in segmenter.feed(chunk):
                try:
                    text = self.recognizer.transcribe(utterance)
                except Exception:
                    log.exception("transcription failed")
                    continue
                if text and run == self._run:
                    self._heard(text, utterance)

    def _heard(self, text: str, audio=None) -> None:
        if self.step >= len(TRIAL):
            return
        verdict, word = judge(self.cfg, text, TRIAL[self.step][1])
        if verdict in ("ok", "learned"):
            hint = "Understood."
            if audio is not None:                   # each good phrase also teaches Jarvis the owner's voice
                try:
                    from . import voice
                    gate = voice.gate(self.cfg)
                    if gate is not None:
                        gate.enroll(audio, "setup")
                except Exception:
                    log.debug("could not learn the voice from the trial", exc_info=True)
            if verdict == "learned":
                if word not in self.cfg.wake_words:
                    self.cfg.wake_words.append(word)
                    config.set_value("assistant", "wake_words", self.cfg.wake_words)
                hint = (f"Understood. Your “{self.cfg.name}” sounds like “{word}” to the "
                        "recogniser, so it will answer to that too.")
            self.step += 1
            self.misses = 0
            if self.step >= len(TRIAL):
                self.emit({"event": "trial", "status": "done", "text": text, "hint": hint, "good": True})
            else:
                self.emit({"event": "trial", "status": "next", "text": text, "hint": hint, "good": True,
                           "prompt": self.prompt(), "step": self.step})
            return
        self.misses += 1
        hint = "Start with the name, then the command, without a long pause." if verdict == "no-name" else \
            "The name was clear, the command was not. Try again a little slower."
        if self.misses >= 3:
            hint += " If this keeps happening, go back and check the microphone, or skip and choose " \
                    "“Best with accents” under Settings, Hearing."
        self.emit({"event": "trial", "status": "miss", "text": text, "hint": hint, "good": False})

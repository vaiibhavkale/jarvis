"""First-run setup wizard and the Settings window.

Wizard pages: welcome -> download speech models -> choose and check the microphone ->
voice trial ("say this") -> finish. It can be reopened any time from the tray menu.
"""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import config, models
from .config import FROZEN

log = logging.getLogger("jarvis.onboarding")

FONT = "Segoe UI"
INK, MUTED, ACCENT, GOOD, BAD, PAPER, LINE = "#14181f", "#5d6675", "#0b6bcb", "#1a7f4b", "#b3261e", "#ffffff", "#e3e6ea"
W, H = 660, 540


# ------------------------------------------------------------------ helpers
def _style(root) -> None:
    """Windows 11 look when the Sun Valley theme is installed; plain white otherwise."""
    themed = False
    try:
        import sv_ttk
        sv_ttk.set_theme("light")
        themed = True
    except Exception:
        log.info("sv_ttk theme not available; using the default look")
    style = ttk.Style(root)
    if not themed:
        root.configure(bg=PAPER)
        for name in ("TFrame", "TLabel", "TCheckbutton", "TRadiobutton", "TLabelframe", "TLabelframe.Label"):
            style.configure(name, background=PAPER)
    style.configure("TLabel", foreground=INK, font=(FONT, 10))
    style.configure("Muted.TLabel", foreground=MUTED, font=(FONT, 9))
    style.configure("H1.TLabel", font=(FONT + " Semibold", 18))
    style.configure("H2.TLabel", font=(FONT + " Semibold", 11))
    style.configure("Say.TLabel", font=(FONT + " Semibold", 16), foreground=ACCENT)
    style.configure("TButton", font=(FONT, 10), padding=(14, 6))
    style.configure("TCheckbutton", font=(FONT, 10))


def _center(win, w: int, h: int) -> None:
    win.update_idletasks()
    x = (win.winfo_screenwidth() - w) // 2
    y = max(20, (win.winfo_screenheight() - h) // 2 - 30)
    win.geometry(f"{w}x{h}+{x}+{y}")


from .desktop import MicFeed, get_autostart, input_devices, set_autostart  # noqa: E402,F401


# ------------------------------------------------------------------- wizard
TRIAL = [("Jarvis, what time is it", "tell_time"),
         ("Jarvis, open Notepad", "open"),
         ("Jarvis, volume up", "volume")]


class Wizard:
    """Run with `Wizard(cfg).run()`; returns True if the user finished (or everything was already set up)."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.finished = False
        self.recognizer = None           # handed to the app afterwards so the model loads only once
        self.events: queue.Queue = queue.Queue()
        self.mic = MicFeed()
        self.page = 0
        self.trial_step = 0
        self.misses = 0
        self._downloading = False
        self._trial_ready = False

        self.root = root = tk.Tk()
        root.title(f"{cfg.name} setup")
        root.resizable(False, False)
        _style(root)
        _center(root, W, H)
        root.protocol("WM_DELETE_WINDOW", self._close)

        self.body = ttk.Frame(root, padding=(36, 28, 36, 8))
        self.body.pack(fill="both", expand=True)
        tk.Frame(root, bg=LINE, height=1).pack(fill="x")
        nav = ttk.Frame(root, padding=(36, 12))
        nav.pack(fill="x")
        self.steps = ttk.Label(nav, text="", style="Muted.TLabel")
        self.steps.pack(side="left")
        self.next_btn = ttk.Button(nav, text="Continue", command=self._next)
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="Back", command=self._back)
        self.back_btn.pack(side="right", padx=(0, 8))

        self.pages = [self._welcome, self._download, self._microphone, self._trial, self._finish]
        self._show(0)
        root.after(80, self._tick)

    def run(self) -> bool:
        self.root.mainloop()
        return self.finished

    # --------------------------------------------------------------- frame
    def _clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def _show(self, index: int) -> None:
        self.page = index
        self.mic.on_audio = None
        if index not in (2, 3):
            self.mic.close()
        self._clear()
        self.steps.configure(text=f"Step {index + 1} of {len(self.pages)}")
        self.back_btn.configure(state="normal" if index > 0 else "disabled")
        self.next_btn.configure(text="Continue", state="normal")
        self.pages[index]()

    def _next(self) -> None:
        if self.page == len(self.pages) - 1:
            self._complete()
        else:
            self._show(self.page + 1)

    def _back(self) -> None:
        if self.page > 0 and not self._downloading:
            self._show(self.page - 1)

    def _close(self) -> None:
        if self._downloading and not messagebox.askyesno(
                "Setup", "Speech models are still downloading. Close setup anyway?", parent=self.root):
            return
        self.mic.close()
        self.root.destroy()

    def _complete(self) -> None:
        set_autostart(bool(self.autostart.get()))
        config.write_state(onboarded=True)
        self.finished = True
        self.mic.close()
        self.root.destroy()

    def _h1(self, text: str, sub: str = "") -> None:
        ttk.Label(self.body, text=text, style="H1.TLabel").pack(anchor="w")
        if sub:
            ttk.Label(self.body, text=sub, style="Muted.TLabel", wraplength=W - 80, justify="left").pack(
                anchor="w", pady=(6, 18))

    # ------------------------------------------------------------- 1 welcome
    def _welcome(self) -> None:
        self._h1(f"Meet {self.cfg.name}",
                 "A voice assistant that controls this computer: opens apps and sites, switches windows, "
                 "types for you, clicks what you name, and reads the screen.")
        for title, text in [
            ("Private by design", "Your voice is recognised on this computer. No audio is recorded or sent anywhere."),
            ("Works offline", "After a one-time download of the speech models, no internet is needed."),
            ("You stay in control", "It only acts after its name, asks before shutting down or restarting, "
                                    "and never sends a message until you say “send it”."),
        ]:
            ttk.Label(self.body, text=title, style="H2.TLabel").pack(anchor="w", pady=(10, 0))
            ttk.Label(self.body, text=text, wraplength=W - 80, justify="left").pack(anchor="w")
        ttk.Label(self.body, text="Setup takes about three minutes plus the download.", style="Muted.TLabel").pack(
            anchor="w", pady=(22, 0))
        self.next_btn.configure(text="Get started")

    # ------------------------------------------------------------ 2 download
    def _download(self) -> None:
        self.wanted = models.needed(self.cfg)
        todo = models.missing(self.wanted)
        total_mb = sum(models.MANIFEST[n][2] for n in todo)
        self._h1("Speech models",
                 f"{self.cfg.name} needs three small AI models to hear and speak. They are downloaded once "
                 f"and stored on this computer.")
        self.rows = {}
        for name in self.wanted:
            row = ttk.Frame(self.body)
            row.pack(fill="x", pady=5)
            ttk.Label(row, text=models.LABELS.get(name, name), width=34).pack(side="left")
            status = ttk.Label(row, text="Ready" if name not in todo else f"{models.MANIFEST[name][2]} MB",
                               style="Muted.TLabel", width=22, anchor="e")
            status.pack(side="right")
            self.rows[name] = status
        self.bar = ttk.Progressbar(self.body, maximum=100, length=W - 80)
        self.bar.pack(fill="x", pady=(18, 6))
        self.dl_status = ttk.Label(self.body, text="", style="Muted.TLabel", wraplength=W - 80, justify="left")
        self.dl_status.pack(anchor="w")
        if not todo:
            self.bar.configure(value=100)
            self.dl_status.configure(text="Everything is already downloaded.")
            return
        self.dl_status.configure(text=f"{total_mb} MB to download. Keep this window open.")
        self.next_btn.configure(state="disabled")
        self.dl_button = ttk.Button(self.body, text=f"Download {total_mb} MB", command=self._start_download)
        self.dl_button.pack(anchor="w", pady=(14, 0))

    def _start_download(self) -> None:
        self.dl_button.configure(state="disabled")
        self.back_btn.configure(state="disabled")
        self._downloading = True
        sizes = {n: models.MANIFEST[n][2] * 1048576 for n in models.missing(self.wanted)}
        grand, finished = sum(sizes.values()) or 1, {"bytes": 0, "name": ""}

        def progress(name, done, total):
            if finished["name"] != name:                       # previous file completed
                finished["bytes"] += sizes.get(finished["name"], 0)
                finished["name"] = name
            if done < 0:
                self.events.put(("dl", name, None, "Unpacking ..."))
            else:
                overall = min(99.0, (finished["bytes"] + done) * 100 / grand)
                self.events.put(("dl", name, overall, f"{done >> 20} of {max(total, done) >> 20} MB"))

        def work():
            try:
                models.ensure(self.wanted, progress)
                self.events.put(("dl-done", None))
            except Exception as e:
                log.exception("model download failed")
                self.events.put(("dl-done", str(e)))

        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------- 3 microphone
    def _microphone(self) -> None:
        self._h1("Microphone", "Choose the microphone you will talk into, then say a few words. "
                               "The bar should reach the green zone when you speak normally.")
        self.devices = input_devices()
        labels = [d[0] for d in self.devices]
        current = next((i for i, d in enumerate(self.devices) if d[1] == self.cfg.input_device), 0)
        self.device_box = ttk.Combobox(self.body, values=labels, state="readonly", width=60)
        self.device_box.current(current)
        self.device_box.pack(anchor="w")
        self.device_box.bind("<<ComboboxSelected>>", lambda e: self._pick_device())
        self.meter = tk.Canvas(self.body, width=W - 80, height=26, bg="#f1f3f5", highlightthickness=0)
        self.meter.pack(anchor="w", pady=(22, 6))
        self.meter.create_rectangle((W - 80) * 0.25, 0, (W - 80) * 0.9, 26, fill="#e3f4ea", outline="")
        self.meter_bar = self.meter.create_rectangle(0, 0, 0, 26, fill=ACCENT, outline="")
        self.mic_hint = ttk.Label(self.body, text="", style="Muted.TLabel", wraplength=W - 80, justify="left")
        self.mic_hint.pack(anchor="w")
        ttk.Label(self.body, text="Tip: a headset works best. With laptop speakers, keep the volume moderate so "
                                  f"{self.cfg.name} does not hear itself.", style="Muted.TLabel",
                  wraplength=W - 80, justify="left").pack(anchor="w", pady=(24, 0))
        self.peak_seen = 0.0
        self._pick_device()

    def _pick_device(self) -> None:
        value = self.devices[self.device_box.current()][1]
        self.cfg.input_device = value
        config.set_value("audio", "input_device", value)
        self.peak_seen = 0.0
        self.mic.open(value)

    # --------------------------------------------------------------- 4 trial
    def _trial(self) -> None:
        self._h1("Try it", "Say each line out loud, the way you normally speak. Nothing will actually be "
                           "opened during this test.")
        ttk.Label(self.body, text="Say:", style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        self.say = ttk.Label(self.body, text="", style="Say.TLabel")
        self.say.pack(anchor="w", pady=(2, 14))
        self.heard = ttk.Label(self.body, text="Loading speech recognition ...", wraplength=W - 80, justify="left")
        self.heard.pack(anchor="w")
        self.verdict = ttk.Label(self.body, text="", wraplength=W - 80, justify="left")
        self.verdict.pack(anchor="w", pady=(6, 0))
        self.ticks = ttk.Label(self.body, text="", style="Muted.TLabel")
        self.ticks.pack(anchor="w", pady=(18, 0))
        self.trial_step, self.misses = 0, 0
        self.next_btn.configure(text="Skip")
        if self.mic._stream is None:
            self.mic.open(self.cfg.input_device)
        threading.Thread(target=self._trial_worker, daemon=True).start()

    def _trial_worker(self) -> None:
        """Loads the recogniser, then turns microphone audio into transcripts for the UI thread."""
        try:
            from .stt import Recognizer, Segmenter
            if self.recognizer is None:
                self.recognizer = Recognizer(models.stt_name(self.cfg), self.cfg.stt_threads)
            segmenter = Segmenter(self.cfg.end_of_speech_silence)
        except Exception as e:
            log.exception("could not load speech recognition")
            self.events.put(("trial-error", str(e)))
            return
        audio: queue.Queue = queue.Queue()
        put = audio.put
        self.mic.on_audio = put
        self.events.put(("trial-ready",))
        while self.page == 3 and self.mic.on_audio is put:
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
                if text:
                    self.events.put(("heard", text))

    def _trial_prompt(self) -> None:
        if self.trial_step >= len(TRIAL):
            self.say.configure(text="All three understood.")
            self.heard.configure(text="")
            self.verdict.configure(text=f"{self.cfg.name} hears you well.", foreground=GOOD)
            self.next_btn.configure(text="Continue")
            return
        self.say.configure(text=f"“{TRIAL[self.trial_step][0]}”")
        self.ticks.configure(text=f"{self.trial_step} of {len(TRIAL)} done")

    def _trial_heard(self, text: str) -> None:
        if self.trial_step >= len(TRIAL):
            return
        from .actions.backend import DryRunBackend
        from .engine import Engine
        from .nlu.parser import parse, rescue
        wanted = TRIAL[self.trial_step][1]
        probe = Engine(self.cfg, DryRunBackend())
        woke, rest = probe.split_wake(text)
        probe.shutdown()

        def tool_of(command: str) -> str:
            intents, _ = parse(command)
            if not intents and rescue(command):
                intents, _ = parse(rescue(command))
            return intents[0].tool if intents else ""

        self.heard.configure(text=f"I heard: “{text}”")
        if woke and tool_of(rest) == wanted:
            self.trial_step += 1
            self.misses = 0
            self.verdict.configure(text="Understood.", foreground=GOOD)
            self._trial_prompt()
            return
        # The command was right but the name was heard as something else: learn that spelling.
        words = text.strip().split()
        first = "".join(ch for ch in words[0].lower() if ch.isalpha()) if words else ""
        if not woke and len(words) > 1 and len(first) >= 4 and tool_of(" ".join(words[1:])) == wanted:
            if first not in self.cfg.wake_words:
                self.cfg.wake_words.append(first)
                config.set_value("assistant", "wake_words", self.cfg.wake_words)
            self.trial_step += 1
            self.misses = 0
            self.verdict.configure(
                text=f"Understood. Your “{self.cfg.name}” sounds like “{first}” to the "
                     f"recogniser, so I will answer to that too.", foreground=GOOD)
            self._trial_prompt()
            return
        self.misses += 1
        hint = "Start with the name, then the command, without a long pause." if not woke else \
            "The name was clear, the command was not. Try again a little slower."
        if self.misses >= 3:
            hint += " If this keeps happening, go back and check the microphone level, or press Skip and " \
                    "switch speech recognition to Whisper in Settings."
        self.verdict.configure(text=hint, foreground=BAD)

    # -------------------------------------------------------------- 5 finish
    def _finish(self) -> None:
        self._h1("You're set", f"{self.cfg.name} lives in the small bar at the bottom of the screen and in the "
                               f"system tray. Right-click either one for settings.")
        for line in [
            f"“{self.cfg.name}, open Chrome and Notepad”",
            f"“{self.cfg.name}, open Rahul's chat in WhatsApp”",
            f"“{self.cfg.name}, search this in Chrome”  (with text selected)",
            f"“{self.cfg.name}, click Save”   “read this”   “type hello”   “send it”",
            f"“{self.cfg.name}, what can you do”",
        ]:
            ttk.Label(self.body, text=line).pack(anchor="w", pady=2)
        ttk.Label(self.body, text="After a command it keeps listening for a few seconds, so follow-ups need no name. "
                                  "Ctrl+Alt+J mutes the microphone.", style="Muted.TLabel", wraplength=W - 80,
                  justify="left").pack(anchor="w", pady=(16, 10))
        self.autostart = tk.IntVar(value=1 if (get_autostart() or FROZEN) else 0)
        ttk.Checkbutton(self.body, text=f"Start {self.cfg.name} when Windows starts", variable=self.autostart).pack(
            anchor="w")
        self.next_btn.configure(text=f"Start {self.cfg.name}")

    # ----------------------------------------------------------------- loop
    def _tick(self) -> None:
        try:
            while True:
                e = self.events.get_nowait()
                kind = e[0]
                if kind == "dl" and self.page == 1:
                    _, name, overall, text = e
                    if overall is not None:
                        self.bar.configure(value=overall)
                    if name in self.rows:
                        self.rows[name].configure(text=text)
                    for other in self.wanted:
                        if other != name and not models.missing([other]) and other in self.rows:
                            self.rows[other].configure(text="Ready")
                elif kind == "dl-done":
                    self._downloading = False
                    if self.page == 1:
                        self.back_btn.configure(state="normal")
                        if e[1]:
                            self.dl_status.configure(
                                text=f"Download failed: {e[1]}. Check the internet connection and try again.",
                                foreground=BAD)
                            self.dl_button.configure(state="normal", text="Try again")
                        else:
                            self.bar.configure(value=100)
                            for name in self.wanted:
                                self.rows[name].configure(text="Ready")
                            self.dl_status.configure(text="All models are ready.", foreground=GOOD)
                            self.next_btn.configure(state="normal")
                elif kind == "trial-ready" and self.page == 3:
                    self.heard.configure(text="Listening ...")
                    self._trial_prompt()
                elif kind == "trial-error" and self.page == 3:
                    self.heard.configure(text=f"Speech recognition could not start: {e[1]}", foreground=BAD)
                elif kind == "heard" and self.page == 3:
                    self._trial_heard(e[1])
        except queue.Empty:
            pass
        if self.page == 2 and hasattr(self, "meter"):
            try:
                level = min(1.0, self.mic.level * 1.6)
                self.peak_seen = max(self.peak_seen, self.mic.level)
                self.meter.coords(self.meter_bar, 0, 0, (W - 80) * level, 26)
                if self.mic.error:
                    self.mic_hint.configure(text=f"This microphone could not be opened: {self.mic.error}",
                                            foreground=BAD)
                elif self.peak_seen < 0.03:
                    self.mic_hint.configure(text="Say something. If the bar barely moves, pick another microphone "
                                                 "or raise its level in Windows sound settings.", foreground=MUTED)
                elif self.peak_seen > 0.98:
                    self.mic_hint.configure(text="Too loud: the signal is clipping. Lower the microphone level in "
                                                 "Windows sound settings.", foreground=BAD)
                else:
                    self.mic_hint.configure(text="That level works.", foreground=GOOD)
            except tk.TclError:
                pass
        self.root.after(80, self._tick)


# ----------------------------------------------------------------- settings
class Settings:
    """A small settings window. Changes are written to config.toml and apply after a restart."""

    def __init__(self, parent, cfg, on_restart, on_rerun_setup, embed: bool = False) -> None:
        self.cfg, self.on_restart = cfg, on_restart
        if embed:                                   # a tab inside the main window
            self.win = win = None
            body = ttk.Frame(parent, padding=(22, 10))
        else:
            self.win = win = tk.Toplevel(parent)
            win.title(f"{cfg.name} settings")
            win.resizable(False, False)
            win.attributes("-topmost", True)
            _center(win, 560, 620)
            body = ttk.Frame(win, padding=(28, 22))
        body.pack(fill="both", expand=True)

        def section(title: str) -> None:
            ttk.Label(body, text=title, style="H2.TLabel").pack(anchor="w", pady=(12, 4))

        def row(label: str, widget_factory):
            line = ttk.Frame(body)
            line.pack(fill="x", pady=3)
            ttk.Label(line, text=label, width=32).pack(side="left")
            widget = widget_factory(line)
            widget.pack(side="left", fill="x", expand=True)
            return widget

        section("Listening")
        self.name = tk.StringVar(value=cfg.name)
        row("Name it answers to", lambda p: ttk.Entry(p, textvariable=self.name))
        self.devices = input_devices()
        self.device = row("Microphone", lambda p: ttk.Combobox(p, values=[d[0] for d in self.devices],
                                                               state="readonly"))
        self.device.current(next((i for i, d in enumerate(self.devices) if d[1] == cfg.input_device), 0))
        self.stt_options = [("Parakeet - fast and accurate", "parakeet"),
                            ("Whisper - slower, better with strong accents", "whisper"),
                            ("Moonshine - smallest, least accurate", "moonshine")]
        self.stt = row("Speech recognition", lambda p: ttk.Combobox(p, values=[o[0] for o in self.stt_options],
                                                                    state="readonly"))
        self.stt.current(next((i for i, o in enumerate(self.stt_options) if o[1] == cfg.stt_model), 0))
        self.follow = tk.StringVar(value=str(int(cfg.follow_up_seconds)))
        row("Keep listening after a command (s)", lambda p: ttk.Spinbox(p, from_=0, to=30, textvariable=self.follow,
                                                                        width=6))
        self.require_wake = tk.IntVar(value=int(cfg.require_wake_word))
        ttk.Checkbutton(body, text="Only act after hearing the name", variable=self.require_wake).pack(anchor="w")

        section("Speaking")
        self.tts_on = tk.IntVar(value=int(cfg.tts_enabled))
        ttk.Checkbutton(body, text="Speak replies", variable=self.tts_on).pack(anchor="w")
        self.confirmations = tk.IntVar(value=int(cfg.speak_confirmations))
        ttk.Checkbutton(body, text="Say what it is doing (“Opening Chrome”)",
                        variable=self.confirmations).pack(anchor="w")
        self.voice_options = [("Piper - instant, British male", "piper"),
                              ("Kokoro - more natural, slower to start", "kokoro")]
        self.voice = row("Voice", lambda p: ttk.Combobox(p, values=[o[0] for o in self.voice_options],
                                                         state="readonly"))
        self.voice.current(next((i for i, o in enumerate(self.voice_options) if o[1] == cfg.tts_engine), 0))

        section("Behaviour")
        self.confirm = tk.IntVar(value=int(cfg.confirm_sensitive))
        ttk.Checkbutton(body, text="Ask before shutting down or restarting", variable=self.confirm).pack(anchor="w")
        self.llm = tk.IntVar(value=int(cfg.llm_enabled))
        ttk.Checkbutton(body, text="Use a local LLM server for loosely worded requests, if one is running",
                        variable=self.llm).pack(anchor="w")
        self.autostart = tk.IntVar(value=int(get_autostart()))
        ttk.Checkbutton(body, text="Start when Windows starts", variable=self.autostart).pack(anchor="w")

        ttk.Label(body, text="A newly chosen speech model or voice is downloaded the next time it starts.",
                  style="Muted.TLabel", wraplength=500, justify="left").pack(anchor="w", pady=(14, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", side="bottom", pady=(16, 0))
        ttk.Button(buttons, text="Save and restart", command=self._save).pack(side="right")
        if win is not None:
            ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=(0, 8))
        ttk.Button(buttons, text="Run setup again", command=on_rerun_setup).pack(side="left")

    def _save(self) -> None:
        name = self.name.get().strip() or "Jarvis"
        try:
            follow = max(0, min(30, int(float(self.follow.get()))))
        except ValueError:
            follow = 8
        config.set_value("assistant", "name", name)
        config.set_value("assistant", "require_wake_word", bool(self.require_wake.get()))
        config.set_value("assistant", "follow_up_seconds", follow)
        config.set_value("assistant", "speak_confirmations", bool(self.confirmations.get()))
        config.set_value("audio", "input_device", self.devices[self.device.current()][1])
        config.set_value("stt", "model", self.stt_options[self.stt.current()][1])
        config.set_value("tts", "enabled", bool(self.tts_on.get()))
        config.set_value("tts", "engine", self.voice_options[self.voice.current()][1])
        config.set_value("safety", "confirm_sensitive", bool(self.confirm.get()))
        config.set_value("llm", "enabled", bool(self.llm.get()))
        if name.lower() not in self.cfg.wake_words:
            config.set_value("assistant", "wake_words", [name.lower()] + self.cfg.wake_words)
        set_autostart(bool(self.autostart.get()))
        if self.win is not None:
            self.win.destroy()
        self.on_restart()

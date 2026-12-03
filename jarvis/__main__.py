"""Entry point.

    Jarvis.exe / python -m jarvis      normal start: overlay, tray icon, microphone
      --setup        show the setup wizard again
      --text         type commands instead of speaking
      --dry-run      understand and answer, but do not touch the computer
      --mic-test     only print what the microphone hears
      --wav FILE...  run recorded audio through the pipeline
"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import threading
import time

from . import __version__, config, models
from .config import FROZEN, LOGS_DIR, ROOT, input_device, load, output_device
from .events import Bus

log = logging.getLogger("jarvis")


def _setup_logging(verbose: bool) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(LOGS_DIR / "jarvis.log", encoding="utf-8")]
    if verbose and sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _console(bus: Bus) -> None:
    def show(e):
        kind = e["event"]
        if kind == "heard":
            print(("  you: " if e["accepted"] else "  (ignored) ") + e["text"], flush=True)
        elif kind == "reply":
            print("  jarvis: " + e["text"], flush=True)
        elif kind == "action":
            print(f"  -> {e['tool']} {e['args']} [{'ok' if e['ok'] else 'FAILED'}]", flush=True)
        elif kind == "status":
            print("  " + e["text"], flush=True)
    if sys.stdout is not None:           # no console in the installed, windowed build
        bus.on("*", show)


def _already_running() -> bool:
    """True if another Jarvis owns the microphone. Waits a few seconds first, to allow a restart."""
    if sys.platform != "win32":
        return False
    import ctypes
    kernel32 = ctypes.windll.kernel32
    for _ in range(16):
        handle = kernel32.CreateMutexW(None, False, "Local\\JarvisAssistantSingleInstance")
        if kernel32.GetLastError() != 183:      # ERROR_ALREADY_EXISTS
            _already_running.handle = handle    # keep it for the life of the process
            return False
        kernel32.CloseHandle(handle)
        time.sleep(0.5)
    return True


def _message_box(text: str, title: str = "Jarvis") -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
    else:
        print(text)


def _relaunch(extra: list[str] | None = None) -> None:
    args = [a for a in sys.argv[1:] if a not in ("--setup", "--background")] + (extra or [])
    command = [sys.executable, *args] if FROZEN else [sys.executable, "-m", "jarvis", *args]
    subprocess.Popen(command, cwd=None if FROZEN else str(ROOT))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jarvis", description="Local hands-free voice assistant")
    ap.add_argument("--setup", action="store_true", help="show the setup wizard again")
    ap.add_argument("--background", action="store_true",
                    help="start without opening the app window (used when starting with Windows)")
    ap.add_argument("--dry-run", action="store_true", help="understand commands but do not act on the computer")
    ap.add_argument("--text", action="store_true", help="type commands instead of speaking (no microphone)")
    ap.add_argument("--wav", nargs="+", metavar="FILE", help="run recorded 16 kHz WAV files through the pipeline")
    ap.add_argument("--no-ui", action="store_true", help="no setup wizard, overlay or tray icon")
    ap.add_argument("--no-tts", action="store_true", help="do not speak")
    ap.add_argument("--mic-test", action="store_true",
                    help="only show what the microphone hears and how loud it is; no actions")
    ap.add_argument("--brain-test", action="store_true",
                    help="test the connection to the AI model and write the result to logs/brain-test.json")
    ap.add_argument("--list-devices", action="store_true", help="list microphones and speakers, then exit")
    ap.add_argument("--download-models", action="store_true", help="download speech models, then exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=f"jarvis {__version__}")
    args = ap.parse_args(argv)

    config.ensure_data_dir()
    config.migrate()
    _setup_logging(args.verbose)
    cfg = load()
    if args.no_tts or args.mic_test:
        cfg.tts_enabled = False

    if args.brain_test:
        if not cfg.openai_key:
            print("No OpenAI key saved. Add it under Settings, Intelligence (or in secrets.json).")
            return 1
        from .brainprobe import run as probe
        print("Testing the AI model connection ...")
        probe(cfg)
        print("Testing live voice services ...")
        from .liveprobe import run as live_probe
        live_probe(cfg)
        return 0
    if args.list_devices:
        from .audio import list_devices
        print(list_devices())
        return 0
    if args.download_models:
        models.ensure(models.needed(cfg))
        print("Models ready.")
        return 0

    live = not (args.text or args.wav or args.mic_test)
    use_ui = live and not args.no_ui
    if live and _already_running():
        if use_ui:                                   # opened again: bring the running one's window up
            from .desktop import request_show
            request_show()
        else:
            _message_box("Jarvis is already running. Look for its icon in the system tray.")
        return 0

    bus = Bus()
    _console(bus)

    # ---- what Jarvis acts on
    if args.dry_run or sys.platform != "win32":
        from .actions.backend import DryRunBackend
        backend = DryRunBackend()
        if not args.dry_run:
            print("Not on Windows: running in dry-run mode (actions are logged, not performed).")
    else:
        try:
            from .actions.backend_windows import WindowsBackend
            backend = WindowsBackend()
        except ImportError as e:
            _message_box(f"A required component is missing ({e}). Reinstall Jarvis, or run setup.bat again.")
            return 1

    # ---- first run: guided setup (download, microphone, voice trial)
    # The web interface has its own setup screens; the wizard below is the fallback.
    web_ok = False
    if use_ui:
        from . import webui
        web_ok = webui.available()
    if args.setup:
        config.write_state(onboarded=False)
    recognizer = None
    if use_ui and not web_ok and (args.setup or not config.read_state().get("onboarded") or models.missing(models.needed(cfg))):
        try:
            from .onboarding import Wizard
            wizard = Wizard(cfg)
            finished = wizard.run()
            recognizer = wizard.recognizer
            if not finished and (models.missing(models.needed(cfg)) or not config.read_state().get("onboarded")):
                return 0                              # setup was closed before it was complete
            cfg = load()
        except Exception:
            log.exception("setup wizard failed; continuing without it")

    try:
        if not web_ok:                   # the web interface downloads these itself, with a progress screen
            models.ensure(models.needed(cfg, speech_in=not args.text))
    except Exception as e:
        _message_box(f"Could not download the speech models: {e}\nCheck the internet connection and start Jarvis again.")
        return 1

    from .engine import Engine
    from .nlu.router import Router
    from .brain import Brain
    memory = None
    if cfg.memory_enabled:
        try:
            from .memory import Memory
            memory = Memory(config.DATA_DIR / "memory.db")
        except Exception:
            log.exception("long-term memory unavailable")
    engine = Engine(cfg, backend, bus, speaker=None, router=Router(cfg), brain=Brain(cfg), memory=memory)

    def make_speaker(playback: bool = True):
        if not cfg.tts_enabled:
            return None
        from .tts import Speaker
        speaker = Speaker(cfg.tts_engine, cfg.tts_voice, cfg.tts_speed, cfg.tts_threads,
                          device=output_device(cfg), playback=playback, on_state=engine.on_speaking)
        engine.speaker = speaker
        return speaker

    def index_apps():
        from .actions.tools import app_index
        try:
            bus.emit("status", text=f"Indexed {len(app_index(engine.ctx))} apps.")
        except Exception:
            log.exception("app index failed")
        if engine.brain.available():
            bus.emit("status", text="AI model connected.")
        elif engine.router.available(force=True):
            bus.emit("status", text=f"Local LLM connected: {engine.router.model}")
        else:
            log.info("no AI model configured: built-in commands only")

    # ---- typed commands
    if args.text:
        speaker = make_speaker()
        threading.Thread(target=index_apps, daemon=True).start()
        print(f"{cfg.name} text mode. Type a command (no wake word needed). Ctrl+C to quit.")
        try:
            while True:
                line = input("> ").strip()
                if line in ("quit", "exit"):
                    break
                if line:
                    engine.wake()
                    engine._expecting = True          # typed commands are always meant for Jarvis
                    fut = engine.hear(line)
                    if fut:
                        fut.result()
                    if speaker:
                        speaker.wait()
        except (EOFError, KeyboardInterrupt):
            pass
        return 0

    from .stt import SAMPLE_RATE, Recognizer, Segmenter

    # ---- recorded audio (tests, benchmarks)
    if args.wav:
        import numpy as np
        import soundfile as sf
        speaker = make_speaker(playback=False)
        index_apps()
        recognizer = Recognizer(models.stt_name(cfg), cfg.stt_threads)
        for path in args.wav:
            samples, sr = sf.read(path, dtype="float32", always_2d=True)
            samples = samples[:, 0]
            if sr != SAMPLE_RATE:
                idx = np.linspace(0, len(samples) - 1, int(len(samples) * SAMPLE_RATE / sr))
                samples = np.interp(idx, np.arange(len(samples)), samples).astype(np.float32)
            seg = Segmenter(cfg.end_of_speech_silence)
            utterances = seg.feed(np.concatenate([samples, np.zeros(SAMPLE_RATE, np.float32)])) + seg.flush()
            for u in utterances:
                t0 = time.perf_counter()
                text = recognizer.transcribe(u)
                print(f"  [{len(u) / SAMPLE_RATE:.1f}s audio, transcribed in {time.perf_counter() - t0:.2f}s]")
                fut = engine.hear(text)
                if fut:
                    fut.result()
        if speaker:
            speaker.wait()
        return 0

    from .audio import Microphone

    # ---- microphone check
    if args.mic_test:
        import numpy as np
        recognizer = Recognizer(models.stt_name(cfg), cfg.stt_threads)

        def show(samples, started_at=None):
            peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
            level = "too quiet - raise the mic level in Windows sound settings" if peak < 0.03 else \
                    "clipping - lower the mic level" if peak > 0.98 else "ok"
            t0 = time.perf_counter()
            text = recognizer.transcribe(samples)
            print(f"  [{len(samples) / SAMPLE_RATE:.1f}s, level {peak:.2f} ({level}), "
                  f"{time.perf_counter() - t0:.2f}s]  {text!r}", flush=True)

        test_mic = Microphone(show, cfg.end_of_speech_silence, input_device(cfg))
        test_mic.start()
        print(f"Microphone test ({models.stt_name(cfg)}). Say a few commands; Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            test_mic.stop()
        return 0

    # ---- live: load the models in the background so the bar appears at once
    parts: dict = {"mic": None, "recognizer": recognizer}

    from .flow import FlowCapture
    flow = FlowCapture(backend, engine) if cfg.wispr_flow and sys.platform == "win32" and not args.dry_run else None

    from .voice_turns import VoiceTurns
    turns = VoiceTurns(engine, cfg.openai_key) if cfg.direct_voice and cfg.openai_key and not args.dry_run else None
    if turns:
        flow = None
    if flow:
        engine.listen_for_answer = flow.start_turn
    interruption = threading.Event()

    def on_utterance(samples, started_at):
        from .echo import trim_own_voice
        speaker = engine.speaker
        overlapped = False
        interrupted = interruption.is_set()
        interruption.clear()
        if speaker is not None and not interrupted:                     # cut Jarvis's own voice off the front of the phrase
            samples, overlapped = trim_own_voice(samples, started_at, speaker.quiet_since(), speaker.speaking)
        gate = parts.get("voice")
        if gate is not None and gate.enrolling:     # Settings, "Teach my voice": these phrases are lessons
            used = gate.enroll(samples)
            bus.emit("voice", **gate.status(), took=used)
            return
        if flow and flow.consume_wake_tail():
            return
        score = None
        if gate is not None:
            try:
                ok, score = gate.check(samples)
            except Exception:
                log.exception("voice check failed")
                ok = True
            if not ok:                              # someone else, the TV, or Jarvis's own voice
                log.info("ignored a phrase in another voice (match %.2f)", score)
                bus.emit("heard", text="(another voice, ignored)", accepted=False)
                return
        if flow and flow.end_phrase(lambda: parts["recognizer"].transcribe(samples)):
            return
        try:
            text = parts["recognizer"].transcribe(samples)
        except Exception:
            log.exception("transcription failed")
            return
        if text:
            if score is not None:
                log.info("heard %r (voice match %.2f)", text, score)
            if gate is not None and not gate.enrolled and engine.split_wake(text)[0]:
                try:
                    gate.learn_from_command(samples)    # learn the owner's voice from commands that use the name
                except Exception:
                    log.debug("could not learn from this phrase", exc_info=True)
            if flow and flow.take_wake(text, overlapped):
                return
            woke, rest = engine.split_wake(text)
            if turns and not engine.muted and (woke or interrupted or (
                    not overlapped and (engine.attentive or not cfg.require_wake_word))):
                if woke and not rest.strip(" .,!?"):
                    engine.hear(text, overlapped=overlapped)
                else:
                    engine.wake()
                    turns.capture(samples, text)
                return
            if interrupted and not engine.muted:
                engine.submit_text(text)
            else:
                engine.hear(text, overlapped=overlapped)

    def boot():
        try:
            import numpy as np
            bus.emit("status", text="Loading speech models ...")
            speaker = make_speaker()
            if speaker is not None:                 # stock lines are made ahead of time so they play instantly
                lines = engine.persona.wake_lines() + engine.persona.stock_lines() + ["Cancelled.", "Dictation off."]
                threading.Thread(target=speaker.prepare, args=(lines,), name="voice-cache", daemon=True).start()
            if parts["recognizer"] is None:
                parts["recognizer"] = Recognizer(models.stt_name(cfg), cfg.stt_threads)
            parts["recognizer"].transcribe(np.zeros(SAMPLE_RATE // 2, dtype="float32"))     # warm up
            def on_partial(text):
                speaker = engine.speaker
                overlapped = speaker is not None and speaker.spoke_within(0.5)
                if flow and overlapped and flow.take_wake(text, overlapped, partial=True):
                    return
                if ((turns or flow and not flow.active.is_set()) and not engine.muted and engine.attentive
                        and overlapped and speaker.spoken and len(text.split()) >= 2):
                    from rapidfuzz import fuzz
                    words = text.lower().strip(" .!?")
                    if all(fuzz.partial_ratio(words, line.lower()) < 72 for line in speaker.spoken[-3:]):
                        interruption.set()
                        engine._question_pending = False
                        speaker.stop()
                        return
                if not flow or not flow.active.is_set():
                    engine.partial(text, overlapped=overlapped)

            from . import voice
            parts["voice"] = voice.gate(cfg)
            clean = voice.denoiser(cfg)
            log.info("voice match: %s; noise removal: %s",
                     parts["voice"].status() if parts["voice"] else "off", "on" if clean else "off")
            mic = Microphone(on_utterance, cfg.end_of_speech_silence, input_device(cfg),
                             on_partial=on_partial if cfg.live_preview else None,
                             transcribe=parts["recognizer"].transcribe, clean=clean,
                             is_owner=parts["voice"].quick_ok if parts["voice"] else None)
            mic.start()
            parts["mic"] = mic
        except Exception as e:
            log.exception("start-up failed")
            bus.emit("status", text=f"Could not start listening: {e}")
            print(f"Could not start listening: {e}\nOpen Settings and choose another microphone.")
            return
        bus.emit("ready")
        bus.emit("state", state=engine.state)
        engine.say(engine.persona.online())
        print(f'{cfg.name} is listening. Say "{cfg.name}, open Chrome".  Ctrl+C to quit.')
        index_apps()

    def set_muted(muted: bool) -> None:
        if muted and flow:
            flow.cancelled.set()
        if parts["mic"] is not None:
            parts["mic"].muted = muted
        engine.set_muted(muted)

    def restart(overlay, rerun_setup: bool = False) -> None:
        if rerun_setup:
            config.write_state(onboarded=False)
        if parts["mic"] is not None:
            parts["mic"].stop()
        _relaunch()
        overlay.quit()

    class Runtime:                       # what the web interface needs from here
        pass
    runtime = Runtime()
    runtime.parts, runtime.boot, runtime.set_muted = parts, boot, set_muted
    runtime.level = lambda: parts["mic"].level if parts["mic"] is not None else 0.0

    def web_restart(rerun_setup: bool = False) -> None:
        if rerun_setup:
            config.write_state(onboarded=False)
        if parts["mic"] is not None:
            parts["mic"].stop()
        _relaunch()
    runtime.restart = web_restart

    if web_ok:
        try:
            webui.run_shell(cfg, engine, bus, runtime, start_hidden=args.background)
            if parts["mic"] is not None:
                parts["mic"].stop()
            engine.shutdown()
            return 0
        except Exception:
            log.exception("web interface failed; falling back to the basic interface")
            if models.missing(models.needed(cfg)):
                try:
                    models.ensure(models.needed(cfg))
                except Exception as e:
                    _message_box(f"Could not download the speech components: {e}")
                    return 1

    try:
        if use_ui:
            try:
                from .ui import run_ui
                run_ui(cfg, engine, bus, set_muted, restart,
                       on_ready=lambda app: threading.Thread(target=boot, daemon=True).start(),
                       start_hidden=args.background,
                       level_fn=lambda: parts["mic"].level if parts["mic"] is not None else 0.0)
            except KeyboardInterrupt:
                raise
            except Exception as e:      # the overlay is optional; keep listening without it
                log.exception("overlay failed")
                print(f"Overlay could not start ({e}); continuing in the console. Ctrl+C to quit.")
                if parts["mic"] is None:
                    boot()
                while True:
                    time.sleep(1)
        else:
            boot()
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        if parts["mic"] is not None:
            parts["mic"].stop()
        engine.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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
        if not cfg.local_brain and not cfg.brain_base and not cfg.openai_key:
            print("No OpenAI key saved. Add it under Settings, Intelligence (or in secrets.json).")
            return 1
        from .brainprobe import run as probe
        print("Testing the AI model connection ...")
        report = probe(cfg)
        if cfg.local_brain:
            return 0 if any(task["works"] for task in report["tasks"]) else 1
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
        if cfg.local_brain and engine.brain.available():
            threading.Thread(target=warm_models, name="warm-models", daemon=True).start()
        elif engine.brain.available():
            bus.emit("status", text="AI model connected.")
        elif engine.router.available(force=True):
            bus.emit("status", text=f"Local LLM connected: {engine.router.model}")
        else:
            log.info("no AI model configured: built-in commands only")

    def warm_models():
        """Load the conversation and task models onto the graphics card now, so the first answer is instant."""
        from . import ollama
        have = ollama.installed()
        if have is None:
            bus.emit("status", text="Ollama is not running. Open Ollama from the Start menu, then talk to me.")
            return
        wanted = [cfg.talk_model, cfg.agent_model, cfg.deep_model]
        missing = [m for m in wanted if m not in have and f"{m}:latest" not in have]
        if missing:
            bus.emit("status", text="Not installed in Ollama: " + ", ".join(missing) +
                     ". Run: ollama pull <name>, or pick another model in Settings.")
        ready = engine.brain.warm()
        for m in ollama.loaded():
            if m["size"] and m["vram"] < m["size"] * 0.98:
                share = 100 * (m["size"] - m["vram"]) // m["size"]
                log.warning("%s: %d%% of the model is in system memory, not on the graphics card", m["name"], share)
                bus.emit("status", text=f"{m['name']} does not fit on the graphics card ({share}% in system memory), "
                                        "so it will be slower. Lower the context in config.toml or close other GPU apps.")
        if ready:
            bus.emit("status", text="Local AI ready: " + " and ".join(ready) + ".")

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
    flow = FlowCapture(backend, engine) if cfg.wispr_flow and not cfg.local_brain and sys.platform == "win32" and not args.dry_run else None

    from .voice_turns import VoiceTurns
    turns = VoiceTurns(engine, cfg.openai_key) if cfg.direct_voice and cfg.openai_key and not args.dry_run else None
    local_turns = cfg.local_brain and cfg.direct_voice and not args.dry_run
    if turns:
        flow = None
    if flow:
        engine.listen_for_answer = flow.start_turn
    interruption = threading.Event()
    barge = {"at": 0.0}                           # when a "stop" was last heard over Jarvis (no voice print)

    def on_utterance(samples, started_at):
        from .echo import foreign_words, owner_part, trim_own_voice, urgent
        from .voice import ECHO_MAX
        speaker = engine.speaker
        overlapped = False
        interrupted = interruption.is_set()
        interruption.clear()
        jarvis_said = list(speaker.spoken[-3:]) if speaker is not None and getattr(speaker, "spoken", None) else []
        if speaker is not None and not interrupted:                     # cut Jarvis's own voice off the front of the phrase
            samples, overlapped = trim_own_voice(samples, started_at, speaker.quiet_since(), speaker.speaking)
        # Jarvis's voice is in this phrase: a voice match on the mix would fail even when the owner is
        # talking, so it is skipped and the owner is told apart by their words instead.
        mixed = interrupted or overlapped
        gate = parts.get("voice")
        if gate is not None and gate.enrolling:     # Settings, "Teach my voice": these phrases are lessons
            used = gate.enroll(samples)
            bus.emit("voice", **gate.status(), took=used)
            return
        if flow and flow.consume_wake_tail():
            return
        score = None
        if gate is not None and not mixed:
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
            if mixed and jarvis_said and not engine.muted:
                woke, _ = engine.split_wake(text)
                acoustic = gate is not None and gate.active
                owner = echo = None
                if interrupted:                         # already confirmed by the voice while it was spoken
                    yours = True
                elif acoustic:                          # the latest seconds must sound like the owner
                    yours, owner, echo = gate.talking_over(samples)
                    yours = yours and bool(woke or foreign_words(text, jarvis_said))
                else:                                   # no voice print: only a clear "stop" / "wait"
                    yours = urgent(text, jarvis_said)
                if yours:
                    mine = text if woke else owner_part(text, jarvis_said) or text
                    log.info("owner talked over Jarvis: %r (heard %r)", mine, text)
                    if not interrupted:
                        engine.interrupt()
                    engine.wake()
                    engine.submit_text(mine)
                    return
                if acoustic and owner is not None and owner < ECHO_MAX:
                    gate.learn_echo(samples)            # Jarvis's own voice through this room: remember it
                log.info("ignored Jarvis's own voice: %r (owner %s, echo %s)", text,
                         f"{owner:.2f}" if owner is not None else "-", f"{echo:.2f}" if echo is not None else "-")
                bus.emit("heard", text=text, accepted=False)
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

    def learn_own_voice(speaker, gate) -> None:
        """Give the voice check a first idea of Jarvis's own voice, from its ready-made stock phrases."""
        import numpy as np
        deadline = time.monotonic() + 60
        while len(getattr(speaker, "_cache", {})) < 4 and time.monotonic() < deadline:
            time.sleep(1.0)
        for samples, rate in list(speaker._cache.values())[:8]:
            try:
                if rate != SAMPLE_RATE:
                    idx = np.linspace(0, len(samples) - 1, int(len(samples) * SAMPLE_RATE / rate))
                    samples = np.interp(idx, np.arange(len(samples)), samples).astype(np.float32)
                gate.learn_echo(samples)
            except Exception:
                log.debug("could not learn Jarvis's own voice", exc_info=True)
        log.info("learned Jarvis's own voice: %s", "yes" if gate.echo_print is not None else "no")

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
                if ((cfg.local_brain or turns or flow and not flow.active.is_set()) and not engine.muted
                        and engine.attentive and overlapped and speaker.spoken and text.strip(" .!?,")):
                    from .echo import foreign_words, urgent
                    said = list(speaker.spoken[-3:])
                    gate = parts.get("voice")
                    # With a voice print, a preview only gets here while Jarvis talks if its sound matched the
                    # owner (see Microphone talking_over). Without one, only a clear "stop"/"wait" counts, and
                    # it must be heard in two previews in a row.
                    if gate is not None and gate.active:
                        stop = bool(foreign_words(text, said))
                    else:
                        now = time.monotonic()
                        heard_stop = urgent(text, said)
                        stop = heard_stop and now - barge["at"] < 1.6
                        barge["at"] = now if heard_stop else barge["at"]
                    if stop:
                        log.info("owner is talking over Jarvis: %r", text)
                        interruption.set()              # stop at once; the whole phrase is taken when it ends
                        barge["at"] = 0.0
                        engine.interrupt()
                        return
                if not flow or not flow.active.is_set():
                    engine.partial(text, overlapped=overlapped)

            from . import voice
            parts["voice"] = voice.gate(cfg)

            def over_jarvis(audio) -> bool:
                try:
                    yours, owner, echo = parts["voice"].talking_over(audio)
                except Exception:
                    log.debug("talking-over check failed", exc_info=True)
                    return False
                if not yours and owner is not None and owner < voice.ECHO_MAX and len(audio) >= 1.5 * SAMPLE_RATE:
                    parts["voice"].learn_echo(audio)
                return yours

            if parts["voice"] is not None and speaker is not None:
                threading.Thread(target=learn_own_voice, args=(speaker, parts["voice"]), name="own-voice",
                                 daemon=True).start()
            clean = voice.denoiser(cfg)
            log.info("voice match: %s; noise removal: %s",
                     parts["voice"].status() if parts["voice"] else "off", "on" if clean else "off")
            mic = Microphone(on_utterance, cfg.end_of_speech_silence, input_device(cfg),
                             on_partial=on_partial if cfg.live_preview else None,
                             transcribe=parts["recognizer"].transcribe, clean=clean,
                             is_owner=parts["voice"].quick_ok if parts["voice"] else None,
                             playback=lambda: engine.speaker is not None and engine.speaker.spoke_within(0.3),
                             talking_over=over_jarvis if parts["voice"] is not None and parts["voice"].active else None)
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

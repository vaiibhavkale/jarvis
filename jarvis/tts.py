"""Text-to-speech: Kokoro or Piper through sherpa-onnx.

`say()` returns immediately. Two worker threads form a pipeline:
  maker    turns each piece of text into audio, running ahead of what is being played;
  player   plays the pieces back to back through one open audio stream, so there is no
           gap or click between sentences.
So while one sentence is heard the next is already being made, and only the first piece is
waited for. That first piece is kept short so the voice starts quickly.

`stop()` cuts speech off within about a tenth of a second (used when you say "Jarvis, stop").
"""
from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time

import numpy as np
import sherpa_onnx

from .models import FEMALE_DIR, KOKORO_DIR, KOKORO_MULTI_DIR, PIPER_DIR, RYAN_DIR

log = logging.getLogger("jarvis.tts")

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_CLAUSE = re.compile(r"(?<=[,;:])\s+")
# Natural places to break a long opening sentence: before these words.
_BREAK_WORDS = {"and", "but", "so", "because", "which", "who", "from", "with", "for", "in", "on", "at", "to",
                "about", "after", "before", "while", "where", "when", "that", "as", "by", "into", "of"}
SLICE = 0.05          # seconds of audio written at a time, so stop() takes effect quickly
IDLE_CLOSE = 2.0      # the audio stream is closed after this long with nothing to say


def pieces(text: str, quick_start: bool, ratio: float = 0.6) -> list[str]:
    """Split a reply into pieces to make one after another.

    Whole sentences are best for the voice's flow. With a slow voice the opening sentence is
    cut in two (at a comma, or before a word like "and"/"from") so the first sound comes
    sooner. `ratio` is how long this computer takes to make a second of speech: the cut is
    placed late enough that the rest of the sentence is ready before the first part has
    finished playing, so there is never a pause in the middle of a sentence."""
    out = [x.strip() for x in _SENTENCE.split(text.strip()) if x.strip()]
    if not quick_start or not out or ratio >= 0.95:
        return out
    first = out[0]
    words = first.split()
    if len(words) <= 7:
        return out
    # first part (n words) plays while the rest (len - n words) is made: n >= ratio * (len - n), with a margin
    least = max(3, int(len(words) * ratio * 1.25 / (1 + ratio * 1.25)) + 1)
    if least > len(words) - 3:
        return out
    count = 0
    clauses = _CLAUSE.split(first)
    for k, clause in enumerate(clauses[:-1]):
        count += len(clause.split())
        if count >= least and count <= len(words) - 3:
            return [" ".join(clauses[:k + 1]), " ".join(clauses[k + 1:])] + out[1:]
    for i in range(least, len(words) - 2):
        if words[i].lower().strip(",") in _BREAK_WORDS:
            return [" ".join(words[:i]), " ".join(words[i:])] + out[1:]
    return out


class Speaker:
    def __init__(self, engine: str = "kokoro", voice: int = 9, speed: float = 1.1,
                 threads: int = 2, device=None, playback: bool = True, on_state=None) -> None:
        self.voice, self.speed, self.device = voice, speed, device
        self._on_state = on_state or (lambda speaking: None)
        self.slow = engine in ("indian", "kokoro")          # these take about as long to make as to play
        if engine == "indian":
            # Kokoro's Hindi female speaker reading English: an Indian-sounding voice, fully offline.
            d = KOKORO_MULTI_DIR
            model = sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(d / "model.int8.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
                    data_dir=str(d / "espeak-ng-data"), dict_dir=str(d / "dict"),
                    lexicon=f"{d / 'lexicon-us-en.txt'},{d / 'lexicon-zh.txt'}"),
                num_threads=max(threads, min(4, os.cpu_count() or 2)), provider="cpu")
            self.voice = voice if voice in (31, 32) else 31      # 31 hf_alpha, 32 hf_beta
        elif engine == "kokoro":
            model = sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(KOKORO_DIR / "model.int8.onnx"),
                    voices=str(KOKORO_DIR / "voices.bin"),
                    tokens=str(KOKORO_DIR / "tokens.txt"),
                    data_dir=str(KOKORO_DIR / "espeak-ng-data")),
                num_threads=threads, provider="cpu")
            self.voice = voice if 0 <= voice <= 10 else 9
        else:
            folder, name = {"piper": (PIPER_DIR, "en_GB-alan-medium.onnx"),
                            "female": (FEMALE_DIR, "en_US-hfc_female-medium.onnx")}.get(
                                engine, (RYAN_DIR, "en_US-ryan-medium.onnx"))
            model = sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(folder / name), tokens=str(folder / "tokens.txt"),
                    data_dir=str(folder / "espeak-ng-data")),
                num_threads=threads, provider="cpu")
            self.voice = 0
        self._tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model, max_num_sentences=1))
        self.sample_rate = self._tts.sample_rate

        self._sd = None
        if playback:
            try:
                import sounddevice as sd
                self._sd = sd
            except Exception as e:  # no audio device (tests, servers)
                log.warning("audio playback unavailable: %s", e)

        self._text: queue.Queue = queue.Queue()     # (generation, piece) waiting to be made
        self._audio: queue.Queue = queue.Queue()    # (generation, samples, rate) waiting to be played
        self._generation = 0          # bumped by stop(); stale pieces are dropped
        self._pending = 0             # pieces said but not yet fully played
        self._lock = threading.Lock()
        self._last_end = float("-inf")
        self.spoken: list[str] = []   # history, used by tests and the echo check
        self._cache: dict[str, tuple] = {}   # short stock phrases ("Yes?") are made once
        self._started = 0.0
        self._ratio = 0.8 if self.slow else 0.2   # seconds to make a second of speech, measured as we go
        self._make_lock = threading.Lock()
        threading.Thread(target=self._make, name="tts-make", daemon=True).start()
        threading.Thread(target=self._play, name="tts-play", daemon=True).start()

    # -- public -----------------------------------------------------------
    def synthesize(self, text: str, voice: int | None = None) -> tuple[np.ndarray, int]:
        started = time.perf_counter()
        with self._make_lock:                       # one voice model, used by one thread at a time
            audio = self._tts.generate(text, sid=self.voice if voice is None else voice, speed=self.speed)
        samples = np.asarray(audio.samples, dtype=np.float32)
        if len(samples) > audio.sample_rate * 0.5:  # learn how fast this computer makes speech
            took = time.perf_counter() - started
            self._ratio = 0.6 * self._ratio + 0.4 * took / (len(samples) / audio.sample_rate)
        return samples, audio.sample_rate

    def say(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.spoken.append(text)
        quick = self.slow and not self.speaking and text not in self._cache
        gen = self._generation
        for piece in pieces(text, quick, self._ratio):
            with self._lock:
                self._pending += 1
            self._text.put((gen, piece))

    def stop(self) -> None:
        self._generation += 1
        for q in (self._text, self._audio):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
                self._done()

    @property
    def speaking(self) -> bool:
        return self._pending > 0

    def spoke_within(self, seconds: float) -> bool:
        """True if Jarvis was talking at any point in the last `seconds`."""
        return self.speaking or (time.monotonic() - self._last_end) < seconds

    def quiet_since(self) -> float:
        """Monotonic time at which Jarvis last stopped making sound (now, if it is still talking)."""
        return time.monotonic() if self.speaking else self._last_end

    def prepare(self, phrases: list[str]) -> None:
        """Make stock phrases ahead of time so they play without delay."""
        for p in phrases:
            while self.speaking:                    # never hold up something Jarvis is saying now
                time.sleep(0.1)
            try:
                self._cache.setdefault(p, self.synthesize(p))
            except Exception:
                log.debug("could not pre-synthesise %r", p, exc_info=True)

    def wait(self, timeout: float = 30.0) -> None:
        end = time.monotonic() + timeout
        while self.speaking and time.monotonic() < end:
            time.sleep(0.05)

    # -- workers ----------------------------------------------------------
    def _done(self) -> None:
        with self._lock:
            self._pending = max(0, self._pending - 1)
            finished = self._pending == 0
        if finished:
            self._last_end = time.monotonic()
            self._on_state(False)

    def _make(self) -> None:
        while True:
            gen, piece = self._text.get()
            if gen != self._generation:
                self._done()
                continue
            try:
                if piece in self._cache:
                    samples, sr = self._cache[piece]
                else:
                    started = time.perf_counter()
                    samples, sr = self.synthesize(piece)
                    log.debug("made %.1fs of speech in %.2fs (%d words)", len(samples) / sr,
                              time.perf_counter() - started, len(piece.split()))
                    if len(piece) <= 24 and len(self._cache) < 64:
                        self._cache[piece] = (samples, sr)
            except Exception:
                log.exception("speech failed")
                self._done()
                continue
            if gen != self._generation:
                self._done()
                continue
            self._audio.put((gen, samples, sr))

    def _play(self) -> None:
        stream, rate, idle_since = None, 0, time.monotonic()
        while True:
            try:
                gen, samples, sr = self._audio.get(timeout=0.25)
            except queue.Empty:
                if stream is not None and self._pending == 0 and time.monotonic() - idle_since > IDLE_CLOSE:
                    stream = self._close(stream)
                continue
            if gen != self._generation:
                self._done()
                continue
            if self._sd is None:                   # no audio output (tests): "playing" takes no time
                self._done()
                continue
            self._on_state(True)
            self._started = time.monotonic()
            try:
                if stream is None or rate != sr or not stream.active:
                    self._close(stream)
                    stream = self._sd.OutputStream(samplerate=sr, channels=1, dtype="float32", device=self.device)
                    stream.start()
                    rate = sr
                step = max(1, int(sr * SLICE))
                for i in range(0, len(samples), step):
                    if gen != self._generation:     # stop(): drop what the device still holds
                        stream.abort()
                        stream = self._close(stream)
                        break
                    stream.write(samples[i:i + step].reshape(-1, 1))
            except Exception:
                log.exception("playback failed")
                stream = self._close(stream)
            idle_since = time.monotonic()
            self._done()

    @staticmethod
    def _close(stream):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass
        return None

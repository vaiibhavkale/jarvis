"""Microphone capture. Audio is processed in memory and never written to disk."""
from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Callable

import numpy as np

from .stt import SAMPLE_RATE, Segmenter

log = logging.getLogger("jarvis.audio")


class Microphone:
    """Streams the mic through the segmenter and calls `on_utterance(samples, started_at)` per phrase."""

    def __init__(self, on_utterance: Callable[[np.ndarray], None], silence: float = 0.6,
                 device=None, on_speech: Callable[[bool], None] | None = None,
                 on_partial: Callable[[str], None] | None = None,
                 transcribe: Callable[[np.ndarray], str] | None = None,
                 clean: Callable[[np.ndarray], np.ndarray] | None = None,
                 is_owner: Callable[[np.ndarray], bool] | None = None,
                 playback: Callable[[], bool] | None = None,
                 talking_over: Callable[[np.ndarray], bool] | None = None) -> None:
        self._on_utterance = on_utterance
        self._clean = clean                  # noise removal, applied before voice detection
        self._is_owner = is_owner            # voice match, so previews of other voices are not shown
        # Is Jarvis talking? Then the microphone hears its voice mixed with the owner's: the voice match
        # would fail on that mix, so previews are not voice-checked and only the last moments are used.
        self._playback = playback or (lambda: False)
        self._talking_over = talking_over    # while Jarvis talks: does this audio sound like the owner?
        # Live preview: while you are still talking, the words so far are transcribed every half
        # second or so and handed to `on_partial`, so Jarvis can react before you finish.
        self._on_partial = on_partial if transcribe is not None else None
        self._transcribe = transcribe
        self._partial_audio: np.ndarray | None = None
        self._partial_ready = threading.Event()
        self._partial_gen = 0
        self._partial_every = 0.5
        self._last_partial = float("-inf")
        self._on_speech = on_speech or (lambda active: None)
        self._device = device
        self._seg = Segmenter(silence)
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stream = None
        self._stop = threading.Event()
        self.muted = False
        self.level = 0.0          # recent loudness 0..1, for the listening animation

    def start(self) -> None:
        import sounddevice as sd

        def callback(indata, frames, time_info, status):
            if status:
                log.debug("mic status: %s", status)
            chunk = indata[:, 0]
            peak = float(np.abs(chunk).max()) if len(chunk) else 0.0
            self.level = 0.0 if self.muted else max(peak, self.level * 0.8)
            if not self.muted:
                self._q.put(chunk.copy())

        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                      blocksize=512, device=self._device, callback=callback)
        self._stream.start()
        threading.Thread(target=self._run, name="mic", daemon=True).start()
        if self._on_partial is not None:
            threading.Thread(target=self._preview, name="mic-preview", daemon=True).start()
        log.info("microphone started (%s)", self._device or "default device")

    def stop(self) -> None:
        self._stop.set()
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()

    def _run(self) -> None:
        was_speech = False
        while not self._stop.is_set():
            try:
                chunk = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._clean is not None:
                chunk = self._clean(chunk)
            utterances = self._seg.feed(chunk)
            now = time.monotonic()
            if utterances:
                self._partial_gen += 1                          # the phrase is complete: drop stale previews
                self._partial_audio = None
            for utterance, ago in zip(utterances, self._seg.started_ago):
                self._on_utterance(utterance, now - ago)       # (audio, when it began)
            if self._on_partial is not None and self._seg.in_speech and now - self._last_partial >= self._partial_every:
                speech = self._seg.current_speech()
                if speech is not None and len(speech) > 12 * SAMPLE_RATE and self._playback():
                    speech = speech[-4 * SAMPLE_RATE:]              # talking over Jarvis: the latest words
                if speech is not None and 0.35 * SAMPLE_RATE <= len(speech) <= 12 * SAMPLE_RATE:
                    self._partial_audio = speech
                    self._last_partial = now
                    self._partial_ready.set()
            now_speech = self._seg.in_speech
            if now_speech != was_speech:
                self._on_speech(now_speech)
                was_speech = now_speech


    def _preview(self) -> None:
        while not self._stop.is_set():
            if not self._partial_ready.wait(0.3):
                continue
            self._partial_ready.clear()
            audio, gen = self._partial_audio, self._partial_gen
            if audio is None or self.muted:
                continue
            started = time.monotonic()
            talking_over = self._playback()
            if talking_over and len(audio) > 4 * SAMPLE_RATE:
                audio = audio[-4 * SAMPLE_RATE:]
            if talking_over and self._talking_over is not None and not self._talking_over(audio):
                continue                                    # only Jarvis's own voice coming back
            if self._is_owner is not None and not talking_over and not self._is_owner(audio):
                continue                                    # someone else (or the TV) is talking
            try:
                text = self._transcribe(audio)
            except Exception:
                log.debug("live preview failed", exc_info=True)
                continue
            # Slower machines preview less often, so the final transcript is never held up.
            self._partial_every = max(0.45, (time.monotonic() - started) * 1.6)
            if text and gen == self._partial_gen:
                try:
                    self._on_partial(text)
                except Exception:
                    log.exception("live preview handler failed")


def list_devices() -> str:
    import sounddevice as sd
    return str(sd.query_devices())

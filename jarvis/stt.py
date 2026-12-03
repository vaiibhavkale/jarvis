"""Speech-to-text and voice-activity segmentation, both through sherpa-onnx.

Three recognisers can be selected in config.toml ([stt] model):
  parakeet   NVIDIA Parakeet TDT 0.6B v2. Default: accurate on short commands and fast.
  whisper    OpenAI Whisper small.en. Similar accuracy, often better with strong accents, about 3x slower.
  moonshine  Moonshine base. Smallest and fastest, but unreliable on short or noisy commands.
"""
from __future__ import annotations

import threading

import numpy as np
import sherpa_onnx

from .models import MODELS_DIR, VAD_FILE

SAMPLE_RATE = 16000
VAD_WINDOW = 512          # samples per VAD step at 16 kHz
PRE_ROLL = 0.30           # seconds of audio kept before the detected start of speech
POST_ROLL = 0.20          # and after the detected end
HISTORY = 40              # seconds of raw audio kept for cutting utterances out of


def normalize(samples: np.ndarray) -> np.ndarray:
    """Bring a quiet microphone up to a level the recogniser was trained on."""
    if len(samples):
        samples = samples - float(np.mean(samples))        # remove DC offset some microphones add
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak < 1e-4:
        return samples.astype(np.float32)
    return (samples * min(0.9 / peak, 30.0)).astype(np.float32)


class Recognizer:
    def __init__(self, model: str = "parakeet", threads: int = 4) -> None:
        self.model = model
        if model == "whisper":
            d = MODELS_DIR / "sherpa-onnx-whisper-small.en"
            self._rec = sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=str(d / "small.en-encoder.int8.onnx"),
                decoder=str(d / "small.en-decoder.int8.onnx"),
                tokens=str(d / "small.en-tokens.txt"),
                language="en", task="transcribe", num_threads=threads)
        elif model == "moonshine":
            d = MODELS_DIR / "sherpa-onnx-moonshine-base-en-int8"
            self._rec = sherpa_onnx.OfflineRecognizer.from_moonshine(
                preprocessor=str(d / "preprocess.onnx"),
                encoder=str(d / "encode.int8.onnx"),
                uncached_decoder=str(d / "uncached_decode.int8.onnx"),
                cached_decoder=str(d / "cached_decode.int8.onnx"),
                tokens=str(d / "tokens.txt"), num_threads=threads)
        else:
            d = MODELS_DIR / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
            self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(d / "encoder.int8.onnx"),
                decoder=str(d / "decoder.int8.onnx"),
                joiner=str(d / "joiner.int8.onnx"),
                tokens=str(d / "tokens.txt"),
                model_type="nemo_transducer", num_threads=threads)

    _lock = threading.Lock()             # live previews and final transcripts share one model

    def transcribe(self, samples: np.ndarray) -> str:
        with self._lock:
            stream = self._rec.create_stream()
            stream.accept_waveform(SAMPLE_RATE, normalize(samples))
            self._rec.decode_stream(stream)
            return stream.result.text.strip()


class Segmenter:
    """Feeds raw audio in, yields complete utterances (speech between silences).

    The detector only marks where speech is; the audio handed on is cut from our own
    buffer with a little extra at both ends, so the first consonant is never lost.
    """

    def __init__(self, silence: float = 0.6) -> None:
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(VAD_FILE)
        cfg.silero_vad.threshold = 0.4
        cfg.silero_vad.min_silence_duration = silence
        cfg.silero_vad.min_speech_duration = 0.15
        cfg.silero_vad.max_speech_duration = 20.0
        cfg.sample_rate = SAMPLE_RATE
        self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        self._pending = np.zeros(0, dtype=np.float32)
        self._hist = np.zeros(0, dtype=np.float32)
        self._hist_start = 0      # absolute sample index of _hist[0]
        self._total = 0           # samples fed so far
        self.started_ago: list[float] = []   # for the utterances last returned: seconds since each began
        self._vad_fed = 0                     # samples handed to the detector so far
        self._speech_from: int | None = None  # absolute sample where the phrase being spoken began

    @property
    def in_speech(self) -> bool:
        return self._vad.is_speech_detected()

    def feed(self, samples: np.ndarray) -> list[np.ndarray]:
        samples = samples.astype(np.float32, copy=False)
        self._total += len(samples)
        self._hist = np.concatenate([self._hist, samples])
        extra = len(self._hist) - HISTORY * SAMPLE_RATE
        if extra > 0:
            self._hist = self._hist[extra:]
            self._hist_start += extra
        self._pending = np.concatenate([self._pending, samples])
        while len(self._pending) >= VAD_WINDOW:
            self._vad.accept_waveform(self._pending[:VAD_WINDOW])
            self._pending = self._pending[VAD_WINDOW:]
            self._vad_fed += VAD_WINDOW
            if self._vad.is_speech_detected():
                if self._speech_from is None:          # speech confirmed: it began a little earlier
                    lag = int((0.25 + PRE_ROLL) * SAMPLE_RATE)
                    self._speech_from = max(self._hist_start, self._vad_fed - lag)
            else:
                self._speech_from = None
        return self._drain()

    def current_speech(self) -> np.ndarray | None:
        """The audio of the phrase still being spoken, for a live preview; None between phrases."""
        if self._speech_from is None:
            return None
        start = max(0, self._speech_from - self._hist_start)
        return self._hist[start:].copy()

    def flush(self) -> list[np.ndarray]:
        self._vad.flush()
        return self._drain()

    def _drain(self) -> list[np.ndarray]:
        out = []
        self.started_ago = []
        while not self._vad.empty():
            seg = self._vad.front
            samples = np.array(seg.samples, dtype=np.float32)
            begin = int(seg.start)
            start = int(seg.start) - int(PRE_ROLL * SAMPLE_RATE) - self._hist_start
            end = int(seg.start) + len(samples) + int(POST_ROLL * SAMPLE_RATE) - self._hist_start
            if 0 <= max(start, 0) < end and end - max(start, 0) >= len(samples) and start > -len(samples):
                cut = self._hist[max(start, 0):min(end, len(self._hist))]
                if len(cut) >= len(samples):
                    samples = cut.copy()
                    begin = max(start, 0) + self._hist_start
            out.append(samples)
            self.started_ago.append(max(0.0, (self._total - begin) / SAMPLE_RATE))
            self._vad.pop()
        return out

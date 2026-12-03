"""Hearing only the owner: noise removal and voice matching, both on this computer.

Denoiser    DPDFNet, streaming. Cleans fan, traffic and room noise out of the microphone
            signal before voice detection and recognition. It cannot separate one person
            from another; that is what the voice match is for.

VoiceGate   NVIDIA TitaNet speaker embeddings. Each phrase is turned into a voice print
            (192 numbers) and compared with the owner's. Phrases in someone else's voice,
            the TV, or Jarvis's own voice coming back through the speakers are dropped
            before they are transcribed, so they can never become a command.

            The owner's voice is learned
              - from the "say this" phrases during setup,
              - from Settings, "Teach my voice" (five sentences),
              - or, if neither was done, from the first commands that start with the name;
            and it keeps adapting from phrases that match it clearly, so it settles in to the
            owner's own microphone and room.

Voice prints stay in voice.json in Jarvis's data folder. Audio is never stored.

Measured on synthetic voices (titanet small, profile from 3 phrases): owner 0.68-0.93 even
with chatter or noise, everyone else at most 0.42 on whole phrases, 0.47 on 0.6 s clips.
Below about 0.6 s of speech a voice print is not reliable, so very short phrases ("yes",
"stop") are let through.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import numpy as np

from .config import DATA_DIR, MODELS_DIR

log = logging.getLogger("jarvis.voice")

SAMPLE_RATE = 16000
SPEAKER_MODEL = MODELS_DIR / "nemo_en_titanet_small.onnx"
DENOISE_MODEL = MODELS_DIR / "dpdfnet_baseline.onnx"
PROFILE_PATH = DATA_DIR / "voice.json"

# Required similarity: (phrases of 0.6 to 1 s, phrases of 1 s or more)
LEVELS = {"relaxed": (0.35, 0.30), "normal": (0.45, 0.40), "strict": (0.55, 0.50)}
MIN_SECONDS = 0.6            # shorter phrases cannot be judged and are let through
ENROLL_SECONDS = 1.0         # a phrase used to learn the voice must be at least this long
BOOTSTRAP = 5                # commands with the name used to learn the voice when setup did not
KEEP = 40                    # voice prints kept; the oldest learned-on-the-fly ones go first
ADAPT_MARGIN = 0.2           # a phrase this far above the bar, and long, refines the profile
# Talking over Jarvis: the microphone hears both voices. Jarvis's own echo scores about 0.0-0.3 against the
# owner's voice print and the owner 0.5-0.95, so the latest moments sounding like the owner (and more
# like the owner than like Jarvis's own voice) means the owner is talking.
OVER_SECONDS = 1.5
OVER_MARGIN = 0.05
ECHO_MAX = 0.25              # below this, a phrase heard while Jarvis talked is its own voice: learn it


class VoiceGate:
    def __init__(self, model: Path = SPEAKER_MODEL, profile: Path = PROFILE_PATH,
                 level: str = "normal", threads: int = 1, embedder=None) -> None:
        self._embedder = embedder             # tests pass a stand-in; normally the TitaNet model
        if embedder is None:
            import sherpa_onnx
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=threads))
        self.path = Path(profile)
        self.level = level if level in LEVELS or level == "off" else "normal"
        self._lock = threading.Lock()
        self._prints: list[dict] = []        # {"v": [...], "how": "setup"|"taught"|"bootstrap"|"adapted"}
        self._pending: list[np.ndarray] = []  # bootstrap candidates
        self._centroid: np.ndarray | None = None
        self.echo_print: np.ndarray | None = None  # Jarvis's own voice as this microphone hears it
        self._enrolling = 0                   # phrases still wanted by "Teach my voice"
        self._dirty_at = 0.0
        self._load()

    # ---------------------------------------------------------------- state
    @property
    def enrolled(self) -> bool:
        return len(self._prints) >= 3

    @property
    def count(self) -> int:
        return len(self._prints)

    @property
    def active(self) -> bool:
        return self.level != "off" and self.enrolled

    def status(self) -> dict:
        return {"level": self.level, "enrolled": self.enrolled, "phrases": len(self._prints),
                "enrolling": self._enrolling, "learning": len(self._pending) if not self.enrolled else 0}

    # ------------------------------------------------------------- matching
    def embed(self, samples: np.ndarray) -> np.ndarray:
        with self._lock:
            if self._embedder is not None:
                v = np.asarray(self._embedder(samples), dtype=np.float32)
            else:
                stream = self._extractor.create_stream()
                stream.accept_waveform(SAMPLE_RATE, np.asarray(samples, dtype=np.float32))
                stream.input_finished()
                v = np.array(self._extractor.compute(stream), dtype=np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    def score(self, samples: np.ndarray) -> float | None:
        if self._centroid is None or len(samples) < MIN_SECONDS * SAMPLE_RATE:
            return None
        return float(np.dot(self.embed(samples), self._centroid))

    def threshold(self, seconds: float) -> float:
        short, long = LEVELS.get(self.level, LEVELS["normal"])
        return long if seconds >= 1.0 else short

    def check(self, samples: np.ndarray) -> tuple[bool, float | None]:
        """(is this the owner, similarity or None when it could not be judged)."""
        if not self.active:
            return True, None
        seconds = len(samples) / SAMPLE_RATE
        if seconds < MIN_SECONDS:
            return True, None
        v = self.embed(samples)
        score = float(np.dot(v, self._centroid))
        ok = score >= self.threshold(seconds)
        if ok and seconds >= 1.5 and score >= self.threshold(seconds) + ADAPT_MARGIN:
            self._add(v, "adapted")               # clearly the owner: keep the profile current
        return ok, score

    def learn_echo(self, samples: np.ndarray) -> None:
        """Remember what Jarvis's own voice sounds like through this room's speakers and microphone."""
        if len(samples) < MIN_SECONDS * SAMPLE_RATE:
            return
        v = self.embed(samples[-int(4 * SAMPLE_RATE):])
        p = v if self.echo_print is None else 0.8 * self.echo_print + 0.2 * v
        n = float(np.linalg.norm(p))
        self.echo_print = p / n if n > 0 else p

    def talking_over(self, samples: np.ndarray) -> tuple[bool, float | None, float | None]:
        """While Jarvis is talking: is the owner talking too? (yes/no, owner score, Jarvis-voice score)"""
        if not self.active or self._enrolling:
            return False, None, None
        tail = samples[-int(OVER_SECONDS * SAMPLE_RATE):]
        if len(tail) < 0.8 * SAMPLE_RATE:
            return False, None, None
        v = self.embed(tail)
        owner = float(np.dot(v, self._centroid))
        echo = float(np.dot(v, self.echo_print)) if self.echo_print is not None else None
        bar = max(0.30, LEVELS.get(self.level, LEVELS["normal"])[0] - 0.12)     # normal: 0.33
        return owner >= bar and (echo is None or owner > echo + OVER_MARGIN), owner, echo

    def quick_ok(self, samples: np.ndarray) -> bool:
        """For live previews: drop words that are clearly someone else's."""
        if self._enrolling:
            return False                          # "Teach my voice": sentences are lessons, not commands
        try:
            return self.check(samples)[0]
        except Exception:
            log.debug("voice check failed", exc_info=True)
            return True

    # ------------------------------------------------------------- learning
    def start_enrollment(self, phrases: int = 5) -> None:
        self._enrolling = phrases

    @property
    def enrolling(self) -> bool:
        return self._enrolling > 0

    def enroll(self, samples: np.ndarray, how: str = "taught") -> bool:
        """Learn from a phrase the owner was asked to say. False if it was too short to use."""
        if len(samples) < ENROLL_SECONDS * SAMPLE_RATE:
            return False
        if how == "taught" and self._enrolling > 0 and not any(p["how"] == "taught" for p in self._prints):
            self._prints = [p for p in self._prints if p["how"] == "setup"]     # a fresh lesson replaces guesses
        self._add(self.embed(samples), how)
        if self._enrolling > 0:
            self._enrolling -= 1
        self.save()
        return True

    def learn_from_command(self, samples: np.ndarray) -> None:
        """Before the voice is known: learn it from the first commands that began with the name."""
        if self.enrolled or len(samples) < 1.2 * SAMPLE_RATE:
            return
        self._pending.append(self.embed(samples))
        if len(self._pending) < BOOTSTRAP:
            return
        # Keep the phrases that agree with each other, so one stranger's "Jarvis" does not become the owner.
        stack = np.stack(self._pending)
        n = len(stack)
        agree = ((stack @ stack.T).sum(axis=1) - 1.0) / (n - 1)      # average likeness to the other phrases
        good = [v for v, a in zip(self._pending, agree) if a >= 0.45]
        if len(good) >= 3:
            for v in good:
                self._add(v, "bootstrap")
            self.save()
            log.info("learned the owner's voice from %d commands", len(good))
            self._pending = []
        else:
            self._pending = self._pending[-(BOOTSTRAP - 1):]

    def forget(self) -> None:
        self._prints, self._pending, self._centroid = [], [], None
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def _add(self, v: np.ndarray, how: str) -> None:
        self._prints.append({"v": [round(float(x), 5) for x in v], "how": how})
        while len(self._prints) > KEEP:          # drop the oldest adapted print, never a taught one if avoidable
            idx = next((i for i, p in enumerate(self._prints) if p["how"] == "adapted"), 0)
            self._prints.pop(idx)
        self._recompute()
        if how == "adapted" and time.monotonic() - self._dirty_at > 60:
            self._dirty_at = time.monotonic()
            self.save()

    def _recompute(self) -> None:
        if len(self._prints) >= 3:
            c = np.mean([np.array(p["v"], dtype=np.float32) for p in self._prints], axis=0)
            self._centroid = c / (float(np.linalg.norm(c)) or 1.0)
        else:
            self._centroid = None

    # ---------------------------------------------------------- persistence
    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._prints = [p for p in data.get("prints", []) if isinstance(p.get("v"), list)]
        except FileNotFoundError:
            self._prints = []
        except Exception:
            log.warning("voice profile unreadable; starting again", exc_info=True)
            self._prints = []
        self._recompute()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"model": SPEAKER_MODEL.name, "prints": self._prints}), encoding="utf-8")
        except Exception:
            log.warning("could not save the voice profile", exc_info=True)


class Denoiser:
    """Streaming noise removal. Passes audio through untouched if the model cannot run."""

    def __init__(self, model: Path = DENOISE_MODEL, threads: int = 1) -> None:
        import sherpa_onnx
        cfg = sherpa_onnx.OnlineSpeechDenoiserConfig(model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
            dpdfnet=sherpa_onnx.OfflineSpeechDenoiserDpdfNetModelConfig(model=str(model)), num_threads=threads))
        self._d = sherpa_onnx.OnlineSpeechDenoiser(cfg)
        self.failed = False

    def __call__(self, chunk: np.ndarray) -> np.ndarray:
        if self.failed:
            return chunk
        try:
            out = self._d.run(np.asarray(chunk, dtype=np.float32), SAMPLE_RATE)
            return np.asarray(out.samples, dtype=np.float32)
        except Exception:
            log.exception("noise removal failed; continuing without it")
            self.failed = True
            return chunk


_gate: VoiceGate | None = None
_gate_lock = threading.Lock()


def gate(cfg) -> VoiceGate | None:
    """The shared voice gate, or None when voice matching is off or its model is not downloaded."""
    global _gate
    if getattr(cfg, "voice_match", "normal") == "off" or not SPEAKER_MODEL.exists():
        return None
    with _gate_lock:
        if _gate is None:
            try:
                _gate = VoiceGate(level=getattr(cfg, "voice_match", "normal"))
            except Exception:
                log.exception("voice matching could not start")
                return None
        return _gate


def denoiser(cfg) -> Denoiser | None:
    if not getattr(cfg, "noise_removal", True) or not DENOISE_MODEL.exists():
        return None
    try:
        return Denoiser()
    except Exception:
        log.exception("noise removal could not start")
        return None

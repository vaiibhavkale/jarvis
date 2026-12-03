"""Kokoro speaking real Indian English, and Hindi or Marathi when asked.

The usual route through sherpa-onnx sends English through espeak's American pronunciation and
ignores any pronunciation list, so the Hindi-trained voice still sounds American. Here English is
spoken by running the same Kokoro model directly with the Indian English pronunciations from
indian_english.py. Hindi and Marathi (Devanagari text) go through sherpa-onnx with espeak's
Hindi or Marathi rules, which are already right.
"""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import numpy as np

from . import indian_english

log = logging.getLogger("jarvis.indian_voice")

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|[ऀ-ॿ]+|[.,!?;:—…]")
_LETTERS = {"a": "e ː", "b": "b i ː", "c": "s i ː", "d": "ɖ i ː", "e": "i ː", "f": "ɛ f", "g": "ʤ i ː",
            "h": "e ː ʧ", "i": "a ɪ", "j": "ʤ e ː", "k": "k e ː", "l": "ɛ l", "m": "ɛ m", "n": "ɛ n", "o": "o ː",
            "p": "p i ː", "q": "k j u ː", "r": "a ː ɾ", "s": "ɛ s", "t": "ʈ i ː", "u": "j u ː", "v": "ʋ i ː",
            "w": "ɖ ə b ə l j u ː", "x": "ɛ k s", "y": "ʋ a ɪ", "z": "z ɛ ɖ"}
# Letter-to-sound rules for words not in the list (names, brands). Indian reading of spelling is regular.
_G2P = [("sh", "ʃ"), ("ch", "ʧ"), ("th", "t ʰ"), ("ph", "f"), ("bh", "b ʰ"), ("dh", "d ʰ"), ("gh", "ɡ ʰ"),
        ("kh", "k ʰ"), ("ck", "k"), ("ee", "i ː"), ("oo", "u ː"), ("ai", "e ː"), ("ay", "e ː"), ("au", "ɔ ː"),
        ("ou", "a ʊ"), ("aa", "a ː"), ("ng", "ŋ"), ("qu", "k ʋ"), ("a", "ə"), ("e", "ɛ"), ("i", "ɪ"), ("o", "o ː"),
        ("u", "ʊ"), ("b", "b"), ("c", "k"), ("d", "ɖ"), ("f", "f"), ("g", "ɡ"), ("h", "h"), ("j", "ʤ"),
        ("k", "k"), ("l", "l"), ("m", "m"), ("n", "n"), ("p", "p"), ("q", "k"), ("r", "ɾ"), ("s", "s"),
        ("t", "ʈ"), ("v", "ʋ"), ("w", "ʋ"), ("x", "k s"), ("y", "j"), ("z", "z")]


def guess(word: str) -> list[str]:
    """Pronounce a word that is not in the list, the way an Indian speaker would read the spelling."""
    w, out = word.lower(), []
    if word.isupper() and 1 < len(word) <= 5:            # GPU, RTX, AI: spelled out
        for ch in w:
            out += _LETTERS.get(ch, "").split()
        return out
    i = 0
    while i < len(w):
        for spelling, sound in _G2P:
            if w.startswith(spelling, i):
                out += sound.split()
                i += len(spelling)
                break
        else:
            i += 1
    if len(out) > 1:
        out.insert(0, "ˈ")
    return out


class IndianVoice:
    """generate(text, sid, speed) -> (samples, sample_rate), like sherpa-onnx's OfflineTts."""

    def __init__(self, model_dir: Path, threads: int = 4) -> None:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.dir = Path(model_dir)
        self.session = ort.InferenceSession(str(self.dir / "model.int8.onnx"), opts, providers=["CPUExecutionProvider"])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.sample_rate = int(meta.get("sample_rate", 24000))
        self.voices = np.fromfile(self.dir / "voices.bin", dtype=np.float32).reshape(-1, 510, 256)
        self.ids: dict[str, int] = {}
        for line in (self.dir / "tokens.txt").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            sym, _, num = line.rpartition(" ")
            if sym == "" and line.startswith(" "):
                sym = " "
            self.ids[sym if sym else " "] = int(num)
        self.words: dict[str, list[str]] = {}
        path = indian_english.build(self.dir)
        for line in open(path, encoding="utf-8"):
            parts = line.split()
            if len(parts) >= 2 and not line.startswith("#"):
                self.words.setdefault(parts[0].lower(), parts[1:])
        self._lock = threading.Lock()
        log.info("Indian English voice ready (%d words)", len(self.words))

    def phonemes(self, text: str) -> list[str]:
        out: list[str] = []
        for token in _WORD.findall(indian_english.spell_out(text)):
            if token in ".,!?;:—…":
                if out and out[-1] == " ":
                    out.pop()
                out += [token, " "]
                continue
            phones = self.lookup(token.lower()) or guess(token)
            out += [p for p in phones if p in self.ids] + [" "]
        while out and out[-1] == " ":
            out.pop()
        return out

    _VOICELESS = {"p", "k", "f", "s", "ʃ", "ʧ", "ʈ", "t", "ʰ", "θ"}
    _SIBILANT = {"s", "z", "ʃ", "ʒ", "ʧ", "ʤ"}

    def lookup(self, word: str) -> list[str] | None:
        """A word's pronunciation; inflected forms missing from the list are made from their base word."""
        phones = self.words.get(word)
        if phones is not None or len(word) < 4:
            return phones
        w, get = word, self.words.get

        def last(base):
            plain = [p for p in base if p not in ("ˈ", "ˌ", "ː")]
            return plain[-1] if plain else ""

        if w.endswith("'s") and (base := get(w[:-2])):
            return base + (["ɪ", "z"] if last(base) in self._SIBILANT else ["s"] if last(base) in self._VOICELESS else ["z"])
        if w.endswith("ies") and (base := get(w[:-3] + "y")):
            return base[:-1] + ["i", "z"] if base[-1] == "i" else base + ["z"]
        if w.endswith("ied") and (base := get(w[:-3] + "y")):
            return base + ["ɖ"]
        if w.endswith("ing"):
            for stem in (w[:-3], w[:-3] + "e", w[:-4] if len(w) > 5 and w[-4] == w[-5] else ""):
                if stem and (base := get(stem)):
                    return base + ["ɪ", "ŋ"]
        if w.endswith("ed"):
            for stem in (w[:-2], w[:-1], w[:-3] if len(w) > 4 and w[-3] == w[-4] else ""):
                if stem and (base := get(stem)):
                    end = last(base)
                    return base + (["ɪ", "ɖ"] if end in ("ʈ", "ɖ", "t", "d") else ["ʈ"] if end in self._VOICELESS else ["ɖ"])
        if w.endswith("es") and (base := get(w[:-2])) and last(base) in self._SIBILANT:
            return base + ["ɪ", "z"]
        if w.endswith("s") and (base := get(w[:-1])):
            return base + (["s"] if last(base) in self._VOICELESS else ["z"])
        for suffix, sound in (("ly", ["l", "i"]), ("ness", ["n", "ə", "s"]), ("ment", ["m", "ə", "n", "ʈ"]),
                              ("er", ["ə", "ɾ"]), ("est", ["ɪ", "s", "ʈ"])):
            if w.endswith(suffix) and (base := get(w[:-len(suffix)])):
                return base + sound
        return None

    def generate(self, text: str, sid: int = 31, speed: float = 1.0) -> tuple[np.ndarray, int]:
        phones = self.phonemes(text)
        pieces = []
        for start in range(0, len(phones), 500):            # the model takes at most 510 tokens at a time
            chunk = [self.ids[p] for p in phones[start:start + 500]]
            if not chunk:
                continue
            style = self.voices[min(sid, len(self.voices) - 1), min(len(chunk), 509)][None, :]
            with self._lock:
                audio = self.session.run(None, {"tokens": np.array([[0] + chunk + [0]], dtype=np.int64),
                                                "style": style.astype(np.float32),
                                                "speed": np.array([speed], dtype=np.float32)})[0]
            pieces.append(np.asarray(audio, dtype=np.float32).reshape(-1))
        samples = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
        return samples, self.sample_rate

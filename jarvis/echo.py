"""Keeps Jarvis's own voice out of what it transcribes.

There is no echo cancellation, so the microphone hears the speakers. A phrase you say
right after Jarvis answers ("Yes?" ... "open Chrome") can begin with the tail of that
answer. Instead of discarding such a phrase, cut off the part recorded while Jarvis
was still audible and keep the rest.
"""
from __future__ import annotations

import numpy as np

GUARD = 0.18        # seconds of room echo after playback stops
MIN_LEFT = 0.30     # a phrase shorter than this after trimming is not worth transcribing


def trim_own_voice(samples: np.ndarray, started_at: float, quiet_since: float, speaking: bool,
                   sample_rate: int = 16000) -> tuple[np.ndarray, bool]:
    """Returns (audio to transcribe, overlapped).

    `overlapped` True means the phrase is mostly Jarvis's own voice (or it is still talking):
    the engine then only reacts if the phrase starts with the wake word.
    """
    if speaking:
        return samples, True
    cut = quiet_since + GUARD - started_at
    if cut <= 0:
        return samples, False
    if len(samples) / sample_rate - cut < MIN_LEFT:
        return samples, True
    return samples[int(cut * sample_rate):], False


# ------------------------------------------------------------------ talking over Jarvis
# Without echo cancellation the microphone hears Jarvis and the owner mixed together, and a voice
# check on that mix fails. So while Jarvis is talking, the owner is recognised by WHAT is said:
# words Jarvis is not saying right now are the owner's.
import re as _re

from rapidfuzz import fuzz as _fuzz

# Said on their own, these always mean "stop and listen to me".
INTERRUPT_WORDS = {"stop", "wait", "jarvis", "no", "hold", "listen", "ruko", "bas", "excuse", "sorry",
                   "actually", "hey", "hello", "enough", "cancel", "pause", "shut", "quiet", "arre", "nahi"}


def _words(text: str) -> list[str]:
    return [w for w in _re.findall(r"[a-z0-9']+", (text or "").lower()) if w]


def _jarvis_vocab(spoken: list[str]) -> set[str]:
    from .indian_english import spell_out        # Jarvis says "5060" as "fifty sixty": both forms are its own
    vocab: set[str] = set()
    for line in spoken:
        vocab.update(_words(line))
        vocab.update(_words(spell_out(line)))
    return vocab


def _is_echo(word: str, vocab: set[str]) -> bool:
    if word in vocab:
        return True
    return len(word) > 3 and any(abs(len(v) - len(word)) <= 2 and _fuzz.ratio(word, v) >= 80 for v in vocab)


def _flags(words: list[str], vocab: set[str]) -> list[bool]:
    """True for each word Jarvis was not saying. "flip cart" for "Flipkart" counts as Jarvis's."""
    flags = [not _is_echo(w, vocab) for w in words]
    for i in range(len(words) - 1):
        joined = words[i] + words[i + 1]
        if (flags[i] or flags[i + 1]) and min(len(words[i]), len(words[i + 1])) >= 3 and (
                joined in vocab or any(abs(len(v) - len(joined)) <= 1 and _fuzz.ratio(joined, v) >= 85 for v in vocab)):
            flags[i] = flags[i + 1] = False
    return flags


def foreign_words(heard: str, spoken: list[str]) -> list[str]:
    """Words in `heard` that Jarvis was not saying: the owner's."""
    vocab = _jarvis_vocab(spoken)
    words = _words(heard)
    return [w for w, f in zip(words, _flags(words, vocab)) if f]


def owner_is_talking(heard: str, spoken: list[str]) -> bool:
    """True when a phrase heard while Jarvis talks contains the owner's own words: two of them in a
    row near the end, or one of the interrupt words ("stop", "wait", "Jarvis", "no" ...)."""
    vocab = _jarvis_vocab(spoken)
    words = _words(heard)
    flags = _flags(words, vocab)
    if any(f and w in INTERRUPT_WORDS for w, f in zip(words, flags)):
        return True
    tail = list(zip(words, flags))[-8:]
    return any(fa and fb and len(a) + len(b) >= 6 for (a, fa), (b, fb) in zip(tail, tail[1:]))


def urgent(heard: str, spoken: list[str]) -> bool:
    """Is there a "stop", "wait", "no" ... in what was heard that Jarvis itself did not say?"""
    vocab = _jarvis_vocab(spoken)
    words = _words(heard)
    return any(f and w in INTERRUPT_WORDS for w, f in zip(words, _flags(words, vocab)))


def owner_part(heard: str, spoken: list[str]) -> str:
    """The owner's words from a phrase that also caught Jarvis's voice: everything from the first
    point where the owner clearly starts (two of their words in a row, or an interrupt word)."""
    vocab = _jarvis_vocab(spoken)
    tokens = (heard or "").split()
    keys = [_re.sub(r"[^a-z0-9']", "", t.lower()) for t in tokens]
    flags = [bool(k) and f for k, f in zip(keys, _flags(keys, vocab))]
    for i, (k, f) in enumerate(zip(keys, flags)):
        if f and (k in INTERRUPT_WORDS or (i + 1 < len(flags) and flags[i + 1]) or i == len(flags) - 1):
            return " ".join(tokens[i:]).strip(" ,.")
    return ""

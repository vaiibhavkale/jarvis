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

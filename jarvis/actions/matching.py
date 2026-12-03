"""Fuzzy matching of spoken names against apps, windows and controls."""
from __future__ import annotations

import re
from typing import TypeVar

from rapidfuzz import fuzz

T = TypeVar("T")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+#. ]", " ", s.lower())).strip()


def score(query: str, candidate: str) -> float:
    q, c = norm(query), norm(candidate)
    if not q or not c:
        return 0.0
    if q == c:
        return 100.0
    q_words, c_words = q.split(), c.split()
    # Every spoken word is a whole word of the name ("chrome" in "google chrome"): strong match,
    # shorter names win so "word" prefers "Word" over "WordPad".
    if all(w in c_words for w in q_words):
        return 96.0 - min(6.0, (len(c) - len(q)) * 0.15)
    if c.startswith(q) or q.startswith(c):
        return 90.0 - min(6.0, abs(len(c) - len(q)) * 0.2)
    # Initials: "vs code" -> "Visual Studio Code"
    initials = "".join(w[0] for w in c_words)
    if len(q_words) >= 2 and len(q_words[0]) <= 3 and initials.startswith(q_words[0]) and \
            all(w in c_words for w in q_words[1:]):
        return 92.0
    # Speech errors ("crome", "note pad"): character-level similarity, spaces ignored.
    squashed = fuzz.ratio(q.replace(" ", ""), c.replace(" ", ""))
    return max(squashed, fuzz.token_sort_ratio(q, c), fuzz.WRatio(q, c) * 0.85)


def best(query: str, choices: dict[str, T], cutoff: float = 75) -> T | None:
    """`choices` maps a display name to an object; returns the best object or None."""
    top, top_score = None, 0.0
    for name, obj in choices.items():
        s = score(query, name)
        if s > top_score:
            top, top_score = obj, s
    return top if top_score >= cutoff else None


def best_window(query: str, windows: list, cutoff: float = 70):
    """Match against window titles and process names ('chrome' -> 'Inbox - Gmail - Google Chrome')."""
    q = norm(query)
    top, top_score = None, 0.0
    for w in windows:
        title, proc = norm(w.title), norm(w.process)
        s = 0.0
        if q and (q == proc or q in title.split(" - ")):
            s = 100.0
        elif q and re.search(rf"\b{re.escape(q)}\b", title):
            s = 92.0
        else:
            parts = [p for p in title.split(" - ") if p] + ([proc] if proc else [])
            s = max((score(q, p) for p in parts), default=0.0)
            s = max(s, fuzz.partial_ratio(q, title) * 0.85)
        if s > top_score:
            top, top_score = w, s
    return top if top_score >= cutoff else None

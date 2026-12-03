"""Tiny thread-safe event bus between the engine and the UI."""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable

log = logging.getLogger("jarvis.events")

# Event names used across the app:
#   state      {"state": "asleep" | "listening" | "thinking" | "acting" | "speaking" | "muted" | "dictating"}
#   heard      {"text": str, "accepted": bool}
#   reply      {"text": str}
#   action     {"tool": str, "args": dict, "ok": bool, "message": str}
#   status     {"text": str}            startup / background notices


class Bus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callable[[dict], Any]]] = defaultdict(list)
        self._lock = threading.Lock()

    def on(self, event: str, fn: Callable[[dict], Any]) -> None:
        with self._lock:
            self._subs[event].append(fn)

    def emit(self, event: str, **data) -> None:
        with self._lock:
            subs = list(self._subs[event]) + list(self._subs["*"])
        for fn in subs:
            try:
                fn({"event": event, **data})
            except Exception:  # a broken listener must never take the engine down
                log.exception("event listener failed for %s", event)

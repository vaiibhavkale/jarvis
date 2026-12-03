"""How Jarvis talks.

"jarvis" is the default voice: brief, courteous, a little dry, addresses you as "sir"
(or whatever `address` is set to in config.toml). "plain" says the bare facts and is
what the tests use.
"""
from __future__ import annotations

import datetime as dt
import random
import re

_WAKE = ["Yes, {a}?", "At your service, {a}.", "{A}?", "I'm listening, {a}.", "Go ahead, {a}."]
_THANKS = ["My pleasure, {a}.", "Always, {a}.", "Of course, {a}.", "Happy to help, {a}."]
_SLEEP = ["I'll be here, {a}.", "Standing by, {a}.", "Very good, {a}."]
_UNKNOWN = ["I'm afraid I didn't follow that, {a}. I heard: {heard}.",
            "Apologies, {a}, that one is beyond me. I heard: {heard}.",
            "I didn't catch that, {a}. I heard: {heard}."]
_HOW = ["All systems functional, {a}.", "Running smoothly, {a}. Ready when you are.",
        "Never better, {a}. What do you need?"]
_JOKES = [
    "I would tell you a joke about UDP, {a}, but you might not get it.",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "There are ten kinds of people, {a}: those who understand binary, and those who don't.",
    "I asked the computer for a joke about memory. It forgot.",
    "A SQL query walks into a bar, approaches two tables and asks: may I join you?",
]
_WORKING = ["One moment, {a}.", "On it, {a}.", "Right away, {a}.", "Let me do that, {a}."]
_ACK = ["Right away, {a}.", "Certainly, {a}.", "On it, {a}.", "As you wish, {a}.", "Consider it done, {a}."]
# Confirmations that get an occasional ", sir".
_SOFTEN = re.compile(r"^(Opening|Searching|Timer set|Screenshot saved|Shutting down|Restarting|Hibernating)\b")


class Persona:
    def __init__(self, cfg) -> None:
        self.name = cfg.name
        self.plain = getattr(cfg, "persona", "jarvis") == "plain"
        self.address = (getattr(cfg, "address", "sir") or "").strip()

    def _fill(self, text: str, **kw) -> str:
        a = self.address
        out = text.format(a=a, A=a.capitalize() if a else "Yes", **kw)
        if not a:                                  # no form of address: tidy the gaps it leaves
            out = re.sub(r"\s*,\s*([.?!])", r"\1", out)
            out = re.sub(r",\s*,", ",", out).replace(" ,", ",")
            out = re.sub(r"^\s*,\s*", "", out)
            out = out[:1].upper() + out[1:]
        return out

    def _pick(self, options: list[str], **kw) -> str:
        return self._fill(random.choice(options), **kw)

    # -- stock lines
    def wake(self) -> str:
        return "Yes?" if self.plain else self._pick(_WAKE)

    def wake_lines(self) -> list[str]:
        """Every line `wake()` can return, so they can be synthesised ahead of time."""
        return ["Yes?"] if self.plain else [self._fill(w) for w in _WAKE]

    def working(self) -> str:
        """Said when a request is taking a moment, so the silence is not mistaken for not having heard."""
        return "One moment." if self.plain else self._pick(_WORKING)

    def stock_lines(self) -> list[str]:
        """Short replies worth synthesising ahead of time."""
        if self.plain:
            return []
        return [self._fill(x) for x in _ACK + _THANKS + _SLEEP + _WORKING] + [self.online()]

    def part_of_day(self) -> str:
        hour = dt.datetime.now().hour
        return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"

    def online(self) -> str:
        if self.plain:
            return f"{self.name} online."
        return self._fill(f"Good {self.part_of_day()}, {{a}}. {self.name} online and ready.")

    def greeting(self) -> str:
        if self.plain:
            return f"Good {self.part_of_day()}. What do you need?"
        return self._fill(f"Good {self.part_of_day()}, {{a}}. What can I do for you?")

    def thanks(self) -> str:
        return "You're welcome." if self.plain else self._pick(_THANKS)

    def sleep(self) -> str:
        return "" if self.plain else self._pick(_SLEEP)

    def how_are_you(self) -> str:
        return "All good. What do you need?" if self.plain else self._pick(_HOW)

    def joke(self) -> str:
        return self._fill(random.choice(_JOKES)) if not self.plain else _JOKES[1]

    def who(self) -> str:
        if self.plain:
            return f"I'm {self.name}, your assistant. Everything I hear stays on this computer."
        return self._fill(f"I am {self.name}, {{a}}. I run this computer for you: apps, windows, messages, "
                          "searches and whatever is on screen. Everything I hear stays on this machine.")

    def unknown(self, heard: str) -> str:
        if self.plain:
            return f"I heard: {heard}. I don't know that one."
        return self._pick(_UNKNOWN, heard=heard)

    def ack(self) -> str:
        """Spoken when an action succeeded but has nothing to report (window switched, key pressed)."""
        return "" if self.plain else self._pick(_ACK)

    def looking_up(self, what: str) -> str:
        return f"Searching for {what}." if self.plain else self._fill("Let me pull that up, {a}.")

    # -- results
    def polish(self, message: str, ok: bool = True) -> str:
        """Dress a tool's plain result in Jarvis's manner."""
        if self.plain or not message or not self.address:
            return message
        if not ok:
            if message.startswith(("I couldn't", "I can't", "I don't")):
                return self._fill("I'm sorry, {a}. ") + message
            return message
        if _SOFTEN.match(message) and message.endswith(".") and random.random() < 0.6:
            first, sep, rest = message.partition(". ")
            first = first.rstrip(".")
            return f"{first}, {self.address}." + (" " + rest if sep else "")
        return message

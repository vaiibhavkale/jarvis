"""How Jarvis talks.

"jarvis" is the default voice: brief, courteous, a little dry, addresses you as "sir"
(or whatever `address` is set to in config.toml). "plain" says the bare facts and is
what the tests use.
"""
from __future__ import annotations

import datetime as dt
import random
import re

# Indian English: warm, simple and direct, the way people actually talk in India. No butler English.
_WAKE = ["Yes {a}?", "Yes {a}, tell me.", "Haan {a}?", "Ji {a}, tell me.", "I'm listening, {a}."]
_THANKS = ["Welcome, {a}.", "No problem, {a}.", "Anytime, {a}.", "Happy to help, {a}."]
_SLEEP = ["Okay {a}, call me when you need me.", "I'm here only, {a}.", "Okay {a}."]
_UNKNOWN = ["Sorry {a}, I didn't get that. I heard: {heard}.",
            "Sorry {a}, can you say that once more? I heard: {heard}.",
            "I didn't understand, {a}. I heard: {heard}."]
_HOW = ["I'm good, {a}. Everything is working fine.", "All good, {a}. Tell me, what can I do?",
        "Doing great, {a}. What do you need?"]
_JOKES = [
    "I would tell you a joke about UDP, {a}, but you might not get it.",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "There are ten kinds of people, {a}: those who understand binary, and those who don't.",
    "I asked the computer for a joke about memory. It forgot.",
    "A SQL query walks into a bar, approaches two tables and asks: may I join you?",
]
_WORKING = ["One minute, {a}.", "Okay {a}, doing it.", "Just a second, {a}.", "Okay {a}, give me a second."]
_ACK = ["Done, {a}.", "Okay {a}, done.", "Sure {a}.", "Ho gaya, {a}.", "Done it, {a}."]
# The same few lines when the owner has asked to talk in Hindi or Marathi.
_LOCAL = {
    "hindi": {"wake": ["जी सर, बोलिए।", "हाँ सर?"], "working": ["एक मिनट सर।", "जी सर, कर रही हूँ।"],
              "ack": ["हो गया सर।", "जी सर, हो गया।"], "look": ["एक सेकंड सर, देखती हूँ।"],
              "thanks": ["कोई बात नहीं सर।"]},
    "marathi": {"wake": ["हो सर, बोला।", "हां सर?"], "working": ["एक मिनिट सर।", "हो सर, करते आहे."],
                "ack": ["झालं सर.", "हो सर, झालं."], "look": ["एक सेकंद सर, बघते."],
                "thanks": ["काही हरकत नाही सर."]},
}
# Confirmations that get an occasional ", sir".
_SOFTEN = re.compile(r"^(Opening|Searching|Timer set|Screenshot saved|Shutting down|Restarting|Hibernating)\b")


class Persona:
    def __init__(self, cfg) -> None:
        self.name = cfg.name
        self.plain = getattr(cfg, "persona", "jarvis") == "plain"
        self.address = (getattr(cfg, "address", "sir") or "").strip()
        self.language = "english"          # "hindi" / "marathi" when the owner asked to talk in that language

    def _local(self, kind: str) -> str | None:
        lines = _LOCAL.get(self.language, {}).get(kind)
        return random.choice(lines) if lines and not self.plain else None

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
        return "Yes?" if self.plain else self._local("wake") or self._pick(_WAKE)

    def wake_lines(self) -> list[str]:
        """Every line `wake()` can return, so they can be synthesised ahead of time."""
        return ["Yes?"] if self.plain else [self._fill(w) for w in _WAKE]

    def working(self) -> str:
        """Said when a request is taking a moment, so the silence is not mistaken for not having heard."""
        return "One moment." if self.plain else self._local("working") or self._pick(_WORKING)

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
        return "You're welcome." if self.plain else self._local("thanks") or self._pick(_THANKS)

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
        return "" if self.plain else self._local("ack") or self._pick(_ACK)

    def looking_up(self, what: str) -> str:
        return f"Searching for {what}." if self.plain else \
            self._local("look") or self._fill("One second {a}, checking online.")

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

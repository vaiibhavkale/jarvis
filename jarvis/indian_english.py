"""Indian English for the Kokoro voice.

The voice model learned Hindi as well as English, so it can already make the sounds of Indian
English: retroflex ʈ ɖ, dental t d, ʋ, a tapped ɾ and aspiration. It simply never uses them for
English, because its English pronunciations come from an American dictionary.

This turns that dictionary (lexicon-us-en.txt, 178k words) into an Indian English one, once, and
saves it beside the model:
    t d        -> ʈ ɖ       (retroflex: "today" sounds Indian straight away)
    θ ð        -> tʰ d      (dental: "thank" -> t̪ʰæŋk, "the" -> d̪ə)
    w v        -> ʋ
    r          -> tapped ɾ, and always pronounced ("sir" -> sər, "water" -> ʋɔʈəɾ)
    eɪ oʊ      -> eː oː     (pure vowels: "go", "today", "data")
    ʌ ɜ ɚ      -> ə, əɾ     ("but", "sir", "weather")
It also spells out numbers, rupees and degrees so they are read the Indian way.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

log = logging.getLogger("jarvis.indian_english")

LEXICON_NAME = "lexicon-in-en.txt"
VERSION = "# indian-english v1"

_SINGLE = {"t": ["ʈ"], "d": ["ɖ"], "ɾ": ["ʈ"], "ɹ": ["ɾ"], "θ": ["t", "ʰ"], "ð": ["d"], "w": ["ʋ"], "v": ["ʋ"],
           "A": ["e", "ː"], "O": ["o", "ː"], "Q": ["o", "ː"], "ʌ": ["ə"], "ɜ": ["ə"], "ɚ": ["ə", "ɾ"], "ᵻ": ["ɪ"],
           "ᵊ": ["ə"]}
# Words said differently enough in India to be worth writing out (and a few Hindi words people mix in).
_FIXED = {
    "the": "d ə", "a": "ə", "sir": "s ˈ ə ɾ", "ma'am": "m ˈ æ m", "okay": "o ː k ˈ e ː", "ok": "o ː k ˈ e ː",
    "schedule": "ʃ ˈ ɛ ɖ j u ː l", "data": "ɖ ˈ e ː ʈ ə", "route": "ɾ ˈ u ː ʈ", "tomato": "ʈ ə m ˈ a ː ʈ o ː",
    "haan": "h ˈ a ̃ ː", "ji": "ʤ ˈ i ː", "achha": "ˈ ə ʧ ʰ a ː", "acha": "ˈ ə ʧ ʰ a ː", "theek": "ʈ ʰ ˈ i ː k",
    "hai": "h ˈ ɛ ː", "namaste": "n ə m ˈ ə s t e ː", "bas": "b ˈ ə s", "chalo": "ʧ ə l ˈ o ː",
    "bhai": "b ʰ ˈ a ɪ", "arre": "ˈ ə ɾ e ː", "yaar": "j ˈ a ː ɾ", "lakh": "l ˈ a ː k ʰ", "lakhs": "l ˈ a ː k ʰ s",
    "crore": "k ɾ ˈ o ː ɾ", "crores": "k ɾ ˈ o ː ɾ s", "rupees": "ɾ u ː p ˈ i ː z", "rupee": "ɾ u ː p ˈ i ː",
    "pune": "p ˈ u ː ɳ e ː", "mumbai": "m ˈ ʊ m b ə ɪ", "jarvis": "ʤ ˈ a ː ɾ ʋ ɪ s",
}


def indian(word: str, phones: list[str]) -> list[str]:
    """One word's American pronunciation, said the Indian way."""
    out: list[str] = []
    for p in phones:
        if p == "ɑ":                                     # "hot" -> hɔʈ, "father" -> faːd̪ər
            out += ["ɔ"] if "o" in word else ["a", "ː"]
        else:
            out += _SINGLE.get(p, [p])
    return out


def build(models_dir: Path) -> Path | None:
    """Write lexicon-in-en.txt next to the American one (once; about two seconds)."""
    src, dst = models_dir / "lexicon-us-en.txt", models_dir / LEXICON_NAME
    try:
        if dst.exists() and dst.read_text(encoding="utf-8").startswith(VERSION):
            return dst
    except OSError:
        pass
    if not src.exists():
        return None
    lines = [VERSION]
    seen = set()
    with open(src, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 2 or parts[0] in seen:
                continue
            word = parts[0]
            seen.add(word)
            fixed = _FIXED.get(word.lower())
            phones = fixed.split() if fixed else indian(word.lower(), parts[1:])
            lines.append(word + " " + " ".join(phones))
    for word, fixed in _FIXED.items():
        if word not in seen:
            lines.append(word + " " + fixed)
    tmp = dst.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(dst)
    log.info("built the Indian English pronunciation list (%d words)", len(lines) - 1)
    return dst


# ------------------------------------------------------------------------------- numbers
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen " \
        "sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _below_thousand(n: int) -> str:
    words = []
    if n >= 100:
        words.append(_ONES[n // 100] + " hundred")
        n %= 100
        if n:
            words.append("and")
    if n >= 20:
        words.append(_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
    elif n or not words:
        words.append(_ONES[n])
    return " ".join(words)


def say_number(n: int) -> str:
    """Indian numbering: 1,25,000 -> one lakh twenty five thousand."""
    if n < 0:
        return "minus " + say_number(-n)
    if n < 1000:
        return _below_thousand(n)
    parts = []
    for size, name in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand")):
        if n >= size:
            parts.append(say_number(n // size) + " " + name)
            n %= size
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def _decimal(m: re.Match) -> str:
    whole, frac = m.group(1).replace(",", ""), m.group(2)
    if len(whole) > 15:
        return m.group(0)
    out = say_number(int(whole))
    if frac:
        out += " point " + " ".join(_ONES[int(d)] for d in frac)
    return out


def _pairs(n: int) -> str:
    """Years and model numbers: 2026 -> twenty twenty six, 5060 -> fifty sixty, 2005 -> two thousand five."""
    hi, lo = divmod(n, 100)
    if lo == 0 and hi % 10 == 0 or 2000 <= n <= 2009:
        return say_number(n)
    if lo == 0:
        return say_number(hi) + " hundred"
    return say_number(hi) + " " + (say_number(lo) if lo >= 10 else "oh " + _ONES[lo])


def spell_out(text: str) -> str:
    """Numbers, money and units as words, so the voice reads them the Indian way."""
    t = text
    t = re.sub(r"(\d)\s*°\s*C\b", r"\1 degrees", t)
    t = re.sub(r"(\d)\s*°", r"\1 degrees", t)
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    t = re.sub(r"(\d)\s*km/h\b", r"\1 kilometres per hour", t)
    amount = r"(\d[\d,]*)(?:\.(\d+))?"
    t = re.sub(r"(?:₹|\bRs\.?|\bINR)\s*" + amount, lambda m: _decimal(m) + " rupees", t)
    t = re.sub(r"\$\s*" + amount, lambda m: _decimal(m) + " dollars", t)
    t = re.sub(amount + r"\s*(?=rupees|dollars|percent|degrees|crore|lakh)", lambda m: _decimal(m) + " ", t)
    t = re.sub(r"(?<![\d,.])(\d{4})(?!\d|,\d|\.\d)", lambda m: _pairs(int(m.group(1))), t)   # 2026, RTX 5060
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*(am|pm|AM|PM)?\b",
               lambda m: f"{say_number(int(m.group(1)))} {'o clock' if m.group(2) == '00' else say_number(int(m.group(2)))}"
                         + (f" {m.group(3).upper()[0]} M" if m.group(3) else ""), t)
    t = re.sub(r"\b(\d[\d,]*)(?:\.(\d+))?\b", _decimal, t)
    return t

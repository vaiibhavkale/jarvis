"""Keeps garbled text out of Jarvis's ears and mouth.

Going out (what the model writes, before it is spoken or shown):
  - hidden reasoning (<think> ... </think>) and chat-template tokens (<|im_end|>, <end_of_turn>)
  - tool-call markup a model sometimes writes as text instead of calling the tool
  - markdown (**bold**, # headings, bullets, `code`, [links](...)), code blocks, emoji
  - bare web addresses (read as their site name), stray runs of another script, repeated words

Coming in (what speech recognition heard):
  - stutters and false starts: "can you can you ple can you please open" -> "can you please open"
  - filler: "uh", "um", "hmm"
  - noise that is not a request at all: only filler, a word looping, known recognizer hallucinations
"""
from __future__ import annotations

import re
import unicodedata

# ----------------------------------------------------------------------------- outgoing text
_THINK = re.compile(r"<think>.*?(?:</think>|$)|<thinking>.*?(?:</thinking>|$)|<reasoning>.*?(?:</reasoning>|$)",
                    re.S | re.I)
_THINK_TAIL = re.compile(r"^.*?</think>", re.S | re.I)          # a reply that starts mid-thought
_SPECIAL = re.compile(r"<\|[^|>]{1,40}\|>|</?(?:start_of_turn|end_of_turn|eos|bos|s)>|\[/?INST\]", re.I)
_TOOL_TEXT = re.compile(r"<tool_call>.*?(?:</tool_call>|$)|<function=.*?(?:</function>|$)|"
                        r"```tool_code.*?(?:```|$)", re.S | re.I)
_FENCE = re.compile(r"```.*?(?:```|$)", re.S)
_LINK = re.compile(r"\[([^\]\n]{1,120})\]\((?:[^)\s]+)\)")
_URL = re.compile(r"\bhttps?://(?:www\.)?([\w-]+(?:\.[\w-]+)*)[^\s)\]]*", re.I)
_WWW = re.compile(r"\bwww\.([\w-]+(?:\.[\w-]+)+)[^\s)\]]*", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•●]|\d{1,2}[.)])\s+", re.M)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_EMPHASIS = re.compile(r"(\*{1,3}|_{2,3}|~~)(?=\S)(.+?)(?<=\S)\1")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}.*$", re.M)
_REPEAT_WORD = re.compile(r"\b(\w+)(?:\s+\1\b){2,}", re.I)      # "the the the" -> "the"
_SPACES = re.compile(r"[ \t ]+")
_KEEP_SYMBOLS = set("₹$€£%°@&+-=/:;,.!?'\"()")


def _script_ok(ch: str) -> bool:
    """Latin letters, digits, punctuation and the few symbols worth saying; Devanagari too (Hindi words)."""
    if ch.isascii():
        return ch.isprintable() or ch in "\n\t"
    if ch in _KEEP_SYMBOLS:
        return True
    cat = unicodedata.category(ch)
    if cat.startswith("L"):
        name = unicodedata.name(ch, "")
        return name.startswith(("LATIN", "DEVANAGARI"))
    if cat.startswith(("N", "P")):
        return cat != "Po" or ch in "\u2026\u2019\u2018\u201c\u201d\u0964\u0965"
    if cat in ("Mn", "Mc"):                       # Devanagari vowel signs
        return "DEVANAGARI" in unicodedata.name(ch, "")
    if cat == "Zs":
        return True
    return False                                   # emoji, box drawing, CJK, control characters


def for_display(text: str) -> str:
    """Model output fit for the conversation window: no reasoning, template tokens or tool markup."""
    if not text:
        return ""
    t = _THINK.sub(" ", text)
    if "</think>" in t.lower():
        t = _THINK_TAIL.sub(" ", t)
    t = _SPECIAL.sub(" ", t)
    t = _TOOL_TEXT.sub(" ", t)
    t = t.replace("<silent>", "")
    return t.strip()


def for_speech(text: str) -> str:
    """Model output fit to be read aloud: plain sentences only."""
    t = for_display(text)
    if not t:
        return ""
    t = _FENCE.sub(" I have put the code in the chat window. ", t) if "```" in t else t
    t = _LINK.sub(r"\1", t)
    t = _URL.sub(lambda m: m.group(1), t)
    t = _WWW.sub(lambda m: m.group(1), t)
    t = re.sub(r"</?[a-zA-Z][^<>]{0,40}>", " ", t)          # stray html tags
    t = _TABLE_RULE.sub(" ", t)
    t = _HEADING.sub("", t)
    t = _BULLET.sub("", t)
    for _ in range(2):
        t = _EMPHASIS.sub(r"\2", t)
    t = t.replace("`", "").replace("*", "").replace("#", " ").replace("|", ", ").replace("_", " ")
    t = t.replace("—", ", ").replace("–", "-").replace("…", "...")
    t = "".join(ch if _script_ok(ch) else " " for ch in t)
    t = _REPEAT_WORD.sub(r"\1", t)
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    out = ""
    for ln in lines:                               # lines become sentences
        out += (" " if out else "") + ln
        if not ln.endswith((".", "!", "?", ":", ",", ";", "\u0964")):
            out += "."
    out = _SPACES.sub(" ", out)
    out = re.sub(r"\s+([,.!?;:])", r"\1", out)
    out = re.sub(r"([,.!?;:])(?:\s*[,;:])+", r"\1", out)
    out = re.sub(r"\.{2,}(?!\.)", ".", out) if "..." not in out else out
    out = re.sub(r"^[\s,.;:!?-]+", "", out)
    return out.strip()


class StreamCleaner:
    """for_display() for text that arrives in small pieces.

    Hidden reasoning, tool markup and code blocks may be split across pieces; anything that
    could still turn into one of them is held back until it is clear."""
    _OPEN = {"<think>": "</think>", "<thinking>": "</thinking>", "<reasoning>": "</reasoning>",
             "<tool_call>": "</tool_call>", "```": "```"}

    def __init__(self) -> None:
        self._buf = ""
        self._inside: str | None = None    # closing tag we are waiting for
        self.code: list[str] = []          # code blocks taken out of the spoken stream

    def feed(self, piece: str) -> str:
        self._buf += piece
        out = []
        while self._buf:
            if self._inside is not None:
                end = self._buf.find(self._inside)
                if end < 0:                            # still inside: drop it, keep a possible half closing tag
                    cut = max(0, len(self._buf) - (len(self._inside) - 1))
                    if self._inside == "```":
                        self.code.append(self._buf[:cut])
                    self._buf = self._buf[cut:]
                    break
                if self._inside == "```":
                    self.code.append(self._buf[:end])
                self._buf = self._buf[end + len(self._inside):]
                self._inside = None
                continue
            lt = min([i for i in (self._buf.find("<"), self._buf.find("`")) if i >= 0], default=-1)
            if lt < 0:
                out.append(self._buf)
                self._buf = ""
                break
            out.append(self._buf[:lt])
            self._buf = self._buf[lt:]
            low = self._buf.lower()
            opened = next((tag for tag in self._OPEN if low.startswith(tag)), None)
            if opened:
                self._inside = self._OPEN[opened]
                self._buf = self._buf[len(opened):]
                if opened == "```":
                    out.append(" ")
                continue
            if low.startswith("<silent>"):
                self._buf = self._buf[8:]
                continue
            if any(tag.startswith(low) for tag in (*self._OPEN, "<silent>")) or (low.startswith("<|") and "|>" not in low):
                break                                  # might still become a tag: wait for more
            special = _SPECIAL.match(self._buf)
            if special:
                self._buf = self._buf[special.end():]
                continue
            if low.startswith("</think>"):             # the model started mid-thought
                out.clear()
                self._buf = self._buf[8:]
                continue
            out.append(self._buf[0])
            self._buf = self._buf[1:]
        return "".join(out).replace("<silent>", "")

    def flush(self) -> str:
        rest = "" if self._inside else self._buf
        self._buf = ""
        return for_display(rest)


# ----------------------------------------------------------------------------- incoming speech
_FILLER = {"uh", "um", "umm", "uhh", "uhm", "hmm", "hm", "mm", "mmm", "mhm", "ah", "ahh", "er", "erm", "eh", "huh"}
_HALLUCINATIONS = re.compile(r"^(?:thanks? (?:you )?for watching|please subscribe|subscribe to (?:my|the) channel|"
                             r"like and subscribe|subtitles by.*|\.+)$", re.I)
_WORD = re.compile(r"[\w'’-]+", re.U)


def _norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word.lower())


def tidy_transcript(text: str) -> str:
    """Remove filler words, stutters and false starts, keeping the speaker's own words otherwise."""
    words = [w for w in (text or "").split() if _norm(w) not in _FILLER]
    words = [re.sub(r"^[,.;:]+", "", w) for w in words]
    words = [w for w in words if w]
    changed = True
    while changed:
        changed = False
        keys = [_norm(w) for w in words]
        # repeated phrase: "can you can you" -> "can you"
        for n in (4, 3, 2, 1):
            for i in range(len(words) - 2 * n + 1):
                if keys[i:i + n] == keys[i + n:i + 2 * n] and all(keys[i:i + n]) and \
                        not (n == 1 and keys[i] in ("very", "really", "bye", "no", "ha", "so", "that", "had")):
                    del words[i:i + n]
                    changed = True
                    break
            if changed:
                break
        if changed:
            continue
        # false start: "can you ple can you please" -> "can you please"
        for i, k in enumerate(keys):
            for gap in (1, 2, 3, 4):
                j = i + gap
                if j >= len(keys) or len(k) < 2 or not keys[j].startswith(k) or len(keys[j]) <= len(k):
                    continue
                lead = gap - 1
                if i - lead < 0 or keys[i - lead:i] != keys[j - lead:j]:
                    continue
                del words[i - lead:i + 1]
                changed = True
                break
            if changed:
                break
    out = " ".join(words)
    out = re.sub(r"\s+([,.!?])", r"\1", out)
    out = re.sub(r"^[,.;:\s]+", "", out)
    return out[:1].upper() + out[1:] if out and text[:1].isupper() else out


def is_noise(text: str) -> bool:
    """True when a transcript is not something a person meant as words: filler, a looping word,
    a known recognizer hallucination, or mostly characters from no language."""
    t = (text or "").strip()
    if not t:
        return True
    words = [_norm(w) for w in _WORD.findall(t)]
    words = [w for w in words if w]
    if not words:
        return True
    if all(w in _FILLER for w in words):
        return True
    if _HALLUCINATIONS.match(t.strip(" .!?")):
        return True
    letters = [ch for ch in t if ch.isalpha()]
    if letters and sum(1 for ch in letters if not _script_ok(ch)) / len(letters) > 0.3:
        return True
    if len(words) >= 4:
        top = max(words.count(w) for w in set(words))
        if top / len(words) > 0.6:
            return True
    return False

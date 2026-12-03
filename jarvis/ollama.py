"""Ollama's own chat API (/api/chat), used for every local model call.

Why not the OpenAI-compatible endpoint (/v1)? It cannot set the context size, so the model runs
with whatever the Ollama app is set to: too small and every request fails ("the prompt is longer
than the context length"), too large and the cache no longer fits on the graphics card and the
model slows to a crawl. Here each model gets a fixed, sensible context, is kept loaded between
requests, and thinking (hidden reasoning before the answer) is switched off for speed.

Every call streams, so the first words can be spoken while the rest is still being written, and
a call can be abandoned part-way (the owner interrupted).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.error
import urllib.request

from .clean import StreamCleaner, for_display

log = logging.getLogger("jarvis.ollama")

BASE = "http://127.0.0.1:11434"
KEEP_ALIVE = "30m"           # how long a model stays loaded on the graphics card after its last request
DEFAULT_CONTEXT = 16384      # tokens. Plenty for Jarvis (the tools and a screen listing are ~6-9k) and fits in VRAM
_NO_THINK: set[str] = set()  # models that reject the "think" switch: it is left out for them
_lock = threading.Lock()


class OllamaError(Exception):
    """HTTP-like failure: .code is the HTTP status (0 = could not connect), str(e) the reason."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _messages(system: str, transcript: list) -> list[dict]:
    """The neutral transcript (see brain.py) as Ollama chat messages."""
    out = [{"role": "system", "content": system}] if system else []
    for kind, data in transcript:
        if kind in ("user", "assistant"):
            out.append({"role": kind, "content": data})
        elif kind == "calls":
            out.append({"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": c["name"], "arguments": c["args"] if isinstance(c["args"], dict) else {}}}
                for c in data]})
        elif kind == "results":
            for c, text in data:
                out.append({"role": "tool", "content": text, "tool_name": c["name"]})
    return out


_TEXT_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|$)", re.S)


def calls_in_text(text: str, tool_names: set[str]) -> list[dict]:
    """Small models sometimes write a tool call as text instead of making it. Recover those."""
    found = []
    candidates = [m.group(1) for m in _TEXT_CALL.finditer(text or "")]
    stripped = (text or "").strip()
    if not candidates and stripped.startswith("{") and stripped.endswith("}"):
        candidates = [stripped]
    for raw in candidates:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        name = data.get("name") or (data.get("function") or {}).get("name")
        args = data.get("arguments", data.get("parameters", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if name in tool_names:
            found.append({"id": "", "name": name, "args": args if isinstance(args, dict) else {}, "raw": None,
                          "by": "ollama"})
    return found


def chat(model: str, system: str, transcript: list, tools: list[dict] | None = None, on_text=None,
         timeout: float = 90.0, context: int = DEFAULT_CONTEXT, keep_alive: str = KEEP_ALIVE,
         cancel: threading.Event | None = None, temperature: float | None = None,
         max_tokens: int | None = None) -> tuple[str, list[dict]]:
    """One streamed chat turn. Returns (clean text, tool calls). `on_text` gets clean text as it comes."""
    body: dict = {"model": model, "messages": _messages(system, transcript), "stream": True,
                  "keep_alive": keep_alive, "options": {"num_ctx": int(context)}}
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    if temperature is not None:
        body["options"]["temperature"] = temperature
    if max_tokens:
        body["options"]["num_predict"] = int(max_tokens)
    if model not in _NO_THINK:
        body["think"] = False
    try:
        return _stream(body, on_text, timeout, cancel, {t["name"] for t in tools or []})
    except OllamaError as e:
        if e.code == 400 and "think" in str(e).lower() and "think" in body:
            log.info("%s does not take the think switch; calling it without", model)
            with _lock:
                _NO_THINK.add(model)
            body.pop("think")
            return _stream(body, on_text, timeout, cancel, {t["name"] for t in tools or []})
        raise


def _stream(body: dict, on_text, timeout: float, cancel, tool_names: set[str]) -> tuple[str, list[dict]]:
    req = urllib.request.Request(BASE + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    cleaner = StreamCleaner()
    raw, calls = [], []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for line in r:
                if cancel is not None and cancel.is_set():
                    break                                    # the owner interrupted: stop reading
                line = line.strip()
                if not line:
                    continue
                chunk = json.loads(line.decode("utf-8", "replace"))
                if chunk.get("error"):
                    raise OllamaError(500, str(chunk["error"])[:300])
                msg = chunk.get("message") or {}
                piece = msg.get("content") or ""
                if piece:
                    raw.append(piece)
                    shown = cleaner.feed(piece)
                    if shown and on_text is not None:
                        on_text(shown)
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    args = fn.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {}
                    calls.append({"id": tc.get("id", ""), "name": fn.get("name", ""),
                                  "args": args if isinstance(args, dict) else {}, "raw": None, "by": "ollama"})
                if chunk.get("done"):
                    break
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail).get("error", detail)
        except (json.JSONDecodeError, AttributeError):
            pass
        raise OllamaError(e.code, " ".join(str(detail).split())[:300]) from None
    except (urllib.error.URLError, ConnectionError) as e:
        raise OllamaError(0, f"cannot reach Ollama ({getattr(e, 'reason', e)})") from None
    tail = cleaner.flush()
    if tail and on_text is not None:
        on_text(tail)
    text = "".join(raw)
    if not calls and tool_names:
        calls = calls_in_text(text, tool_names)
    return for_display(text), calls


def warm(model: str, context: int = DEFAULT_CONTEXT, keep_alive: str = KEEP_ALIVE, timeout: float = 120.0) -> bool:
    """Load a model onto the graphics card now, with the same context the chats use (a different
    context would make Ollama load it a second time), so the first request is answered at once."""
    body = {"model": model, "keep_alive": keep_alive, "options": {"num_ctx": int(context)}}
    try:
        req = urllib.request.Request(BASE + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return True
    except Exception as e:
        log.info("could not preload %s: %s", model, e)
        return False


def installed(timeout: float = 3.0) -> list[str] | None:
    """Names of the models Ollama has, or None if Ollama is not running."""
    try:
        with urllib.request.urlopen(BASE + "/api/tags", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return None


def loaded(timeout: float = 3.0) -> list[dict]:
    """Models in memory right now, with how much of each sits on the graphics card."""
    try:
        with urllib.request.urlopen(BASE + "/api/ps", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return [{"name": m.get("name"), "vram": m.get("size_vram", 0), "size": m.get("size", 0),
                 "context": m.get("context_length")} for m in data.get("models", [])]
    except Exception:
        return []

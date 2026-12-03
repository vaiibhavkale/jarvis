"""LLM router: handles phrasing the direct matcher does not understand.

Talks to any OpenAI-compatible server running on this machine (LM Studio,
llama.cpp server, Ollama). Entirely optional: if no server answers, Jarvis
simply says it did not understand.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request

from ..actions.tools import TOOLS
from .parser import Intent

log = logging.getLogger("jarvis.router")

SYSTEM = """You turn one spoken request into tool calls for a Windows voice assistant.
Reply with JSON only, in this shape:
{"actions": [{"tool": "<name>", "args": {...}}], "say": "<short spoken reply, or empty>"}

Rules:
- Use only the tools listed below, with only the listed arguments.
- Use as few actions as possible, at most 4, in the order they should happen.
- If the request is a simple question you can answer in one or two sentences, answer in "say" with no actions.
- If it cannot be done with these tools, leave "actions" empty and say so briefly in "say".
- Never invent tools. Never put explanations outside the JSON.

Tools:
{tools}
"""


def _tool_lines() -> str:
    lines = []
    for t in TOOLS.values():
        if not t.llm:
            continue
        args = ", ".join(f"{k} ({v})" for k, v in t.params.items()) or "no arguments"
        lines.append(f"- {t.name}: {t.description} Args: {args}")
    return "\n".join(lines)


def _schema() -> dict:
    names = [t.name for t in TOOLS.values() if t.llm]
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "assistant_actions", "strict": True,
            "schema": {
                "type": "object", "additionalProperties": False, "required": ["actions", "say"],
                "properties": {
                    "say": {"type": "string"},
                    "actions": {"type": "array", "maxItems": 4, "items": {
                        "type": "object", "additionalProperties": False, "required": ["tool", "args"],
                        "properties": {"tool": {"type": "string", "enum": names},
                                       "args": {"type": "object"}}}},
                },
            },
        },
    }


def _coerce(value, hint: str):
    if isinstance(value, str):
        v = value.strip()
        if v.lower() in ("true", "false") and "true" in hint.lower():
            return v.lower() == "true"
        if re.fullmatch(r"-?\d+", v) and any(w in hint for w in ("percent", "seconds", "0-100", "1-20")):
            return int(v)
    return value


def validate(payload: dict) -> tuple[list[Intent], str]:
    """Keep only well-formed calls to tools the LLM is allowed to use."""
    intents: list[Intent] = []
    for a in (payload.get("actions") or [])[:4]:
        if not isinstance(a, dict):
            continue
        tool = TOOLS.get(str(a.get("tool", "")))
        if tool is None or not tool.llm:
            log.warning("router proposed unknown tool: %r", a.get("tool"))
            continue
        raw = a.get("args") if isinstance(a.get("args"), dict) else {}
        args = {k: _coerce(v, tool.params[k]) for k, v in raw.items()
                if k in tool.params and v not in (None, "")}
        intents.append(Intent(tool.name, args, source="llm"))
    say = payload.get("say")
    return intents, say.strip() if isinstance(say, str) else ""


class Router:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.base: str | None = None
        self.model: str | None = None
        self._checked = float("-inf")

    def _get(self, url: str, timeout: float):
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def available(self, force: bool = False) -> bool:
        if not self.cfg.llm_enabled:
            return False
        if self.base and not force and time.monotonic() - self._checked < 60:
            return True
        if not force and not self.base and time.monotonic() - self._checked < 20:
            return False
        self._checked = time.monotonic()
        self.base = self.model = None
        for base in self.cfg.llm_endpoints:
            try:
                data = self._get(base.rstrip("/") + "/models", timeout=1.0)
                models = [m.get("id") for m in data.get("data", []) if m.get("id")]
                chat = [m for m in models if "embed" not in m.lower()]
                if not chat:
                    continue
                self.base = base.rstrip("/")
                self.model = self.cfg.llm_model or chat[0]
                log.info("LLM router using %s (%s)", self.base, self.model)
                return True
            except Exception:
                continue
        return False

    def _chat(self, messages: list[dict], structured: bool) -> str:
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": 300}
        if structured:
            body["response_format"] = _schema()
        req = urllib.request.Request(self.base + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.cfg.llm_timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data["choices"][0]["message"].get("content") or ""

    def route(self, text: str, windows: list[str] | None = None) -> tuple[list[Intent], str]:
        """Returns (intents, spoken reply). Raises on transport failure."""
        system = SYSTEM.replace("{tools}", _tool_lines())
        user = f"Request: {text}"
        if windows:
            user += "\nOpen windows: " + "; ".join(w[:60] for w in windows[:8])
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            content = self._chat(messages, structured=True)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 422):
                raise
            content = self._chat(messages, structured=False)   # server without JSON-schema support
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            return [], ""
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            log.warning("router returned invalid JSON: %.200s", content)
            return [], ""
        intents, say = validate(payload)
        for i in intents:
            i.raw = text
        return intents, say

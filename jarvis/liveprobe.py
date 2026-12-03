"""Connection test for real-time voice ("live mode") services. Part of test-brain.bat.

Opens a streaming session with OpenAI's Realtime API, sends
one typed sentence, and records which kinds of messages come back (never the audio itself,
never the keys) to logs/live-test.json. It tells us whether a live mode can be built on
it with the saved key, and what it would talk like on the wire.
"""
from __future__ import annotations

import json
import time

from .config import LOGS_DIR

OPENAI_WS = "wss://api.openai.com/v1/realtime?model="
OPENAI_LIVE_MODELS = ["gpt-realtime-2.1-mini", "gpt-realtime-mini"]
TOOL = {"name": "open", "description": "Open an app by name.",
        "parameters": {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]}}


def _summary(raw) -> dict:
    """What a server message is, without its bulk: keys, sizes, short strings."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return {"binary_bytes": len(raw)}
    try:
        msg = json.loads(raw)
    except Exception:
        return {"text": str(raw)[:300]}

    def shrink(v, depth=0):
        if isinstance(v, dict):
            return {k: shrink(x, depth + 1) for k, x in list(v.items())[:14]} if depth < 6 else "{...}"
        if isinstance(v, list):
            return [shrink(x, depth + 1) for x in v[:3]] + ([f"... {len(v)} items"] if len(v) > 3 else [])
        if isinstance(v, str) and len(v) > 160:
            return f"<{len(v)} characters>"
        return v
    return shrink(msg)


def _session(url: str, headers: dict, opening: list[dict], follow_up) -> dict:
    """Connect, send `opening`, collect replies for a few seconds; `follow_up(messages)` may return more to send."""
    from websockets.sync.client import connect
    out: dict = {"url": url.split("?")[0], "auth": sorted(headers) or ["key in address"], "messages": []}
    started = time.perf_counter()
    try:
        with connect(url, additional_headers=headers, open_timeout=12, max_size=None) as ws:
            out["connected_in"] = round(time.perf_counter() - started, 2)
            for message in opening:
                ws.send(json.dumps(message))
            replied = False
            deadline = time.perf_counter() + 14
            while time.perf_counter() < deadline and len(out["messages"]) < 60:
                try:
                    raw = ws.recv(timeout=3)
                except TimeoutError:
                    if out["messages"]:
                        break
                    continue
                except Exception as e:                 # the service closed the session
                    out["closed"] = f"{type(e).__name__}: {e}"[:300]
                    if out["messages"]:
                        break
                    raise
                item = _summary(raw)
                item["_at"] = round(time.perf_counter() - started, 2)
                out["messages"].append(item)
                if not replied:
                    more = follow_up(out["messages"])
                    if more:
                        replied = True
                        for message in more:
                            ws.send(json.dumps(message))
                        deadline = time.perf_counter() + 12
            out["ok"] = True
    except Exception as e:
        out["ok"] = False
        out["error"] = f"{type(e).__name__}: {e}"[:600]
    return out


def run(cfg) -> dict:
    try:
        import websockets  # noqa: F401
    except ImportError:
        print("  live test skipped: the 'websockets' package is not installed (run setup.bat again)")
        return {}
    report: dict = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "sessions": []}

    if cfg.openai_key:
        for model in OPENAI_LIVE_MODELS:
            opening = [
                {"type": "session.update", "session": {"type": "realtime", "instructions": "You operate a computer with tools. Be brief.",
                                                        "tools": [{"type": "function", **TOOL}]}},
                {"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": [
                    {"type": "input_text", "text": "Open the calculator."}]}},
                {"type": "response.create"},
            ]
            result = _session(OPENAI_WS + model, {"Authorization": "Bearer " + cfg.openai_key}, opening, lambda m: None)
            result.update(service="openai realtime", model=model)
            report["sessions"].append(result)
            kinds = sorted({m.get("type", "?") for m in result["messages"]})
            print(f"  openai realtime {model}: " +
                  (f"connected, got {kinds[:8]}" if result["ok"] else f"FAILED ({result['error'][:90]})"))
            if result["ok"] and any(m.get("type", "").startswith("response") for m in result["messages"]):
                break

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGS_DIR / "live-test.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Written to {path}")
    return report

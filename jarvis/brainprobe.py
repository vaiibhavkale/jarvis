"""Connection self-test for the AI models:  test-brain.bat   (or  run.bat --brain-test)

Runs a tiny two-step task ("open the calculator", then report) through each configured
provider using the same code Jarvis uses, and writes what happened to logs/brain-test.json.
Keys are never written. Use it when Jarvis says its AI models are not answering.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from . import brain
from .config import LOGS_DIR

TOOLS = [{"name": "open", "description": "Open an app by name.",
          "parameters": {"type": "object", "properties": {"target": {"type": "string", "description": "app name"}},
                         "required": ["target"]}}]
SYSTEM = "You operate a Windows computer with tools. After acting, reply with one short sentence."


def _models(url: str, headers: dict, pick) -> dict:
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as r:
            return {"status": r.status, "models": pick(json.loads(r.read().decode("utf-8", "replace")))}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "error": e.read().decode("utf-8", "replace")[:400]}
    except Exception as e:
        return {"status": 0, "error": f"{type(e).__name__}: {e}"}


def _task(provider, model: str) -> dict:
    """Two model calls: one that should ask for the tool, one that reports after the tool result."""
    out: dict = {"provider": provider.name, "model": model, "steps": []}
    transcript: list = [("user", "Open the calculator.")]
    for step in ("tool call", "final answer"):
        started = time.perf_counter()
        try:
            text, calls = provider.ask(model, SYSTEM, TOOLS, transcript)
            record = {"step": step, "ok": True, "seconds": round(time.perf_counter() - started, 2), "text": text,
                      "calls": [{"name": c["name"], "args": c["args"]} for c in calls]}
        except urllib.error.HTTPError as e:
            record = {"step": step, "ok": False, "seconds": round(time.perf_counter() - started, 2),
                      "error": f"HTTP {e.code}: " + " ".join(e.read().decode("utf-8", "replace").split())[:600]}
        except Exception as e:
            record = {"step": step, "ok": False, "seconds": round(time.perf_counter() - started, 2),
                      "error": f"{type(e).__name__}: {e}"}
        out["steps"].append(record)
        print(f"  {provider.name} {model} - {step}: " +
              (f"ok in {record['seconds']}s" if record["ok"] else f"FAILED in {record['seconds']}s ({record['error'][:90]})"))
        if not record["ok"] or not calls:
            break
        transcript.append(("calls", calls))
        transcript.append(("results", [(c, "ok: Opening Calculator.") for c in calls]))
    out["works"] = bool(out["steps"]) and all(s["ok"] for s in out["steps"]) and len(out["steps"]) == 2
    return out


def run(cfg) -> dict:
    report: dict = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "tasks": [], "openai_key": bool(cfg.openai_key)}
    if cfg.openai_key:
        report["openai_models"] = _models(
            brain.OPENAI_BASE + "/models", {"Authorization": "Bearer " + cfg.openai_key},
            lambda r: sorted(m.get("id", "") for m in r.get("data", []) if m.get("id", "").startswith(("gpt", "o")))[:80])
        provider = brain.Chat("openai", brain.OPENAI_BASE, cfg.openai_key, brain.OPENAI_MODELS, 25)
        for model in brain.OPENAI_MODELS:
            report["tasks"].append(_task(provider, model))
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGS_DIR / "brain-test.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    working = [f"{t['provider']} {t['model']}" for t in report["tasks"] if t["works"]]
    print("\nWorking: " + (", ".join(working) if working else "none"))
    print(f"Written to {path}")
    return report

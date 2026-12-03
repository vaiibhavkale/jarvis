"""Settings loaded from config.toml, with defaults for anything missing.

Where things live:
  running from source   everything sits in the project folder
  installed (Jarvis.exe) program files are read-only, so settings, models and logs live in
                        %LOCALAPPDATA%\\Jarvis
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = Path(__file__).resolve().parent.parent
APP_DIR = Path(getattr(sys, "_MEIPASS", ROOT))            # bundled, read-only resources
if FROZEN:
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Jarvis"
else:
    DATA_DIR = ROOT
MODELS_DIR = DATA_DIR / "models"
LOGS_DIR = DATA_DIR / "logs"
CONFIG_PATH = DATA_DIR / "config.toml"
STATE_PATH = DATA_DIR / "state.json"
SECRETS_PATH = DATA_DIR / "secrets.json"      # API keys; never commit or share this file

DEFAULT_WAKE = ["jarvis", "jervis", "javis", "jarvas", "jarves", "jarvus", "charvis", "travis", "garvis", "jarvies"]


OLLAMA_BASE = "http://127.0.0.1:11434/v1"
OLLAMA_MODELS = ("qwen3.5:4b", "gemma4:12b", "qwen3.8:27b")
# Each local model has a job. talk: the live conversation, where the first word must come fast.
# agent: desktop tasks (reading the screen, clicking, typing), where tool use must be reliable.
# deep: "think harder", and the back-up when the others fail.
ROLE_DEFAULTS = {"talk": "qwen3.5:4b", "agent": "gemma4:12b", "deep": "qwen3.8:27b"}


@dataclass
class Config:
    name: str = "Jarvis"
    wake_words: list[str] = field(default_factory=lambda: list(DEFAULT_WAKE))
    require_wake_word: bool = True
    follow_up_seconds: float = 8.0
    direct_voice: bool = False
    wispr_flow: bool = False
    live_preview: bool = True           # show and react to words while they are still being spoken
    live_seconds: float = 30.0          # with an AI model: how long a conversation stays open between sentences
    city: str = ""                      # home city, for "what's the weather" without a place
    speak_confirmations: bool = True
    persona: str = "jarvis"            # "jarvis" or "plain"
    address: str = "sir"               # how it addresses you; "" for none

    input_device: str = ""
    output_device: str = ""
    end_of_speech_silence: float = 0.5
    voice_match: str = "normal"         # only the owner's voice: off | relaxed | normal | strict
    noise_removal: bool = True          # clean room noise out of the microphone signal

    stt_model: str = "parakeet"
    stt_threads: int = 4

    tts_enabled: bool = True
    tts_engine: str = "piper"          # indian (female) | female (instant) | ryan | piper (British) | kokoro
    tts_voice: int = 31                 # for "indian": 31 or 32 (two different female voices)
    tts_speed: float = 1.1
    tts_threads: int = 2

    llm_enabled: bool = True
    llm_endpoints: list[str] = field(default_factory=lambda: [
        "http://127.0.0.1:1234/v1", "http://127.0.0.1:8080/v1", "http://127.0.0.1:11434/v1"])
    llm_model: str = ""
    llm_timeout: float = 20.0

    confirm_sensitive: bool = True
    hotkeys_enabled: bool = True
    pill_idle: bool = True              # show the small pill above the taskbar while waiting

    memory_enabled: bool = True         # long-term memory on this computer (memory.db)
    editor: str = ""                    # default editor for projects: vs code | cursor | intellij ...
    project_roots: list[str] = field(default_factory=list)   # extra folders that hold projects
    editor_chat: dict[str, str] = field(default_factory=dict)  # editor -> shortcut that opens its AI chat

    brain_enabled: bool = True          # AI model (OpenAI) for requests the fixed commands do not cover
    local_brain: bool = True
    brain_base: str = ""                # "" = OpenAI; or any OpenAI-compatible endpoint (e.g. your own server)
    brain_model: str = ""               # "" = pick automatically
    brain_timeout: float = 30.0
    talk_model: str = ROLE_DEFAULTS["talk"]
    agent_model: str = ROLE_DEFAULTS["agent"]
    deep_model: str = ROLE_DEFAULTS["deep"]
    context: int = 16384                # tokens of context each local model gets (Ollama's own setting is ignored)
    keep_alive: str = "30m"             # how long Ollama keeps a model loaded after its last request
    openai_key: str = ""                # secrets.json or the OPENAI_API_KEY environment variable

    sites: dict[str, str] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    folders: dict[str, str] = field(default_factory=dict)


def _device(value):
    """'' -> None (system default); '3' -> 3 (device index); anything else -> name."""
    if value in ("", None):
        return None
    s = str(value)
    return int(s) if s.isdigit() else s


def ensure_data_dir() -> None:
    """Create the per-user folder and seed it with the default settings file."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists() and (APP_DIR / "config.toml").exists() and APP_DIR != DATA_DIR:
        shutil.copyfile(APP_DIR / "config.toml", CONFIG_PATH)
    if (APP_DIR / "secrets.json").exists() and APP_DIR != DATA_DIR:      # keys bundled into a personal build
        try:
            bundled = json.loads((APP_DIR / "secrets.json").read_text(encoding="utf-8"))
            mine = _secrets()
            missing = {k: v for k, v in bundled.items() if k in _KEYS and v and not mine.get(k)}
            if missing:
                mine.update(missing)
                SECRETS_PATH.write_text(json.dumps(mine, indent=2), encoding="utf-8")
        except Exception:
            pass


def migrate() -> None:
    """One-time changes to an existing installation's settings."""
    state = read_state()
    if not state.get("model_roles") and CONFIG_PATH.exists():
        # Older settings had one Ollama model for everything: write out the three roles it now uses,
        # keeping a task model that was chosen by hand.
        text = CONFIG_PATH.read_text(encoding="utf-8")
        cfg = load()
        for key, value in (("talk_model", cfg.talk_model), ("agent_model", cfg.agent_model),
                           ("deep_model", cfg.deep_model), ("context", cfg.context), ("keep_alive", cfg.keep_alive)):
            if not re.search(rf"^\s*{key}\s*=", text, re.M):
                set_value("brain", key, value)
        if not re.search(r"^\s*city\s*=", text, re.M):
            set_value("assistant", "city", "Pune")
        write_state(model_roles=True)
        state = read_state()
    mine = _secrets()
    if any(k not in _KEYS for k in mine):                    # Gemini is no longer used: drop its key
        SECRETS_PATH.write_text(json.dumps({k: v for k, v in mine.items() if k in _KEYS}, indent=2), encoding="utf-8")
    if not state.get("voice_indian") and CONFIG_PATH.exists():
        set_value("tts", "engine", "indian")         # default voice: Indian female
        set_value("tts", "voice", 31)
        write_state(voice_indian=True, voice_neutral=True)


def load(path: Path | None = None) -> Config:
    path = path or CONFIG_PATH
    cfg = Config()
    if not path.exists():
        cfg.llm_endpoints = [OLLAMA_BASE]
        cfg.llm_model = cfg.brain_model = OLLAMA_MODELS[0]
        return cfg
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        print(f"config.toml has a mistake ({e}); using default settings.")
        return cfg

    a = data.get("assistant", {})
    cfg.name = a.get("name", cfg.name)
    cfg.wake_words = [w.lower() for w in a.get("wake_words", cfg.wake_words)]
    cfg.require_wake_word = a.get("require_wake_word", cfg.require_wake_word)
    cfg.follow_up_seconds = float(a.get("follow_up_seconds", cfg.follow_up_seconds))
    cfg.live_seconds = float(a.get("live_seconds", cfg.live_seconds))
    cfg.direct_voice = bool(a.get("direct_voice", False))
    cfg.wispr_flow = bool(a.get("wispr_flow", False))
    cfg.live_preview = bool(a.get("live_preview", cfg.live_preview))
    cfg.city = str(a.get("city", cfg.city))
    cfg.speak_confirmations = a.get("speak_confirmations", cfg.speak_confirmations)
    cfg.persona = str(a.get("persona", cfg.persona)).lower()
    cfg.address = str(a.get("address", cfg.address))

    au = data.get("audio", {})
    cfg.input_device = str(au.get("input_device", ""))
    cfg.output_device = str(au.get("output_device", ""))
    cfg.end_of_speech_silence = float(au.get("end_of_speech_silence", cfg.end_of_speech_silence))
    vm = str(au.get("voice_match", cfg.voice_match)).lower()
    cfg.voice_match = vm if vm in ("off", "relaxed", "normal", "strict") else "normal"
    cfg.noise_removal = bool(au.get("noise_removal", cfg.noise_removal))

    cfg.stt_model = str(data.get("stt", {}).get("model", cfg.stt_model)).lower()
    cfg.stt_threads = int(data.get("stt", {}).get("threads", cfg.stt_threads))

    t = data.get("tts", {})
    cfg.tts_enabled = t.get("enabled", cfg.tts_enabled)
    cfg.tts_engine = t.get("engine", cfg.tts_engine)
    cfg.tts_voice = int(t.get("voice", cfg.tts_voice))
    cfg.tts_speed = float(t.get("speed", cfg.tts_speed))
    cfg.tts_threads = int(t.get("threads", cfg.tts_threads))

    l = data.get("llm", {})
    cfg.llm_enabled = l.get("enabled", cfg.llm_enabled)
    cfg.llm_endpoints = l.get("endpoints", cfg.llm_endpoints)
    cfg.llm_model = l.get("model", cfg.llm_model)
    cfg.llm_timeout = float(l.get("timeout_seconds", cfg.llm_timeout))

    cfg.confirm_sensitive = data.get("safety", {}).get("confirm_sensitive", cfg.confirm_sensitive)
    cfg.hotkeys_enabled = data.get("hotkeys", {}).get("enabled", cfg.hotkeys_enabled)
    cfg.pill_idle = data.get("ui", {}).get("pill_idle", cfg.pill_idle)

    cfg.memory_enabled = bool(data.get("memory", {}).get("enabled", cfg.memory_enabled))
    d = data.get("dev", {})
    cfg.editor = str(d.get("editor", cfg.editor))
    cfg.project_roots = [str(r) for r in d.get("project_roots", [])]
    cfg.editor_chat = {str(k): str(v) for k, v in data.get("editor_chat", {}).items()}

    b = data.get("brain", {})
    cfg.brain_enabled = b.get("enabled", cfg.brain_enabled)
    cfg.local_brain = b.get("provider", "ollama") == "ollama"
    cfg.brain_base = b.get("base_url", cfg.brain_base)
    cfg.brain_model = b.get("model", cfg.brain_model)
    cfg.brain_timeout = float(b.get("timeout_seconds", cfg.brain_timeout))
    cfg.openai_key = "" if cfg.local_brain else read_key()

    legacy = str(b.get("model", "") or "")      # older settings had one model for everything
    cfg.talk_model = str(b.get("talk_model", "") or ROLE_DEFAULTS["talk"])
    cfg.agent_model = str(b.get("agent_model", "") or (legacy if legacy and legacy != ROLE_DEFAULTS["talk"]
                                                          else ROLE_DEFAULTS["agent"]))
    cfg.deep_model = str(b.get("deep_model", "") or ROLE_DEFAULTS["deep"])
    try:
        cfg.context = max(4096, min(131072, int(b.get("context", cfg.context))))
    except (TypeError, ValueError):
        pass
    cfg.keep_alive = str(b.get("keep_alive", cfg.keep_alive))

    if cfg.local_brain:
        cfg.brain_model = cfg.agent_model
        cfg.llm_endpoints = [OLLAMA_BASE]
        cfg.llm_model = cfg.talk_model

    cfg.sites = {k.lower(): v for k, v in data.get("sites", {}).items()}
    cfg.aliases = {k.lower(): v for k, v in data.get("aliases", {}).items()}
    cfg.folders = {k.lower(): v for k, v in data.get("folders", {}).items()}
    return cfg


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)      # strings and lists of strings are valid TOML this way


def set_value(section: str, key: str, value, path: Path | None = None) -> None:
    """Change one setting in config.toml in place, keeping the file's comments and layout."""
    path = path or CONFIG_PATH
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines()
    new_line = f"{key} = {_toml(value)}"
    start = next((i for i, ln in enumerate(lines) if ln.strip() == f"[{section}]"), None)
    if start is None:
        lines += ["", f"[{section}]", new_line]
    else:
        end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        for i in range(start + 1, end):
            if re.match(rf"\s*{re.escape(key)}\s*=", lines[i]):
                lines[i] = new_line
                break
        else:
            lines.insert(start + 1, new_line)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _secrets() -> dict:
    try:
        data = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_KEYS = ("openai_api_key",)


def read_key() -> str:
    """The OpenAI API key."""
    return (os.environ.get("OPENAI_API_KEY") or str(_secrets().get("openai_api_key", ""))).strip()


def write_key(key: str) -> None:
    data = {k: v for k, v in _secrets().items() if k in _KEYS}
    data["openai_api_key"] = key.strip()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SECRETS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_state(**changes) -> None:
    state = read_state()
    state.update(changes)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


input_device = lambda cfg: _device(cfg.input_device)    # noqa: E731
output_device = lambda cfg: _device(cfg.output_device)  # noqa: E731

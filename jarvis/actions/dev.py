"""Developer workflow: find projects by name, open them in an editor, talk to the editor's AI
chat, and run Git. Everything here is local; nothing is sent anywhere.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .matching import norm, score

# Spoken editor names -> internal key
EDITORS = {
    "vs code": "vscode", "vscode": "vscode", "visual studio code": "vscode", "code": "vscode",
    "cursor": "cursor", "windsurf": "windsurf", "kiro": "kiro", "antigravity": "antigravity",
    "intellij": "intellij", "intellij idea": "intellij", "idea": "intellij", "pycharm": "pycharm",
    "webstorm": "webstorm", "android studio": "android-studio",
}
EDITOR_NAMES = {"vscode": "VS Code", "cursor": "Cursor", "windsurf": "Windsurf", "kiro": "Kiro",
                "antigravity": "Antigravity", "intellij": "IntelliJ IDEA", "pycharm": "PyCharm",
                "webstorm": "WebStorm", "android-studio": "Android Studio"}
# Window-title endings / process names that tell which editor is in front
EDITOR_WINDOWS = {"visual studio code": "vscode", "code": "vscode", "cursor": "cursor", "windsurf": "windsurf",
                  "kiro": "kiro", "antigravity": "antigravity", "idea64": "intellij", "intellij idea": "intellij",
                  "pycharm64": "pycharm", "pycharm": "pycharm", "webstorm64": "webstorm", "studio64": "android-studio"}
# Shortcut that opens the editor's AI chat (overridable in config.toml [editor_chat]).
CHAT_KEYS = {"vscode": "ctrl+alt+i", "cursor": "ctrl+l", "windsurf": "ctrl+l", "kiro": "ctrl+l",
             "antigravity": "ctrl+l", "intellij": "", "pycharm": "", "webstorm": "", "android-studio": ""}

DEFAULT_ROOTS = ["Projects", "projects", "source/repos", "source", "lookatclay-projects", "Documents/GitHub",
                 "Documents/Projects", "dev", "code", "repos", "workspace", "IdeaProjects", "PycharmProjects",
                 "eclipse-workspace", "Desktop"]
_SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__", "dist", "build", "target", ".idea", ".vscode"}

_cache: tuple[float, dict[str, str]] = (0.0, {})


def editor_key(spoken: str) -> str:
    s = norm(spoken or "")
    return EDITORS.get(s, "")


def roots(cfg) -> list[Path]:
    configured = [Path(os.path.expandvars(os.path.expanduser(r))) for r in getattr(cfg, "project_roots", []) or []]
    home = Path.home()
    return configured + [home / r for r in DEFAULT_ROOTS]


def find_projects(cfg, refresh: bool = False) -> dict[str, str]:
    """Folder name -> path, for folders that look like projects in the usual places. Cached for a minute."""
    global _cache
    stamp, found = _cache
    if found and not refresh and time.monotonic() - stamp < 60:
        return found
    found = {}
    for root in roots(cfg):
        if not root.is_dir():
            continue
        try:
            children = [c for c in root.iterdir() if c.is_dir() and c.name not in _SKIP and not c.name.startswith(".")]
        except OSError:
            continue
        for child in children[:400]:
            found.setdefault(child.name, str(child))
            if not (child / ".git").exists():            # a folder of projects: look one level down too
                try:
                    for sub in list(child.iterdir())[:200]:
                        if sub.is_dir() and (sub / ".git").exists():
                            found.setdefault(sub.name, str(sub))
                except OSError:
                    pass
    _cache = (time.monotonic(), found)
    return found


def match_project(cfg, name: str, known: dict[str, str] | None = None) -> str | None:
    """Best project folder for a spoken name ("hands free assistant" -> ...\\hands-free-assistant)."""
    spoken = re.sub(r"\b(?:the|my|our|project|repo|repository|folder|code ?base)\b", " ", (name or "").lower())
    spoken = " ".join(spoken.split())
    if not spoken:
        return None
    candidates = dict(find_projects(cfg))
    candidates.update(known or {})
    best, best_score = None, 0.0
    for folder, path in candidates.items():
        s = score(spoken, folder.replace("-", " ").replace("_", " "))
        if s > best_score:
            best, best_score = path, s
    return best if best_score >= 78 else None


def project_from_window(cfg, title: str) -> str | None:
    """VS Code / Cursor titles look like "file.py - my-project - Visual Studio Code"; JetBrains like "my-project – file.py"."""
    parts = [p.strip() for p in re.split(r" [-–] ", title or "") if p.strip()]
    projects = find_projects(cfg)
    for part in parts:
        if part in projects:
            return projects[part]
    for part in parts:
        hit = match_project(cfg, part)
        if hit:
            return hit
    return None


def editor_in_front(window) -> str:
    if window is None:
        return ""
    proc = (window.process or "").lower()
    if proc in EDITOR_WINDOWS:
        return EDITOR_WINDOWS[proc]
    tail = (window.title or "").rsplit(" - ", 1)[-1].strip().lower()
    return EDITOR_WINDOWS.get(tail, "")


def summarize_status(porcelain: str, branch_line: str = "") -> str:
    files = [line[3:].strip() for line in porcelain.splitlines() if line.strip()]
    if not files:
        return "Nothing to commit; the working tree is clean."
    names = [Path(f.split(" -> ")[-1]).name for f in files]
    shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    return f"{len(files)} changed file{'s' if len(files) != 1 else ''}: {shown}."

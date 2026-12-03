"""Memory, projects, editor AI chat, Git, and the read-a-dashboard flow (all against the dry-run desktop)."""
import pytest

from jarvis import brain as brain_module
from jarvis.actions import dev
from jarvis.actions.backend import DryRunBackend, Window
from jarvis.brain import Brain
from jarvis.config import Config
from jarvis.engine import Engine
from jarvis.memory import Memory
from test_brain import Service, call, say


class Speaker:
    speaking = False

    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def stop(self):
        pass


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fake home folder with two projects in the usual places."""
    (tmp_path / "lookatclay-projects" / "hands-free-assistant" / ".git").mkdir(parents=True)
    (tmp_path / "Projects" / "billing-dashboard" / ".git").mkdir(parents=True)
    (tmp_path / "Projects" / "notes").mkdir(parents=True)
    monkeypatch.setattr(dev.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(dev, "_cache", (0.0, {}))
    return tmp_path


@pytest.fixture
def jarvis(tmp_path, home):
    backend, speaker = DryRunBackend(), Speaker()
    memory = Memory(tmp_path / "memory.db")
    engine = Engine(Config(persona="plain", editor="cursor"), backend, speaker=speaker, memory=memory)
    yield engine, backend, speaker, memory
    memory.close()


def run(engine, text):
    fut = engine.hear(text)
    return fut.result(timeout=10) if fut else None


# ------------------------------------------------------------------ memory
def test_remember_recall_forget(jarvis):
    engine, backend, speaker, memory = jarvis
    run(engine, "Jarvis, remember that Papa is saved as Papa Ji on WhatsApp")
    run(engine, "remember my dashboard is at dash.medhly.com/billing")
    assert speaker.said[-1] == "I'll remember that." and len(memory.facts()) == 2
    run(engine, "what do you know about Papa")
    assert speaker.said[-1] == "Papa is saved as Papa Ji on WhatsApp."
    run(engine, "forget my dashboard")
    assert memory.facts() == ["Papa is saved as Papa Ji on WhatsApp"]


def test_memory_survives_a_restart(tmp_path):
    first = Memory(tmp_path / "m.db")
    first.remember("I prefer Cursor for coding")
    first.close()
    again = Memory(tmp_path / "m.db")
    assert "Cursor" in again.context_for("which editor do I use")       # all facts go along, not just keyword hits
    again.close()


# ---------------------------------------------------------------- projects
def test_projects_are_found_by_spoken_name(home):
    cfg = Config()
    assert dev.match_project(cfg, "hands free assistant").endswith("hands-free-assistant")
    assert dev.match_project(cfg, "the billing dashboard project").endswith("billing-dashboard")
    assert dev.match_project(cfg, "flight simulator") is None


def test_open_project_in_editor_then_chat_then_git(jarvis):
    engine, backend, speaker, _ = jarvis
    run(engine, "Jarvis, open the hands free assistant project in VS Code")
    path = str(engine.ctx.memory["project"])
    assert backend.calls[-1] == ("editor", "vscode", path) and speaker.said[-1] == "Opening hands-free-assistant in VS Code."
    backend.windows.insert(0, Window(9, "engine.py - hands-free-assistant - Visual Studio Code", "Code"))
    run(engine, "ask copilot to add a dark mode toggle")
    assert backend.calls[-3:] == [("hotkey", "ctrl+alt+i"), ("type", "add a dark mode toggle"), ("hotkey", "enter")]
    run(engine, "what changed")
    assert speaker.said[-1] == "2 changed files: engine.py, memory.py."
    run(engine, "commit with message add dark mode and push it")
    assert ("git", path, "commit", "-m", "add dark mode") in backend.calls
    assert not any(c[:3] == ("git", path, "push") for c in backend.calls)           # push waits for "confirm"
    assert "push your commits" in speaker.said[-1]
    run(engine, "confirm")
    assert backend.calls[-1] == ("git", path, "push") and speaker.said[-1] == "Pushed."


def test_default_editor_and_project_from_window_title(jarvis):
    engine, backend, speaker, _ = jarvis
    run(engine, "Jarvis, open the billing dashboard project")
    assert backend.calls[-1][:2] == ("editor", "cursor")                              # default from settings
    backend.windows.insert(0, Window(5, "app.tsx - hands-free-assistant - Cursor", "Cursor"))
    run(engine, "open a new chat")
    assert backend.calls[-1] == ("hotkey", "ctrl+l")
    run(engine, "git status")                                                          # project = the window in front
    assert backend.calls[-1][1].endswith("hands-free-assistant")


# -------------------------------------------- reading a dashboard, with a login in between
def test_dashboard_with_login_handoff(jarvis, monkeypatch):
    engine, backend, speaker, memory = jarvis
    service = Service()
    monkeypatch.setattr(brain_module, "OPENAI_BASE", service.url)
    engine.brain = Brain(Config(openai_key="k", persona="plain", local_brain=False))
    memory.remember("My dashboard is at https://dash.medhly.com/billing")
    backend.texts = ["Sign in", "Email", "Password"]
    service.script = [call("open", target="https://dash.medhly.com/billing"), call("read_page"),
                      say("The dashboard needs you to sign in. Say continue when you're done.")]
    run(engine, "Jarvis, what's the latest amount on my dashboard")
    assert backend.calls == [("open_url", "https://dash.medhly.com/billing")]
    assert speaker.said[-1].endswith("Say continue when you're done.")
    first = service.requests[0]["body"]["messages"][1]["content"]
    assert "dash.medhly.com/billing" in first                                         # memory went along

    backend.texts = ["Billing", "Latest invoice", "Amount due", "Rs 4,250", "Due 20 Nov"]
    service.script = [call("read_page"), say("The latest amount is 4,250 rupees, due on 20 November.")]
    run(engine, "continue")                                                            # no wake word: still in conversation
    assert " ".join(speaker.said[-2:]).endswith("The latest amount is 4,250 rupees, due on 20 November.")
    resumed = service.requests[3]["body"]["messages"]
    assert any(c["function"]["name"] == "open" and "dash.medhly.com" in c["function"]["arguments"]
               for m in resumed for c in (m.get("tool_calls") or []))                    # it knows where it stopped
    assert resumed[-2]["content"].startswith("The dashboard needs you to sign in")      # what it asked for
    assert resumed[-1]["content"].endswith("Owner: continue")                           # and the owner's answer
    assert memory.search("dashboard amount", kinds=("conversation",))                   # and remembers the exchange
    service.server.shutdown()

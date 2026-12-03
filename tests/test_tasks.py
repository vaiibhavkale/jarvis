"""Long tasks: no step limit, but no endless loops, no made-up answers, and the owner stays in charge."""
import itertools
import time

import pytest

from jarvis import brain as brain_module
from jarvis.actions.backend import DryRunBackend
from jarvis.brain import Brain
from jarvis.config import Config
from jarvis.engine import Engine
from test_brain import Service, Speaker, call, say


@pytest.fixture
def service(monkeypatch):
    s = Service()
    monkeypatch.setattr(brain_module, "OPENAI_BASE", s.url)
    yield s
    s.server.shutdown()


def changing():
    """A tool that shows something new every time (a page being scrolled and read)."""
    n = itertools.count(1)
    return lambda name, args: f"ok\nScreen now:\n1 Text \"page part {next(n)}\""


def test_long_task_runs_past_the_old_limit(service):
    brain = Brain(Config(openai_key="k", local_brain=False))
    service.script = [call("scroll", direction="down")] * 30 + [say("Found it in the 30th section.")]
    assert brain.run("read the whole report", "now", changing(), lambda: "") == "Found it in the 30th section."
    assert len(service.requests) == 31                       # 30 steps, no "more steps than I allow" stop


def test_going_round_in_circles_is_noticed_and_explained(service):
    brain = Brain(Config(openai_key="k", local_brain=False))
    same = lambda name, args: 'ok\nScreen now:\n1 Button "Search"'
    service.script = [call("click_item", id=1)] * (1 + brain_module.STALE_STOP) + [
        say("The search button does nothing. Could you click it once?")]
    final = brain.run("search my mail", "now", same, lambda: "")
    assert final == "The search button does nothing. Could you click it once?"
    told = [m["content"] for r in service.requests for m in r["body"]["messages"] if m["role"] == "tool"]
    assert any("changed nothing" in t for t in told)        # first: told to try another way
    assert "going round in circles" in service.messages()[-1]["content"]   # then: asked to explain
    assert len(service.requests) == 1 + brain_module.STALE_STOP + 1


def test_old_screens_are_shortened(service):
    brain = Brain(Config(openai_key="k", local_brain=False))
    big = itertools.count(1)
    service.script = [call("scroll", direction="down")] * 6 + [say("Done.")]
    brain.run("scroll", "now", lambda n, a: f"screen {next(big)} " + "x" * 3000, lambda: "")
    tools = [m["content"] for m in service.messages() if m["role"] == "tool"]
    assert sum("shortened" in t for t in tools) == 3 and all(len(t) > 3000 for t in tools[-3:])


def test_runaway_task_asks_and_carries_on(service, monkeypatch):
    monkeypatch.setattr(brain_module, "RUNAWAY", 5)
    brain = Brain(Config(openai_key="k", local_brain=False))
    tool = changing()
    service.script = [call("scroll", direction="down")] * 5
    assert brain.run("read everything", "now", tool, lambda: "").endswith("Shall I carry on?")
    service.script = [call("scroll", direction="down"), say("All read.")]
    assert brain.run("yes", "now", tool, lambda: "") == "All read."
    resumed = service.messages()
    assert sum(1 for m in resumed if m.get("tool_calls")) == 6       # it remembered the five steps before


def test_made_up_figures_are_checked(service):
    brain = Brain(Config(openai_key="k", local_brain=False))
    page = lambda n, a: "Billing | Amount due | Rs 4,250 | Due 20 Nov"
    service.script = [call("read_page"), say("The amount due is 5,900 rupees."),
                      say("The amount due is 4,250 rupees, due on 20 November.")]
    final = brain.run("what is the amount due on my dashboard", "now", page, lambda: "")
    assert final == "The amount due is 4,250 rupees, due on 20 November."
    assert "5900" in service.messages()[-1]["content"] or "5,900" in service.messages()[-1]["content"]


def test_true_figures_are_not_questioned(service):
    brain = Brain(Config(openai_key="k", local_brain=False))
    service.script = [call("read_page"), say("The amount due is 4,250 rupees.")]
    brain.run("amount due?", "now", lambda n, a: "Amount due Rs 4,250", lambda: "")
    assert len(service.requests) == 2


@pytest.fixture
def jarvis(service):
    backend, speaker = DryRunBackend(), Speaker()
    engine = Engine(Config(openai_key="k", persona="plain", local_brain=False), backend, speaker=speaker, brain=Brain(Config(openai_key="k", local_brain=False)))
    return engine, backend, speaker


def _slow(service, seconds=0.15):
    service.on_request = lambda body: time.sleep(seconds)


def _wait_busy(engine):
    for _ in range(100):
        if engine.brain.busy:
            return
        time.sleep(0.02)
    raise AssertionError("the task never started")


def test_owner_can_stop_a_running_task(service, jarvis):
    engine, backend, speaker = jarvis
    _slow(service)
    service.script = [call("scroll", direction="down")] * 40 + [say("Finished.")]
    task = engine.hear("Jarvis, read the whole terms and conditions page")
    _wait_busy(engine)
    engine.hear("stop")                                       # no name needed while it works
    task.result(timeout=10)
    assert speaker.said[-1] == "Stopped." and len(service.requests) < 10


def test_owner_can_add_to_a_running_task(service, jarvis):
    engine, backend, speaker = jarvis
    _slow(service)
    service.script = [call("scroll", direction="down")] * 4 + [say("Drafted, with the PDF attached.")]
    task = engine.hear("Jarvis, draft a reply to Karthik's email")
    _wait_busy(engine)
    engine.hear("and attach the invoice PDF")
    task.result(timeout=10)
    later = " ".join(str(m["content"]) for m in service.messages() if m["role"] == "user")
    assert "Owner (while you work): and attach the invoice PDF" in later
    assert speaker.said[-1] == "Drafted, with the PDF attached."


def test_follow_up_keeps_the_task_memory(service, jarvis):
    engine, backend, speaker = jarvis
    service.script = [call("read_page"), say("You have three unread emails, from Karthik, Asha and the bank.")]
    backend.texts = ["Inbox", "Karthik: Invoice", "Asha: Lunch", "HDFC Bank: Statement"]
    engine.hear("Jarvis, check my inbox").result(timeout=10)
    service.script = [say("Karthik's email is about the invoice.")]
    engine.hear("what is Karthik's one about").result(timeout=10)
    assert any(m.get("tool_calls") for m in service.messages())      # it still has the page it read
    assert speaker.said[-1] == "Karthik's email is about the invoice."

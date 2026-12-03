"""The AI path, run against a local stand-in for OpenAI (no internet, no real key)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import brain as brain_module
from jarvis.actions.backend import DryRunBackend, Window
from jarvis.brain import Brain, tool_schemas
from jarvis.config import Config
from jarvis.engine import Engine


def call(tool, **args):
    return ("call", tool, args)


def say(text):
    return ("say", text)


class Service:
    """Speaks OpenAI's chat completions from a script of replies."""

    def __init__(self):
        self.script, self.requests = [], []
        self.status = {}                   # model -> HTTP status it answers with; "hang" = never in time
        self.default = 200
        self.on_request = None             # called with each request body before answering
        self.pause = 0.0                   # seconds between streamed pieces
        self.streamed = 0                  # how many answers went out as a stream
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                service.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
                if service.on_request:
                    service.on_request(body)
                status = service.status.get(body.get("model"), service.default)
                if status == "hang":
                    time.sleep(1.5)
                    status = 503
                if status != 200:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "This model is currently experiencing high demand."}}')
                    return
                kind, *rest = service.script.pop(0) if service.script else ("say", "Done, sir.")
                n = len(service.requests)
                if kind.startswith("call"):
                    message = {"role": "assistant", "content": rest[2] if kind == "call+say" else None, "tool_calls": [{
                        "id": f"c{n}", "type": "function", "function": {"name": rest[0], "arguments": json.dumps(rest[1])}}]}
                else:
                    message = {"role": "assistant", "content": rest[0]}
                if body.get("stream"):         # like OpenAI: text in small pieces, tool calls in fragments
                    service.streamed += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()

                    def send(delta):
                        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n\n")
                        self.wfile.flush()
                        time.sleep(service.pause)
                    text = message.get("content") or ""
                    for i in range(0, len(text), 9):
                        send({"content": text[i:i + 9]})
                    for i, tc in enumerate(message.get("tool_calls") or []):
                        args = tc["function"]["arguments"]
                        send({"tool_calls": [{"index": i, "id": tc["id"], "function": {"name": tc["function"]["name"], "arguments": ""}}]})
                        for j in range(0, len(args), 7):
                            send({"tool_calls": [{"index": i, "function": {"arguments": args[j:j + 7]}}]})
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                data = json.dumps({"choices": [{"message": message}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def messages(self, i=-1):
        return self.requests[i]["body"]["messages"]

    def tool_text(self, i=-1):
        return "\n".join(m["content"] for m in self.messages(i) if m["role"] == "tool")


class Speaker:
    speaking = False

    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def stop(self):
        pass


@pytest.fixture
def jarvis(monkeypatch):
    service = Service()
    monkeypatch.setattr(brain_module, "OPENAI_BASE", service.url)
    monkeypatch.setattr(brain_module, "OPENAI_TIMEOUT", 0.6)
    cfg = Config(local_brain=False, openai_key="openai-key")
    backend, speaker = DryRunBackend(), Speaker()
    backend.windows.append(Window(7, "Claude", "claude"))
    backend.apps.append(type(backend.apps[0])("Claude", "Claude"))
    backend.controls += ["New chat", "Projects"]
    engine = Engine(cfg, backend, speaker=speaker, brain=Brain(cfg))
    yield engine, backend, speaker, service
    service.server.shutdown()


def run(engine, text):
    fut = engine.hear(text)
    return fut.result(timeout=15) if fut else None


def item_number(backend, name):
    return [c for c in backend.controls].index(name) + 1


def test_new_chat_in_claude(jarvis):
    engine, backend, speaker, service = jarvis
    n = item_number(backend, "New chat")
    service.script = [call("focus_window", target="Claude"), call("click_item", id=n),
                      say("A new chat is open in Claude, sir.")]
    run(engine, "Jarvis, open new chat in Claude")
    x = backend.describe_screen()["items"][n - 1]["x"]
    assert backend.calls == [("focus", "Claude"), ("click_at", x, 50, "left")]
    assert speaker.said[-1] == "A new chat is open in Claude, sir."
    assert len(service.requests) == 3                                 # three model calls, no separate "look"
    first = service.requests[0]
    assert first["auth"] == "Bearer openai-key" and first["body"]["model"] == "gpt-6-luna"
    assert first["body"]["tools"][0]["function"]["name"]
    # bringing Claude forward already carried the numbered screen
    assert f'{n} Button "New chat"' in service.tool_text(1)


def test_search_inside_chatgpt_site(jarvis):
    engine, backend, speaker, service = jarvis
    field = item_number(backend, "Search")
    service.script = [call("open", target="chatgpt"),
                      call("type_into", id=field, text="quarterly report", enter=True), say("Searching your chats, sir.")]
    run(engine, "Jarvis, open ChatGPT and search my chats for quarterly report")
    assert backend.calls[0] == ("open_url", "https://chatgpt.com")
    assert backend.calls[-2:] == [("type", "quarterly report"), ("hotkey", "enter")]


def test_wrong_number_is_refused_not_guessed(jarvis):
    engine, backend, speaker, service = jarvis
    service.script = [call("click_item", id=999), say("I could not find it, sir.")]
    run(engine, "Jarvis, press the purple button in Claude")      # the built-in click fails, so the model takes over
    assert not any(c[0] == "click_at" for c in backend.calls)
    assert "no item with that number" in service.tool_text(1)
    assert speaker.said[-1] == "I could not find it, sir."


def test_busy_model_hands_over_to_the_next(jarvis):
    engine, backend, speaker, service = jarvis
    service.status["gpt-6-luna"] = 503
    service.script = [call("focus_window", target="Claude"), say("Claude is in front, sir.")]
    run(engine, "Jarvis, start a fresh conversation in Claude")
    models = [r["body"]["model"] for r in service.requests]
    assert models == ["gpt-6-luna", "gpt-5-nano", "gpt-5-nano"]     # one try, then the next model takes over
    assert backend.calls == [("focus", "Claude")] and engine.brain.model == "gpt-5-nano"
    service.script = [say("Paris, sir.")]
    run(engine, "Jarvis, what is the capital of France")            # the busy model is skipped for a while
    assert service.requests[-1]["body"]["model"] == "gpt-5-nano" and models.count("gpt-6-luna") == 1


def test_slow_model_is_not_waited_for(jarvis):
    engine, backend, speaker, service = jarvis
    service.status["gpt-6-luna"] = "hang"
    service.script = [say("Paris, sir.")]
    started = time.monotonic()
    run(engine, "Jarvis, what is the capital of France")
    assert time.monotonic() - started < 1.4 and speaker.said[-1] == "Paris, sir."


def test_simple_commands_never_reach_the_model(jarvis):
    engine, backend, _, service = jarvis
    run(engine, "Jarvis, open Chrome and Notepad")
    run(engine, "jarvis open whatsapp and search karthik")
    run(engine, "jarvis volume up")
    assert service.requests == [] and ("launch", "Google Chrome") in backend.calls


def test_questions_are_answered_and_remembered(jarvis):
    engine, backend, speaker, service = jarvis
    service.script = [say("The Burj Khalifa, sir, at 828 metres.")]
    run(engine, "Jarvis, what is the tallest building in the world")
    assert speaker.said[-1].startswith("The Burj Khalifa") and backend.calls == []
    run(engine, "and where is it")                                   # follow-up carries the earlier turn
    assert "tallest building" in service.messages()[1]["content"]


def test_sensitive_actions_still_need_confirmation(jarvis):
    engine, backend, speaker, service = jarvis
    service.script = [call("power", action="shutdown"), say("Shall I shut down, sir? Say confirm.")]
    run(engine, "Jarvis, I am done for the day, power everything off")
    assert backend.calls == [] and "confirm" in speaker.said[-1].lower()
    run(engine, "confirm")
    assert backend.calls == [("power", "shutdown")]


def test_failure_is_reported_and_falls_back(jarvis):
    engine, backend, speaker, service = jarvis
    service.default = 429
    seen = []
    engine.bus.on("brain", seen.append)
    run(engine, "Jarvis, what is the capital of France")
    assert any("thinking limit" in s for s in speaker.said)
    assert seen and seen[0]["ok"] is False and "429" in seen[0]["detail"]
    assert [c[0] for c in backend.calls] == ["open_url"]            # looked up in the browser instead
    assert not engine.brain.available()                              # backs off instead of hammering


def test_tool_list_is_well_formed():
    tools = {t["name"]: t for t in tool_schemas()}
    assert {"open", "click_item", "type_into", "press_keys", "look_at_screen", "web_search", "scroll"} <= set(tools)
    assert "sleep" not in tools and "click_element" not in tools
    assert tools["click_item"]["parameters"]["required"] == ["id"]
    assert tools["open"]["parameters"]["required"] == ["target"]


def test_openai_only_with_reasoning_switched_off(monkeypatch):
    service = Service()
    monkeypatch.setattr(brain_module, "OPENAI_BASE", service.url)
    brain = Brain(Config(local_brain=False, openai_key="openai-key"))
    assert [p.name for p in brain.providers] == ["openai"] and not hasattr(brain_module, "Gemini")
    service.script = [say("Paris, sir.")]
    assert brain.run("capital of France?", "now", lambda n, a: "ok", lambda: "") == "Paris, sir."
    sent = service.requests[0]
    assert sent["body"]["reasoning_effort"] == "none" and sent["body"]["model"] == "gpt-6-luna"
    assert Brain(Config()).provider == "ollama"
    assert not Brain(Config(local_brain=False)).available()                           # no key, no AI
    service.server.shutdown()


def test_reasoning_setting_is_negotiated_once(monkeypatch):
    """A model that rejects "none" is retried with the next setting, and that is remembered."""
    service = Service()
    monkeypatch.setattr(brain_module, "OPENAI_BASE", service.url)
    seen = []
    real = brain_module._http

    def picky(url, body, headers, timeout, on_text=None):
        seen.append(body.get("reasoning_effort"))
        if body.get("reasoning_effort") == "none":
            import io
            import urllib.error
            raise urllib.error.HTTPError(url, 400, "Bad Request", None,
                                         io.BytesIO(b'{"error": {"message": "Unsupported value: reasoning_effort"}}'))
        return real(url, body, headers, timeout, on_text)
    monkeypatch.setattr(brain_module, "_http", picky)
    brain = Brain(Config(local_brain=False, openai_key="openai-key"))
    service.script = [say("One."), say("Two.")]
    assert brain.run("first", "now", lambda n, a: "ok", lambda: "") == "One."
    assert brain.run("second", "now", lambda n, a: "ok", lambda: "") == "Two."
    assert seen == ["none", "minimal", "minimal"]
    service.server.shutdown()


def test_live_conversation_keeps_listening_and_speaks_progress(jarvis):
    engine, backend, speaker, service = jarvis
    n = item_number(backend, "New chat")
    service.script = [("call+say", "focus_window", {"target": "Claude"}, "Opening Claude now."),
                      call("click_item", id=n), say("A new chat is ready, sir.")]
    run(engine, "Jarvis, open new chat in Claude")
    assert speaker.said[-2:] == ["Opening Claude now.", "A new chat is ready, sir."]     # progress, then result
    assert engine._attentive_until - time.monotonic() > 20                                # conversation stays open
    service.script = [say("It is called Sonnet, sir.")]
    run(engine, "and which model does it use")                                            # no wake word needed
    assert speaker.said[-1] == "It is called Sonnet, sir."


class TimedSpeaker(Speaker):
    def __init__(self):
        super().__init__()
        self.at = []

    def say(self, text):
        super().say(text)
        self.at.append(time.monotonic())


def test_answer_is_spoken_while_it_is_still_being_written(jarvis):
    engine, backend, _, service = jarvis
    engine.speaker = speaker = TimedSpeaker()
    service.pause = 0.05                                           # a long answer arrives over about two seconds
    service.script = [call("focus_window", target="Claude"),
                      say("Claude is open and ready. I have also checked your projects list, and nothing new has "
                          "come in since this morning, so you are all caught up for now.")]
    started = time.monotonic()
    run(engine, "Jarvis, bring up Claude and check my projects")
    finished = time.monotonic()
    assert service.streamed == 2
    assert speaker.said[0] == "Claude is open and ready."                  # spoken as soon as it was written
    assert speaker.at[0] - started < (finished - started) / 2
    assert speaker.said[1].startswith("I have also checked") and len(speaker.said) == 2   # nothing said twice


def test_unchecked_figures_are_not_spoken_early(jarvis):
    engine, backend, speaker, service = jarvis
    backend.texts = ["Billing", "Amount due", "Rs 4,250"]
    service.script = [call("read_page"), say("Your dashboard is open. The amount due is 5,900 rupees."),
                      say("Your dashboard is open. The amount due is 4,250 rupees.")]
    run(engine, "Jarvis, what is the amount due on my dashboard")
    assert speaker.said[0] == "Your dashboard is open."                    # checked, so spoken at once
    assert not any("5,900" in s for s in speaker.said)                     # never said aloud
    assert speaker.said[-1] == "The amount due is 4,250 rupees."            # the checked figure, said once

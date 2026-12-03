"""Live conversation on local models: Ollama's own API, the three model roles, web answers,
interruptions, and the garbled-text filters. Runs against a stand-in for Ollama (no GPU needed)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from jarvis import engine as engine_module
from jarvis import ollama, websearch
from jarvis.actions.backend import DryRunBackend
from jarvis.brain import Brain
from jarvis.clean import StreamCleaner, for_speech, is_noise, tidy_transcript
from jarvis.config import Config
from jarvis.engine import Engine

DATA = Path(__file__).parent / "data"


class FakeOllama:
    """Answers /api/chat like Ollama: newline-delimited JSON, text in small pieces, tool calls whole."""

    def __init__(self):
        self.script, self.requests = [], []
        self.pause = 0.0
        self.reject_think = set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"path": self.path, "body": body})
                if self.path == "/api/generate":
                    self._send({"done": True})
                    return
                if body["model"] in fake.reject_think and "think" in body:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": f"{body['model']} does not support thinking"}).encode())
                    return
                kind, *rest = fake.script.pop(0) if fake.script else ("say", "Okay.")
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                if kind == "say":
                    text = rest[0]
                    for i in range(0, len(text), 5):
                        self._line({"message": {"role": "assistant", "content": text[i:i + 5]}, "done": False})
                        time.sleep(fake.pause)
                else:
                    name, args = rest
                    self._line({"message": {"role": "assistant", "content": "",
                                            "tool_calls": [{"function": {"name": name, "arguments": args}}]},
                                "done": False})
                self._line({"message": {"role": "assistant", "content": ""}, "done": True})

            def _line(self, data):
                self.wfile.write(json.dumps(data).encode() + b"\n")
                self.wfile.flush()

            def _send(self, data):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def chats(self):
        return [r["body"] for r in self.requests if r["path"] == "/api/chat"]


class Speaker:
    speaking = False

    def __init__(self):
        self.said, self.spoken = [], []
        self.stopped = 0

    def say(self, text):
        self.said.append(text)
        self.spoken.append(text)

    def stop(self):
        self.stopped += 1

    def spoke_within(self, seconds):
        return False


@pytest.fixture
def live(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setattr(ollama, "BASE", fake.url)
    cfg = Config(persona="plain", address="", city="Pune")
    speaker = Speaker()
    backend = DryRunBackend()
    engine = Engine(cfg, backend, speaker=speaker, brain=Brain(cfg))
    yield engine, backend, speaker, fake
    fake.server.shutdown()


def run(engine, text):
    fut = engine.hear(text)
    return fut.result(timeout=15) if fut else None


# ------------------------------------------------------------------ Ollama's own API
def test_every_call_sets_context_keeps_model_loaded_and_skips_thinking(live):
    engine, _, speaker, fake = live
    fake.script = [("say", "Python is a programming language, popular for scripting and data work.")]
    run(engine, "Jarvis, explain what python is")
    body = fake.chats()[0]
    assert body["model"] == "qwen3.5:4b"                                   # conversation: the fast model
    assert body["options"]["num_ctx"] == 16384 and body["keep_alive"] == "30m" and body["think"] is False
    assert body["stream"] is True
    assert {t["function"]["name"] for t in body["tools"]} == {"act", "web_search"}   # small, fast prompt
    assert " ".join(speaker.said).endswith("popular for scripting and data work.")


def test_model_without_think_switch_is_retried_without_it(live):
    engine, _, speaker, fake = live
    fake.reject_think.add("qwen3.5:4b")
    fake.script = [("say", "Hello there.")]
    run(engine, "Jarvis, tell me something nice")
    assert "think" not in fake.chats()[-1]
    assert speaker.said[-1] == "Hello there."


def test_tool_call_written_as_text_is_still_carried_out(live):
    engine, backend, _, fake = live
    fake.script = [("say", '<tool_call>{"name": "act", "arguments": {"request": "open notepad"}}</tool_call>'),
                   ("call", "open", {"target": "notepad"}), ("say", "Notepad is open.")]
    run(engine, "Jarvis, I need to jot something down quickly")
    assert ("launch", "Notepad") in backend.calls or any("notepad" in str(c).lower() for c in backend.calls)
    assert fake.chats()[1]["model"] == "gemma4:12b"                       # the task went to the agent model


# ------------------------------------------------------------------ the three model roles
def test_desktop_requests_go_straight_to_the_agent_model(live):
    engine, backend, speaker, fake = live
    fake.script = [("call", "open", {"target": "outlook"}), ("say", "You have two unread emails.")]
    run(engine, "Jarvis, check my unread mail in outlook and summarise it")
    assert [b["model"] for b in fake.chats()] == ["gemma4:12b", "gemma4:12b"]
    assert len(fake.chats()[0]["tools"]) > 10                              # the full desktop tool set


def test_think_harder_uses_the_big_model(live):
    engine, _, speaker, fake = live
    fake.script = [("say", "Here is the careful answer.")]
    run(engine, "Jarvis, think harder about why my startup should pick Postgres")
    assert fake.chats()[0]["model"] == "qwen3.8:27b"


def test_agent_falls_back_when_its_model_is_missing(live):
    engine, backend, speaker, fake = live
    answered = []

    def chat(model, *a, **kw):
        answered.append(model)
        if model == "gemma4:12b":
            raise ollama.OllamaError(404, "model 'gemma4:12b' not found")
        return "Done.", []
    engine.brain.providers[0].ask = lambda model, *a, **kw: chat(model)
    run(engine, "Jarvis, open the downloads folder and sort by date")
    assert answered[:2] == ["gemma4:12b", "qwen3.8:27b"]


# ------------------------------------------------------------------ web answers (no key, no cloud model)
def test_search_the_internet_answers_aloud_without_a_browser(live, monkeypatch):
    engine, backend, speaker, fake = live
    seen = []

    def fake_search(query, home=""):
        seen.append((query, home))
        f = websearch.Findings(query)
        f.facts.append("Weather in Pune, Maharashtra, India now: 27.4°C, partly cloudy, humidity 48%.")
        f.results.append(websearch.Result("Pune weather", "https://www.accuweather.com/pune", "27°C partly cloudy"))
        return f
    monkeypatch.setattr(websearch, "search", fake_search)
    fake.script = [("say", "It is about 27 degrees and partly cloudy in Pune right now.")]
    run(engine, "Jarvis, search the internet for Pune weather")
    assert seen == [("pune weather", "Pune")]
    assert not any(c[0] == "open_url" for c in backend.calls)
    assert "27 degrees" in " ".join(speaker.said)
    body = fake.chats()[0]
    assert body["model"] == "qwen3.5:4b" and "27.4°C" in body["messages"][0]["content"]


def test_web_answer_never_speaks_a_figure_it_did_not_find(live, monkeypatch):
    engine, _, speaker, fake = live
    f = websearch.Findings("gold price")
    f.results.append(websearch.Result("Gold rate today", "https://x.example", "24 carat gold is 7,812 rupees a gram."))
    monkeypatch.setattr(websearch, "search", lambda q, home="": f)
    fake.script = [("say", "Gold is 7,812 rupees a gram today. Silver is 95 rupees.")]
    run(engine, "Jarvis, what is the gold rate today")
    spoken = " ".join(speaker.said)
    assert "7,812" in spoken and "95" not in spoken


def test_conversation_model_can_ask_for_a_search(live, monkeypatch):
    engine, _, speaker, fake = live
    f = websearch.Findings("ceo of infosys")
    f.results.append(websearch.Result("Infosys leadership", "https://infosys.com", "Salil Parekh is the CEO of Infosys."))
    monkeypatch.setattr(websearch, "search", lambda q, home="": f)
    fake.script = [("call", "web_search", {"query": "ceo of infosys"}), ("say", "Salil Parekh is the CEO of Infosys.")]
    run(engine, "Jarvis, who runs Infosys these days")
    assert speaker.said[-1] == "Salil Parekh is the CEO of Infosys."


def test_nothing_found_offers_the_browser(live, monkeypatch):
    engine, backend, speaker, fake = live
    monkeypatch.setattr(websearch, "search", lambda q, home="": websearch.Findings(q))
    run(engine, "Jarvis, search the internet for zzqx flurble")
    assert "could not find" in speaker.said[-1] and not fake.chats()


# ------------------------------------------------------------------ live conversation
def test_follow_up_needs_no_wake_word_and_remembers_the_conversation(live):
    engine, _, speaker, fake = live
    fake.script = [("say", "Paris is the capital of France."), ("say", "About two point one million people.")]
    run(engine, "Jarvis, what is the capital of France")
    run(engine, "and how many people live there")
    messages = fake.chats()[1]["messages"]
    assert any(m["role"] == "assistant" and "Paris" in m["content"] for m in messages)
    assert speaker.said[-1] == "About two point one million people."


def test_background_talk_in_follow_up_window_is_ignored(live):
    engine, _, speaker, fake = live
    fake.script = [("say", "Sure."), ("say", "<silent>")]
    run(engine, "Jarvis, let's chat for a bit")
    said = len(speaker.said)
    run(engine, "so I miss why")
    assert "did not say your name" in fake.chats()[1]["messages"][-1]["content"]
    assert len(speaker.said) == said                                         # stayed quiet


def test_noise_and_filler_never_reach_the_model(live):
    engine, _, _, fake = live
    engine.wake()
    assert engine.hear("uh um hmm") is None
    assert engine.hear("Thanks for watching!") is None
    assert not fake.chats()


def test_stutters_are_cleaned_before_the_model_sees_them(live):
    engine, _, _, fake = live
    fake.script = [("say", "Sure.")]
    run(engine, "Jarvis, can you can you ple can you please tell me a fun fact")
    assert fake.chats()[0]["messages"][-1]["content"].endswith("can you please tell me a fun fact")


def test_talking_over_jarvis_stops_the_answer_being_written(live):
    engine, _, speaker, fake = live
    fake.pause = 0.05
    fake.script = [("say", "This is a very long answer that goes on and on. " * 6)]
    fut = engine.hear("Jarvis, tell me a long story")
    time.sleep(0.6)
    engine.interrupt()
    fut.result(timeout=10)
    assert speaker.stopped >= 1
    assert len(" ".join(speaker.said)) < 200                                # it stopped part-way


def test_garbled_model_output_is_never_spoken(live):
    engine, _, speaker, fake = live
    fake.script = [("say", "<think>the user wants a greeting</think>**Hello!** 😊 I'm here.<|im_end|>")]
    run(engine, "Jarvis, greet me")
    spoken = " ".join(speaker.said)
    assert spoken == "Hello! I'm here." and "think" not in spoken


def test_warm_up_loads_agent_then_talk_model(live):
    engine, _, _, fake = live
    assert engine.brain.warm() == ["gemma4:12b", "qwen3.5:4b"]
    bodies = fake.chats()
    assert [b["model"] for b in bodies] == ["gemma4:12b", "qwen3.5:4b"]
    assert all(b["options"]["num_ctx"] == 16384 and b["options"]["num_predict"] == 1 for b in bodies)


# ------------------------------------------------------------------ filters
def test_for_speech_cleans_markdown_links_emoji_and_reasoning():
    out = for_speech("<think>x</think>**Sure!** Here:\n- It is **28°C** 🌤️\n- See https://www.accuweather.com/en/in/pune")
    assert out == "Sure! Here: It is 28°C. See accuweather.com."
    assert for_speech("Okay 好的 the the the answer is 42.<|im_end|>") == "Okay the answer is 42."
    assert "code" in for_speech("```py\nprint(1)\n```")


def test_stream_cleaner_handles_tags_split_across_pieces():
    s, out = StreamCleaner(), ""
    text = "<think>planning</think>Hi there.<tool_call>{}</tool_call> Bye.<|im_end|>"
    for i in range(0, len(text), 3):
        out += s.feed(text[i:i + 3])
    out += s.flush()
    assert " ".join(out.split()) == "Hi there. Bye."


def test_transcript_tidying_and_noise():
    assert tidy_transcript("Can you can you ple can you please open the admin panel") == \
        "Can you please open the admin panel"
    assert tidy_transcript("uh open um chrome") == "open chrome"
    assert tidy_transcript("I am very very tired") == "I am very very tired"
    assert is_noise("um uh") and is_noise("字幕 字幕") and is_noise("go go go go go")
    assert not is_noise("stop") and not is_noise("thank you") and not is_noise("open chrome")


def test_search_parsers_and_relevance():
    bing = websearch.parse_bing((DATA / "bing_sample.html").read_text(encoding="utf-8", errors="replace"))
    assert len(bing) == 10 and bing[0].url.startswith("https://www.nadyoga.org/")       # real Bing page, links decoded
    assert websearch.relevant(bing, "pune weather") == []                               # unrelated pages are dropped
    assert websearch.weather_place("Mumbai weather", "Pune") == "Mumbai"
    assert websearch.weather_place("search the internet for Pune weather", "X") == "Pune"
    assert websearch.weather_place("will it rain today", "Pune") == "Pune"
    assert websearch.weather_place("weather forecast for New Delhi tomorrow?", "Pune") == "New Delhi"


# ------------------------------------------------------------------ talking over Jarvis
from jarvis.echo import foreign_words, owner_is_talking, owner_part  # noqa: E402

SAID = ["Sir, the RTX 5060 Ti costs around ₹49,999 on Amazon and Flipkart right now."]


def test_jarvis_own_voice_is_not_taken_for_the_owner():
    assert not owner_is_talking("the RTX fifty sixty ti costs around forty nine", SAID)   # numbers as spoken
    assert not owner_is_talking("amazon and flip cart right now", SAID)                  # split word
    assert not foreign_words("Sir the RTX 5060 Ti costs around", SAID)


def test_owner_talking_over_jarvis_is_noticed_and_their_words_kept():
    assert owner_is_talking("costs around forty stop", SAID)                          # a stop word at once
    assert owner_is_talking("Sir the RTX costs no no open the brave browser", SAID)
    assert owner_part("Sir the RTX costs no no open the brave browser", SAID) == "no no open the brave browser"
    assert owner_part("on amazon and flipkart right now tell me about the 5070", SAID) == "tell me about the 5070"


def test_interrupting_cancels_the_answer_and_the_new_request_is_handled(live):
    engine, _, speaker, fake = live
    fake.pause = 0.05
    fake.script = [("say", "Here is a long explanation of graphics cards. " * 8), ("say", "Opening Brave now.")]
    first = engine.hear("Jarvis, explain graphics cards to me")
    time.sleep(0.5)
    engine.interrupt()                                   # what __main__ does when the owner talks over it
    second = engine.submit_text("no no tell me something short instead")
    first.result(timeout=10)
    second.result(timeout=10)
    assert speaker.stopped >= 1
    assert speaker.said[-1] == "Opening Brave now."
    assert fake.chats()[-1]["messages"][-1]["content"].endswith("no no tell me something short instead")


# ------------------------------------------------------------------ language
def test_asking_for_hindi_switches_prompts_voice_and_stock_lines(live):
    engine, _, speaker, fake = live
    speaker.language = "en"
    fake.script = [("say", "जी सर, अब मैं हिंदी में बात करूँगी।")]
    run(engine, "Jarvis, talk to me in Hindi")
    assert engine.brain.language == "hindi" and speaker.language == "hi"
    assert "Devanagari" in fake.chats()[0]["messages"][0]["content"]
    assert speaker.said[-1] == "जी सर, अब मैं हिंदी में बात करूँगी।"            # Devanagari survives the filter
    engine.persona.plain = False
    assert engine.persona.working() in ("एक मिनट सर।", "जी सर, कर रही हूँ।")
    fake.script = [("say", "Sure sir, back to English.")]
    run(engine, "Jarvis, reply in English from now")
    assert engine.brain.language == "english" and speaker.language == "en"


def test_english_prompt_asks_for_indian_english_not_british():
    brain = Brain(Config())
    rule = brain.language_rule()
    assert "Indian English" in rule and "certainly" in rule
    assert "Indian English" in brain._system()


def test_marathi_request_forms():
    from jarvis.brain import requested_language
    assert requested_language("Marathi madhe bol") == "marathi"
    assert requested_language("can you speak in Marathi please") == "marathi"
    assert requested_language("hindi mein baat karo") == "hindi"
    assert requested_language("translate this to Hindi") is None
    assert requested_language("what is the capital of India") is None


# ------------------------------------------------------------------ Indian English pronunciation
def test_indian_english_sounds_and_numbers(tmp_path):
    from jarvis import indian_english as ie
    (tmp_path / "lexicon-us-en.txt").write_text(
        "today t ə d ˈ A\nwater w ˈ ɔ ɾ ə ɹ\nthank θ ˈ æ ŋ k\nvery v ˈ ɛ ɹ i\ngo ɡ ˌ O\nhot h ˈ ɑ t\n", encoding="utf-8")
    words = {ln.split()[0]: ln.split()[1:] for ln in ie.build(tmp_path).read_text(encoding="utf-8").splitlines()[1:]}
    assert words["today"] == "ʈ ə ɖ ˈ e ː".split() and words["water"] == "ʋ ˈ ɔ ʈ ə ɾ".split()
    assert words["thank"][:2] == ["t", "ʰ"] and words["very"][0] == "ʋ" and words["go"][-2:] == ["o", "ː"]
    assert words["sir"] == "s ˈ ə ɾ".split()
    assert ie.spell_out("₹1,25,000") == "one lakh twenty five thousand rupees"
    assert ie.spell_out("RTX 5060 in 2026, 27.4°C, 48%") == \
        "RTX fifty sixty in twenty twenty six, twenty seven point four degrees, forty eight percent"


def test_persona_speaks_indian_english():
    from jarvis.persona import _ACK, _WAKE, _WORKING
    british = ("Certainly", "As you wish", "Very good", "At your service", "Right away", "Consider it done")
    assert not any(b in line for line in _ACK + _WAKE + _WORKING for b in british)


@pytest.mark.skipif(not (Path(__file__).parent.parent / "models" / "kokoro-int8-multi-lang-v1_0" / "model.int8.onnx").exists(),
                    reason="voice model not downloaded")
def test_indian_voice_speaks_english_hindi_and_marathi():
    from jarvis.tts import Speaker
    sp = Speaker("indian", 31, 1.1, 2, playback=False)
    assert sp._indian is not None
    for language, text in (("en", "Yes sir, opening the browser."), ("hi", "जी सर, ब्राउज़र खोल रही हूँ।"),
                           ("mr", "हो सर, ब्राउझर उघडते.")):
        sp.language = language
        audio, rate = sp.synthesize(text)
        assert rate == 24000 and len(audio) > rate * 0.8
    assert "ʈ" in sp._indian.phonemes("today")                         # retroflex: Indian English
    assert sp._indian.lookup("opened") is not None                       # inflected forms are made from the base word

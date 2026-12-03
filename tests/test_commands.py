"""Command understanding and execution, run against the dry-run backend (no Windows needed)."""
import time

import pytest

from jarvis.actions.backend import DryRunBackend
from jarvis.actions.matching import best, best_window
from jarvis.config import Config
from jarvis.engine import Engine
from jarvis.nlu.parser import parse, parse_keys, rescue, to_number
from jarvis.nlu.router import validate


def tools(text):
    intents, leftovers = parse(text)
    return [(i.tool, i.args) for i in intents], leftovers


@pytest.mark.parametrize("text,expected", [
    ("open chrome", [("open", {"target": "chrome"})]),
    ("Open Chrome.", [("open", {"target": "chrome"})]),
    ("can you please open the calculator", [("open", {"target": "calculator"})]),
    ("launch visual studio code please", [("open", {"target": "visual studio code"})]),
    ("open chrome and notepad", [("open", {"target": "chrome"}), ("open", {"target": "notepad"})]),
    ("open chrome, notepad and calculator",
     [("open", {"target": "chrome"}), ("open", {"target": "notepad"}), ("open", {"target": "calculator"})]),
    ("open notepad and type hello world",
     [("open", {"target": "notepad"}), ("type_text", {"text": "hello world"})]),
    ("open youtube then turn the volume up",
     [("open", {"target": "youtube"}), ("volume", {"change": 10})]),
    ("go to github dot com", [("open", {"target": "github dot com", "prefer": "url"})]),
    ("switch to chrome", [("focus_window", {"target": "chrome"})]),
    ("close this", [("close_window", {"target": ""})]),
    ("close notepad", [("close_window", {"target": "notepad"})]),
    ("minimize this window", [("window_state", {"state": "minimize", "target": ""})]),
    ("maximise chrome", [("window_state", {"state": "maximize", "target": "chrome"})]),
    ("type Hello there, General Kenobi", [("type_text", {"text": "Hello there, General Kenobi"})]),
    ("send it", [("press_keys", {"keys": "enter"})]),
    ("press control shift t", [("press_keys", {"keys": "ctrl+shift+t"})]),
    ("press the save button", [("click_element", {"name": "save", "button": "left"})]),
    ("click on sign in", [("click_element", {"name": "sign in", "button": "left"})]),
    ("double click the recycle bin icon", [("click_element", {"name": "recycle bin", "button": "double"})]),
    ("search for cats and dogs", [("web_search", {"query": "cats and dogs", "engine": "google"})]),
    ("search youtube for lo-fi music", [("web_search", {"query": "lo-fi music", "engine": "youtube"})]),
    ("play despacito on youtube", [("web_search", {"query": "despacito", "engine": "youtube"})]),
    ("volume down", [("volume", {"change": -10})]),
    ("set the volume to fifty percent", [("volume", {"set": 50})]),
    ("mute", [("volume", {"mute": True})]),
    ("pause the music", [("media", {"key": "playpause"})]),
    ("scroll down a lot", [("scroll", {"direction": "down", "amount": 12})]),
    ("copy that and paste", [("press_keys", {"keys": "ctrl+c"}), ("press_keys", {"keys": "ctrl+v"})]),
    ("new tab", [("press_keys", {"keys": "ctrl+t"})]),
    ("what's on my screen", [("read_screen", {})]),
    ("read this", [("read_screen", {})]),
    ("take a screenshot", [("screenshot", {})]),
    ("what time is it", [("tell_time", {})]),
    ("set a timer for five minutes", [("timer", {"seconds": 300})]),
    ("lock the computer", [("lock", {})]),
    ("shut down the computer", [("power", {"action": "shutdown"})]),
    ("start dictation", [("dictation", {"on": True})]),
    ("stop dictation", [("dictation", {"on": False})]),
    ("go to sleep", [("sleep", {})]),
    ("snap this window to the left", [("press_keys", {"keys": "win+left"})]),
    ("open the file quarterly report", [("open_file", {"query": "quarterly report"})]),
    ("minimized this window and opened YouTube",
     [("window_state", {"state": "minimize", "target": ""}), ("open", {"target": "YouTube".lower()})]),
    ("set the volume to 50%", [("volume", {"set": 50})]),
])
def test_parse(text, expected):
    got, leftovers = tools(text)
    assert got == expected
    assert leftovers == []


def test_unknown_goes_to_leftovers():
    got, leftovers = tools("what is the capital of france")
    assert got == [] and leftovers == ["what is the capital of france"]
    got, leftovers = tools("open chrome and recalibrate the arc reactor")
    assert got == [("open", {"target": "chrome"})] and leftovers == ["recalibrate the arc reactor"]


def test_numbers_and_keys():
    assert to_number("twenty five") == 25 and to_number("7") == 7 and to_number("banana") is None
    assert parse_keys("alt f4") == "alt+f4" and parse_keys("save") is None


def test_matching():
    apps = {n: n for n in ["Google Chrome", "Word", "WordPad", "Visual Studio Code", "Notepad", "Calculator"]}
    assert best("chrome", apps) == "Google Chrome"
    assert best("word", apps) == "Word"
    assert best("vs code", apps) == "Visual Studio Code"
    assert best("note pad", apps) == "Notepad"
    assert best("calculater", apps) == "Calculator"
    assert best("photoshop", apps) is None
    b = DryRunBackend()
    assert best_window("chrome", b.windows).handle == 1
    assert best_window("visual studio code", b.windows).handle == 2
    assert best_window("gmail", b.windows).handle == 1
    assert best_window("spotify", b.windows) is None


# ------------------------------------------------------------------ engine
class FakeSpeaker:
    speaking = False

    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.said.append("<stop>")

    def spoke_within(self, s):
        return False


@pytest.fixture
def jarvis():
    backend, speaker = DryRunBackend(), FakeSpeaker()
    engine = Engine(Config(persona="plain"), backend, speaker=speaker)
    return engine, backend, speaker


def run(engine, text, **kw):
    fut = engine.hear(text, **kw)
    return fut.result(timeout=5) if fut else None


def test_ignored_without_wake_word(jarvis):
    engine, backend, _ = jarvis
    assert run(engine, "open chrome") is None
    assert backend.calls == []


def test_wake_and_command_in_one_breath(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "Hey Jarvis, open Chrome and Notepad.")
    assert backend.calls == [("launch", "Google Chrome"), ("launch", "Notepad")]
    assert speaker.said == ["Opening Google Chrome and Notepad."]


def test_misheard_wake_word_and_follow_up(jarvis):
    engine, backend, _ = jarvis
    run(engine, "Jervis switch to VS code")
    assert backend.calls[-1] == ("focus", "main.py - hands-free-assistant - Visual Studio Code")
    run(engine, "scroll down")                       # follow-up window: no wake word needed
    assert backend.calls[-1] == ("scroll", -6)
    run(engine, "open youtube, Jarvis")              # wake word at the end
    assert backend.calls[-1] == ("open_url", "https://www.youtube.com")


def test_wake_only_then_command(jarvis):
    engine, backend, speaker = jarvis
    assert run(engine, "Jarvis.") is None
    assert speaker.said == ["Yes?"]
    run(engine, "what window is this")
    assert "Gmail" in speaker.said[-1]


def test_sites_urls_folders_search(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis go to github dot com")
    run(engine, "jarvis open downloads")
    run(engine, "jarvis search for mechanical keyboards")
    assert backend.calls[0] == ("open_url", "https://github.com")
    assert backend.calls[1][0] == "open_path" and backend.calls[1][1].endswith("Downloads")
    assert backend.calls[2] == ("open_url", "https://www.google.com/search?q=mechanical+keyboards")


def test_screen_awareness(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "jarvis click compose")
    assert backend.calls[-1] == ("click_control", "Compose", "left")
    run(engine, "jarvis click download now")          # not a control: found by OCR
    assert backend.calls[-1] == ("click_at", 640, 480, "left")
    run(engine, "jarvis click the flux capacitor")
    assert "can't see" in speaker.said[-1]
    run(engine, "jarvis read this")
    assert "Quarterly report" in speaker.said[-1]


def test_sensitive_needs_confirmation(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "jarvis shut down the computer")
    assert backend.calls == [] and "confirm" in speaker.said[-1].lower()
    run(engine, "cancel")
    assert backend.calls == [] and speaker.said[-1] == "Cancelled."
    run(engine, "jarvis restart the computer")
    run(engine, "confirm")
    assert backend.calls == [("power", "restart")]


def test_dictation_mode(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis start dictation")
    assert engine.dictating
    engine.hear("Dear team, the build is green.")
    assert backend.calls[-1] == ("type", "Dear team, the build is green. ")
    engine.hear("Stop dictation.")
    assert not engine.dictating


def test_own_voice_is_ignored(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis open notepad")
    n = len(backend.calls)
    assert engine.hear("opening notepad", overlapped=True) is None
    assert len(backend.calls) == n


def test_unknown_command_without_llm(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "jarvis recalibrate the arc reactor")
    assert backend.calls == [] and speaker.said[-1].startswith("I heard: recalibrate the arc reactor")


def test_misheard_verbs_are_corrected(jarvis):
    engine, backend, speaker = jarvis
    assert rescue("One chrome.") == "open chrome"
    assert rescue("Sunday") == "send it"
    assert rescue("what a lovely day") is None
    assert rescue("sent good morning to pop on WhatsApp.") == "send good morning to pop on whatsapp"
    run(engine, "Jarvis.")                           # bare wake word, then the command
    run(engine, "One chrome.")
    assert backend.calls == [("launch", "Google Chrome")]
    run(engine, "Jarvis.")
    run(engine, "Douglas.")                          # hopeless: say what was heard instead of silence
    assert speaker.said[-1].startswith("I heard: Douglas")


def test_commands_run_concurrently(jarvis):
    engine, backend, _ = jarvis
    slow = backend.open_url
    backend.open_url = lambda url: (time.sleep(0.5), slow(url))
    t0 = time.monotonic()
    a = engine.hear("jarvis open youtube")
    b = engine.hear("jarvis volume up")
    b.result(timeout=5)
    assert time.monotonic() - t0 < 0.4               # second command did not wait for the first
    a.result(timeout=5)
    assert ("volume_change", 10) in backend.calls and ("open_url", "https://www.youtube.com") in backend.calls


@pytest.mark.parametrize("text,expected", [
    ("open the chat with Rahul in WhatsApp", ("open_chat", {"name": "rahul", "app": "whatsapp"})),
    ("open Rahul's chat on whatsapp", ("open_chat", {"name": "rahul", "app": "whatsapp"})),
    ("open design team in slack", ("open_chat", {"name": "design team", "app": "slack"})),
    ("message Mom on WhatsApp saying I'll be late tonight",
     ("message", {"name": "mom", "text": "I'll be late tonight", "app": "whatsapp"})),
    ("go and search this in chrome", ("web_search", {"query": "this", "engine": "google", "browser": "chrome"})),
    ("search for hotels in goa", ("web_search", {"query": "hotels in goa", "engine": "google"})),
    ("search for invoice in file explorer", ("app_search", {"query": "invoice", "app": "file explorer"})),
    ("play lofi beats on spotify", ("app_search", {"query": "lofi beats", "app": "spotify"})),
    ("open youtube in chrome", ("open", {"target": "youtube", "browser": "chrome"})),
    ("click terms and conditions", ("click_element", {"name": "terms and conditions", "button": "left"})),
])
def test_parse_in_app(text, expected):
    intents, leftovers = parse(text)
    assert [(i.tool, i.args) for i in intents] == [expected] and leftovers == []


def test_click_then_type_is_two_steps():
    intents, _ = parse("click search and type hello")
    assert [(i.tool, i.args) for i in intents] == [
        ("click_element", {"name": "search", "button": "left"}), ("type_text", {"text": "hello"})]


def test_open_chat_and_message(jarvis):
    engine, backend, speaker = jarvis
    backend.windows.append(type(backend.windows[0])(4, "WhatsApp", "WhatsApp"))
    run(engine, "jarvis open the chat with Rahul in WhatsApp")
    assert backend.calls == [("focus", "WhatsApp"), ("click_control", "Search", "left"), ("hotkey", "ctrl+a"),
                             ("type", "rahul"), ("click_control", "Rahul Sharma", "left")]
    backend.calls.clear()
    run(engine, "jarvis message Mom on WhatsApp saying I'll be late tonight")
    assert backend.calls[-1] == ("type", "I'll be late tonight")
    assert "send it" in speaker.said[-1]
    assert not any(c == ("hotkey", "enter") for c in backend.calls)      # never sent without being told
    run(engine, "send it")
    assert backend.calls[-1] == ("hotkey", "enter")


def test_chat_app_is_started_if_closed(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis open Priya's chat on whatsapp")
    assert backend.calls[0] == ("launch", "WhatsApp")


def test_search_selection_in_browser(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "jarvis go and search this in chrome")
    assert backend.calls == [("open_url", "https://www.google.com/search?q=quantum+error+correction", "chrome")]
    backend.selection = ""
    run(engine, "jarvis search this")
    assert "Nothing is selected" in speaker.said[-1]
    run(engine, "jarvis play lofi beats on spotify")
    assert backend.calls[-1] == ("open_url", "spotify:search:lofi%20beats")


def test_router_output_is_validated():
    intents, say = validate({"actions": [
        {"tool": "open", "args": {"target": "spotify", "evil": "x"}},
        {"tool": "format_disk", "args": {}},
        {"tool": "sleep", "args": {}},
        {"tool": "volume", "args": {"set": "40"}},
    ], "say": " Done. "})
    assert [(i.tool, i.args) for i in intents] == [("open", {"target": "spotify"}), ("volume", {"set": 40})]
    assert say == "Done."


def test_own_voice_is_trimmed_not_discarded():
    import numpy as np
    from jarvis.echo import trim_own_voice
    phrase = np.ones(32000, dtype=np.float32)                 # 2 s that began at t=10.0
    # Jarvis stopped talking at t=10.4: the first 0.58 s (0.4 + guard) is cut, the rest is kept
    kept, overlapped = trim_own_voice(phrase, 10.0, 10.4, speaking=False)
    assert not overlapped and len(kept) == 32000 - int(0.58 * 16000)
    # Jarvis was quiet well before: untouched
    kept, overlapped = trim_own_voice(phrase, 10.0, 8.0, speaking=False)
    assert not overlapped and len(kept) == 32000
    # almost all of it was Jarvis's voice, or it is still talking: only a wake word may get through
    assert trim_own_voice(phrase, 10.0, 11.9, speaking=False)[1] is True
    assert trim_own_voice(phrase, 10.0, 0.0, speaking=True)[1] is True


# ------------------------------------------------------- context and persona
@pytest.mark.parametrize("text,expected", [
    ("open WhatsApp and search Karthik", [("app_search", {"query": "karthik", "app": "whatsapp"})]),
    ("open whatsapp and search for Karthik", [("app_search", {"query": "karthik", "app": "whatsapp"})]),
    ("open youtube and search for lofi beats", [("web_search", {"query": "lofi beats", "engine": "youtube"})]),
    ("open chrome and search for cheap flights",
     [("web_search", {"query": "cheap flights", "engine": "google", "browser": "chrome"})]),
    ("open spotify and search for coldplay", [("app_search", {"query": "coldplay", "app": "spotify"})]),
    ("open whatsapp and search the web for karthik",
     [("open", {"target": "whatsapp"}), ("web_search", {"query": "karthik", "engine": "google"})]),
    ("open whatsapp and open the chat with Karthik", [("open_chat", {"name": "karthik", "app": "whatsapp"})]),
    ("open slack and message Priya saying on my way",
     [("message", {"name": "priya", "text": "on my way", "app": "slack"})]),
    ("open whatsapp and chrome", [("open", {"target": "whatsapp"}), ("open", {"target": "chrome"})]),
    ("tell him I'm running late", [("message", {"name": "him", "text": "I'm running late", "app": "whatsapp"})]),
    ("status report", [("system_status", {})]),
    ("what's my battery", [("system_status", {"what": "battery"})]),
    ("what's the weather in Pune", [("weather", {"place": "pune"})]),
    ("thank you", [("thanks", {})]),
    ("how are you", [("how_are_you", {})]),
    ("tell me a joke", [("joke", {})]),
])
def test_context_and_small_talk(text, expected):
    intents, leftovers = parse(text)
    assert [(i.tool, i.args) for i in intents] == expected and leftovers == []


def test_whatsapp_search_stays_in_whatsapp(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis open WhatsApp and search Karthik")
    assert not any(c[0] == "open_url" for c in backend.calls)            # nothing went to the browser
    assert backend.calls[0] == ("launch", "WhatsApp") and ("type", "karthik") in backend.calls


def test_bare_search_uses_the_app_in_front(jarvis):
    engine, backend, _ = jarvis
    backend.windows.insert(0, type(backend.windows[0])(9, "WhatsApp", "WhatsApp"))    # WhatsApp is active
    run(engine, "jarvis search Karthik")
    assert ("type", "karthik") in backend.calls and not any(c[0] == "open_url" for c in backend.calls)
    backend.calls.clear()
    run(engine, "jarvis google Karthik")                                  # asking for the web still works
    assert backend.calls == [("open_url", "https://www.google.com/search?q=karthik")]


def test_pronoun_refers_to_last_contact(jarvis):
    engine, backend, speaker = jarvis
    backend.windows.append(type(backend.windows[0])(4, "WhatsApp", "WhatsApp"))
    run(engine, "jarvis open Rahul's chat in whatsapp")
    backend.calls.clear()
    run(engine, "tell him I'm running late")
    assert ("type", "rahul") in backend.calls and backend.calls[-1] == ("type", "I'm running late")
    assert "Rahul" in speaker.said[-1]


def test_questions_are_looked_up_without_an_llm(jarvis):
    engine, backend, speaker = jarvis
    run(engine, "jarvis what is the capital of france")
    assert backend.calls == [("open_url", "https://www.google.com/search?q=what+is+the+capital+of+france")]
    run(engine, "jarvis status report")
    assert "Battery at 82 percent" in speaker.said[-1] and "nominal" in speaker.said[-1]


def test_jarvis_persona():
    backend, speaker = DryRunBackend(), FakeSpeaker()
    engine = Engine(Config(), backend, speaker=speaker)                  # default persona, address "sir"
    engine.hear("Jarvis.")
    assert "sir" in speaker.said[-1].lower()
    engine.hear("jarvis switch to chrome").result(timeout=5)
    assert "sir" in speaker.said[-1]                                      # spoken acknowledgement
    engine.hear("jarvis recalibrate the arc reactor").result(timeout=5)
    assert "recalibrate the arc reactor" in speaker.said[-1] and "sir" in speaker.said[-1]
    engine.hear("thank you").result(timeout=5)
    assert "sir" in speaker.said[-1]
    quiet = Engine(Config(address=""), DryRunBackend(), speaker=FakeSpeaker())
    quiet.hear("Jarvis.")
    assert "sir" not in quiet.speaker.said[-1].lower() and ", ?" not in quiet.speaker.said[-1]


# ------------------------------------------------ bugs seen in the real command log
@pytest.mark.parametrize("text,expected", [
    ("Type, hey dude, how are you?", [("type_text", {"text": "hey dude, how are you"})]),
    ("Search: mechanical keyboards", [("web_search", {"query": "mechanical keyboards", "engine": "google"})]),
    ("Send Hey dude, how are you to in WhatsApp?",
     [("type_text", {"text": "Hey dude, how are you", "send": True, "app": "whatsapp"})]),
    ("send good morning to Papa on WhatsApp",
     [("message", {"name": "papa", "text": "good morning", "app": "whatsapp", "send": True})]),
    ("send see you at five", [("type_text", {"text": "see you at five", "send": True})]),
    ("open my profile vibrant in the Chrome",
     [("open", {"target": "profile vibrant", "browser": "chrome"})]),
])
def test_real_log_phrases(text, expected):
    intents, leftovers = parse(text)
    assert [(i.tool, i.args) for i in intents] == expected and leftovers == []


def test_send_it_still_presses_enter():
    assert tools("send it") == ([("press_keys", {"keys": "enter"})], [])


def test_send_message_goes_out(jarvis):
    engine, backend, speaker = jarvis
    backend.windows.append(type(backend.windows[0])(4, "WhatsApp", "WhatsApp"))
    run(engine, "jarvis send good morning to Papa on WhatsApp")
    assert backend.calls[-2:] == [("type", "good morning"), ("hotkey", "enter")]
    assert speaker.said[-1] == "Sent to Papa."
    backend.calls.clear()
    run(engine, "jarvis send Hey dude, how are you to in WhatsApp")
    assert backend.calls == [("focus", "WhatsApp"), ("type", "Hey dude, how are you"), ("hotkey", "enter")]


def test_unknown_page_in_browser_is_searched_not_guessed(jarvis):
    engine, backend, _ = jarvis
    run(engine, "jarvis open my profile vibrant in the chrome")
    assert backend.calls == [("open_url", "https://www.google.com/search?q=profile+vibrant", "chrome")]


# ------------------------------------------------------------ live preview
def test_partial_wakes_on_the_name_and_shows_words(jarvis):
    engine, backend, speaker = jarvis
    seen = []
    engine.bus.on("*", seen.append)
    engine.partial("what a lovely day")                    # not addressed to Jarvis: nothing happens
    assert seen == [] and not engine.attentive
    engine.partial("Jarvis open")
    assert engine.attentive and engine.state == "listening"
    assert [e["event"] for e in seen] == ["state", "partial"] and backend.calls == []   # never acts early
    run(engine, "Jarvis open Notepad")
    assert backend.calls == [("launch", "Notepad")]


def test_partial_interrupts_speech_but_ignores_its_own_echo(jarvis):
    engine, backend, speaker = jarvis
    speaker.speaking = True
    speaker.said.append("Good morning, sir. Jarvis online and ready.")
    speaker.spoken = speaker.said
    engine.partial("Jarvis online and", overlapped=True)    # its own voice through the speakers
    assert "<stop>" not in speaker.said
    engine.partial("Jarvis stop", overlapped=True)          # the owner talking over it
    assert speaker.said[-1] == "<stop>"

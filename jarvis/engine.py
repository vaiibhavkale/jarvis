"""The orchestrator: transcript in, actions and speech out.

Each accepted utterance is handled on its own worker thread, so Jarvis keeps
listening (and can take another command) while an earlier one is still running.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from rapidfuzz import fuzz

from .actions import dev
from .actions.backend import Backend
from .actions.tools import TOOLS, Ctx, ToolError, _find_window, describe, resolvable, searchable_app
from .brain import _CONTINUE, BrainError, delegated_task, situation
from .config import LOGS_DIR, Config
from .events import Bus
from .nlu.parser import Intent, clean, parse, rescue
from .persona import Persona

log = logging.getLogger("jarvis.engine")

_GREETING = {"hey", "ok", "okay", "hi", "hello", "yo", "so", "and", "oh"}
_YES = re.compile(r"(?:yes|yeah|yep|yup|confirm|confirmed|do it|go ahead|sure|proceed|affirmative|okay|ok)"
                  r"(?: please| do it| go ahead)?", re.I)
_NO = re.compile(r"(?:no|nope|cancel|cancel that|don't|do not|stop|never ?mind|abort|negative)", re.I)
_NOISE = re.compile(r"^[\W_]*$|^\[.*\]$|^\(.*\)$")

# Tools whose spoken result is only a confirmation and can be silenced in settings.
_CONFIRMATIONS = {"open", "open_file", "web_search", "screenshot", "open_chat", "app_search"}
# After these, give the new window a moment before typing or clicking into it.
# Silent successes worth a short spoken acknowledgement ("Right away, sir").
_ACK_TOOLS = {"focus_window", "close_window", "window_state", "click_element", "app_search", "lock"}
_CANCEL = re.compile(r"(?:please )?(?:stop|cancel|stop it|stop that|leave it|never mind|forget it|abort)"
                     r"(?: it| that| please| now| the task)*[.!]*")
_NEW_CHAT = re.compile(r"(?:open|start|create|begin)(?: up)?(?: a)? new (?:ai |agent |copilot )?chat(?: here| in this)?")
# A leftover phrase that is a question gets looked up instead of "I don't know that one".
_QUESTION = re.compile(r"^(?:what|who|whom|whose|when|where|why|how|which|is|are|was|were|can|could|does|do|did|"
                       r"will|would|should|define|explain|tell me about|show me how)\b", re.I)
# Apps whose own search a bare "search X" should use when that app is in front of you.
_IN_APP_SEARCH = {"whatsapp": "whatsapp", "slack": "slack", "discord": "discord", "telegram": "telegram",
                  "teams": "teams", "spotify": "spotify"}
_EXPLICIT_WEB = re.compile(r"\b(?:google|web|internet|online|net)\b", re.I)
_NEEDS_SETTLE = {"type_text", "press_keys", "click_element", "scroll", "read_screen", "web_search"}


class _Escalate(Exception):
    """A built-in command could not be carried out; let the AI model try the whole request."""

    def __init__(self, done: list[str]) -> None:
        self.done = done


class Engine:
    def __init__(self, cfg: Config, backend: Backend, bus: Bus | None = None, speaker=None, router=None,
                 brain=None, memory=None) -> None:
        self.listen_for_answer = None
        self._question_pending = False
        self.flow_listening = threading.Event()
        self.cfg, self.backend, self.speaker, self.router = cfg, backend, speaker, router
        self.brain = brain
        self.memory = memory                 # long-term memory (jarvis.memory.Memory) or None
        self._brain_note = float("-inf")       # last time an AI failure was announced
        self._brain_turn = float("-inf")       # last time the AI model answered (a conversation is open)
        self._items: dict[int, dict] = {}     # what the AI model saw on its last look, by number
        self.bus = bus or Bus()
        self.muted = False
        self.dictating = False
        self._attentive_until = 0.0
        self._busy = 0
        self._pending: tuple[list[Intent], float] | None = None
        self._expecting = False          # True after a bare "Jarvis": the next phrase is meant for us
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cmd")
        self._wake = {w.lower() for w in cfg.wake_words} | {cfg.name.lower()}
        self._settle = 0.0 if backend.name == "dry-run" else 1.5
        self._sleep_timer: threading.Timer | None = None
        self.persona = Persona(cfg)
        self.ctx = Ctx(backend=backend, cfg=cfg, say=self.say, stop_speaking=self._stop_speaking,
                       sleep=self.sleep, set_dictation=self.set_dictation, schedule=self._schedule,
                       pause=(lambda s: None) if backend.name == "dry-run" else time.sleep,
                       persona=None if self.persona.plain else self.persona, store=memory)

    # ------------------------------------------------------------ state
    @property
    def attentive(self) -> bool:
        # While a task is running the owner can always say "stop" or add to it without the name.
        return time.monotonic() < self._attentive_until or bool(self.brain is not None and getattr(self.brain, "busy", False))

    @property
    def state(self) -> str:
        if self.muted:
            return "muted"
        if self._busy:
            return "thinking"
        if self.speaker is not None and self.speaker.speaking:
            return "speaking"
        if self.dictating:
            return "dictating"
        return "listening" if self.attentive or not self.cfg.require_wake_word else "asleep"

    def _emit_state(self) -> None:
        self.bus.emit("state", state=self.state)

    def _stay_attentive(self) -> None:
        # With an AI model connected this is a live conversation: stay with the owner for longer.
        window = self.cfg.follow_up_seconds
        if self.brain is not None and self.brain.available():
            window = max(window, self.cfg.live_seconds)
        self._attentive_until = time.monotonic() + window
        if self._sleep_timer:
            self._sleep_timer.cancel()
        self._sleep_timer = threading.Timer(window + 0.1, self._emit_state)
        self._sleep_timer.daemon = True
        self._sleep_timer.start()

    def on_speaking(self, speaking: bool) -> None:
        """Called by the speaker; the follow-up window starts when Jarvis stops talking."""
        if not speaking and self._question_pending:
            self._question_pending = False
            if self.listen_for_answer and not self.muted and not self.flow_listening.is_set():
                self.listen_for_answer()
        if not speaking and self.attentive:
            self._stay_attentive()
        self._emit_state()

    def wake(self) -> None:
        """Hotkey / tray: behave as if the wake word was just said."""
        self._stay_attentive()
        self._emit_state()

    def sleep(self) -> None:
        self._attentive_until = 0.0
        self._pending = None
        self._emit_state()

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self._attentive_until = 0.0
        self._emit_state()

    def set_dictation(self, on: bool) -> None:
        self.dictating = on
        self._emit_state()

    # ----------------------------------------------------------- speech
    def say(self, text: str) -> None:
        if not text:
            return
        self.bus.emit("reply", text=text)
        self._voice(text)

    def _stop_speaking(self) -> None:
        if self.speaker is not None:
            self.speaker.stop()

    def _schedule(self, seconds: float, label: str) -> None:
        def ring():
            self.say(f"Reminder: {label}." if label else "Your timer is done.")
        t = threading.Timer(seconds, ring)
        t.daemon = True
        t.start()

    # ------------------------------------------------------------ input
    def split_wake(self, text: str) -> tuple[bool, str]:
        """('Hey Jarvis, open Chrome') -> (True, 'open Chrome')."""
        words = text.strip().split()

        def is_wake(word: str) -> bool:
            k = re.sub(r"[^a-z]", "", word.lower().replace("'s", ""))
            return bool(k) and (k in self._wake or fuzz.ratio(k, self.cfg.name.lower()) >= 84)

        for i, w in enumerate(words[:3]):
            if is_wake(w) and all(re.sub(r"[^a-z]", "", p.lower()) in _GREETING for p in words[:i]):
                return True, " ".join(words[i + 1:]).lstrip(" ,.!?-")
        if len(words) > 1 and is_wake(words[-1]):
            return True, " ".join(words[:-1]).rstrip(" ,")
        return False, text.strip()

    def partial(self, text: str, overlapped: bool = False) -> None:
        """Words of a phrase still being spoken. Wakes Jarvis the moment its name is heard, shows the words
        live, and lets you interrupt it mid-sentence. Never acts: acting waits for the finished phrase."""
        text = (text or "").strip()
        if not text or self.muted or _NOISE.match(text):
            return
        woke, _ = self.split_wake(text)
        if overlapped:
            said = self.speaker.spoken[-1] if self.speaker is not None and getattr(self.speaker, "spoken", None) else ""
            if not woke or (said and fuzz.partial_ratio(text.lower(), said.lower()) >= 75):
                return                                  # that is Jarvis's own voice coming back
        if self.dictating and not woke:
            self.bus.emit("partial", text=text)
            return
        if not (woke or self.attentive or self._expecting or self._pending is not None
                or not self.cfg.require_wake_word):
            return                                      # not addressed to Jarvis
        if woke and self.speaker is not None and self.speaker.speaking:
            self.speaker.stop()                         # interrupted: stop talking at once
        was_listening = self.attentive
        self._stay_attentive()                          # still talking: keep the conversation open
        if not was_listening:
            self._emit_state()
        self.bus.emit("partial", text=text)

    def submit_text(self, text: str):
        """Handle a command submitted from the text field, even with the microphone muted."""
        text = text.strip()
        if not text or _NOISE.match(text):
            return None
        woke, rest = self.split_wake(text)
        self.bus.emit("heard", text=text, accepted=True)
        if woke and not clean(rest):
            self.say(self.persona.wake())
            return None
        self._stay_attentive()
        return self._pool.submit(self._process, rest, True)

    def hear(self, text: str, overlapped: bool = False):
        """Entry point for every transcript. Returns the Future handling it, or None if ignored."""
        text = (text or "").strip()
        if not text or _NOISE.match(text) or self.muted:
            return None
        woke, rest = self.split_wake(text)

        if overlapped and not woke:          # that was Jarvis's own voice, or you talking over it
            self.bus.emit("heard", text=text, accepted=False)
            return None

        if self.dictating and not woke:
            intents, _ = parse(text)
            if len(intents) == 1 and intents[0].tool == "dictation" and not intents[0].args.get("on"):
                self.set_dictation(False)
                self.say("Dictation off.")
                return None
            self.bus.emit("heard", text=text, accepted=True)
            try:
                self.backend.type_text(text + " ")
            except Exception:
                log.exception("dictation failed")
            return None

        if not woke and self.cfg.require_wake_word and not self.attentive and self._pending is None:
            self.bus.emit("heard", text=text, accepted=False)
            return None

        self.bus.emit("heard", text=text, accepted=True)
        if woke and self.speaker is not None and self.speaker.speaking:
            self.speaker.stop()             # barge-in
        if woke and not clean(rest):
            self._stay_attentive()
            self._expecting = True
            self._emit_state()
            self.say(self.persona.wake())
            return None

        self._stay_attentive()
        return self._pool.submit(self._process, rest, woke)

    # ---------------------------------------------------------- process
    def _process(self, command: str, explicit: bool = True) -> list[dict]:
        with self._lock:
            self._busy += 1
        self._emit_state()
        started = time.monotonic()
        results: list[dict] = []
        try:
            results = self._handle(command, explicit)
        except Exception:
            log.exception("command failed: %s", command)
            self.say("Something went wrong with that.")
        finally:
            with self._lock:
                self._busy -= 1
            self._stay_attentive()
            self._emit_state()
            self._log_command(command, results, time.monotonic() - started)
        return results

    def _handle(self, command: str, explicit: bool) -> list[dict]:
        cleaned = clean(command)

        if self._pending is not None:
            intents, expires = self._pending
            self._pending = None
            if time.monotonic() < expires:
                if _YES.fullmatch(cleaned):
                    return self._run(intents, confirmed=True)
                if _NO.fullmatch(cleaned):
                    self.say("Cancelled.")
                    return []

        # A task is running: "stop" cancels it; anything else is an extra instruction for it.
        brain = self.brain
        if brain is not None and getattr(brain, "busy", False):
            if _CANCEL.fullmatch(cleaned):
                brain.cancel()
                self._stop_speaking()
                return []
            brain.tell(command)
            self.bus.emit("action", tool="tell", args={"text": command}, ok=True, message="Noted.")
            return []
        # "continue", "yes", "done" after Jarvis stopped to wait for the owner: carry on with that task.
        if brain is not None and brain.available() and brain.resumable(cleaned) and _CONTINUE.fullmatch(cleaned):
            return self._think(command)

        search = self.ctx.memory.get("youtube_search")
        if search and time.monotonic() - search[2] < 120 and re.fullmatch(
            r"(?:please )?(?:open|play)(?: up)? (?:any|one|the first|that|this|the)(?: one)?"
            r"(?: of (?:his|her|their|the)| office)?(?: comedy)? videos?", cleaned, re.I
        ):
            return self._run([Intent("open_video_result", {}, command)])

        intents, leftovers = parse(command)
        if not intents:                      # nothing matched: was the verb misheard?
            fixed = rescue(command)
            if fixed:
                log.info("corrected %r -> %r", command, fixed)
                intents, leftovers = parse(fixed)
        intents = self._screen_context(intents)
        if _NEW_CHAT.fullmatch(cleaned) and self._editor_in_front():      # "open a new chat" in VS Code / Cursor
            intents, leftovers = [Intent("editor_chat", {}, command)], []

        # In the middle of an AI conversation one word ("continue", "yes", "the second one") is an answer.
        in_talk = time.monotonic() - self._brain_turn < max(self.cfg.follow_up_seconds, self.cfg.live_seconds)

        # Anything the fixed commands cannot carry out with certainty goes to the AI model.
        if self.brain is not None and self.brain.available() and (len(cleaned.split()) >= 2 or in_talk) \
                and (delegated_task(command) or not self._certain(intents, leftovers)):
            try:
                return self._think(command)
            except BrainError as e:
                reason = str(e)
                log.warning("AI model unavailable (%s); using built-in commands. Detail: %s", reason,
                            self.brain.last_error)
                self.bus.emit("brain", ok=False, reason=reason, detail=self.brain.last_error)
                if time.monotonic() - self._brain_note > 60:          # say why, but not on every command
                    self._brain_note = time.monotonic()
                    self.say({"key-rejected": "My AI key was rejected. Please check it in Settings.",
                              "rate-limited": "I have reached my thinking limit for the moment. Simple commands still work.",
                              "offline": "I cannot reach my AI model. Check the internet connection.",
                              "busy": "My AI models are not answering right now. Simple commands still work."}.get(
                                  reason, "My AI model returned an error, so I am limited to simple commands. "
                                          "The details are in the conversation window."))
        reply = ""
        if leftovers and explicit and self.router is not None and self.router.available():
            try:
                windows = [w.title for w in self.backend.list_windows()]
                routed, reply = self.router.route(" and ".join(leftovers), windows)
                intents += routed
                leftovers = []
            except Exception as e:
                log.warning("LLM router failed: %s", e)

        if leftovers and (explicit or self._expecting):       # no LLM: at least look questions up
            for phrase in list(leftovers):
                if _QUESTION.match(phrase) and len(phrase.split()) >= 3:
                    intents.append(Intent("lookup", {"question": phrase}, raw=phrase, source="fallback"))
                    leftovers.remove(phrase)

        if not intents and not reply:
            heard = clean(command)[:60]
            if explicit or self._expecting:
                self.say(self.persona.unknown(heard))
            else:                            # follow-up window: could be background talk, stay quiet
                self.bus.emit("status", text=f"Heard \u201c{heard}\u201d - not a command")
            self._expecting = False
            return []
        self._expecting = False

        can_think = self.brain is not None and self.brain.available() and len(cleaned.split()) >= 2
        try:
            results = self._run(intents, escalate=can_think)
        except _Escalate as failed:
            note = f" (Already done: {', '.join(failed.done)}. Do the rest.)" if failed.done else ""
            try:
                return self._think(command + note)
            except BrainError as e:
                log.warning("AI model unavailable (%s)", e)
                self.bus.emit("brain", ok=False, reason=str(e), detail=self.brain.last_error)
                results = self._run(intents)             # speak the built-in command's own error
        if reply:
            self.say(reply)
        elif leftovers and explicit:
            self.say("I didn't understand: " + ", ".join(leftovers) + ".")
        return results

    def _run(self, intents: list[Intent], confirmed: bool = False, escalate: bool = False) -> list[dict]:
        results, spoken = [], []
        previous = ""
        for n, intent in enumerate(intents):
            tool = TOOLS.get(intent.tool)
            if tool is None:
                continue
            if tool.tier == "sensitive" and self.cfg.confirm_sensitive and not confirmed:
                self._pending = (intents[n:], time.monotonic() + 20)
                spoken.append(f"Do you want me to {describe(intent.tool, intent.args)}? Say confirm or cancel.")
                break
            if previous in ("open", "focus_window") and intent.tool in _NEEDS_SETTLE:
                time.sleep(self._settle)
            ok, message = True, ""
            try:
                message = tool.fn(self.ctx, **intent.args) or ""
            except ToolError as e:
                ok, message = False, str(e)
                if escalate:                         # e.g. "click Save" and there is no such button
                    raise _Escalate([f"{r['tool']} {r['args']}" for r in results if r["ok"]]) from e
            except TypeError:
                log.exception("bad arguments for %s: %r", intent.tool, intent.args)
                ok, message = False, "I couldn't work out how to do that."
            except Exception:
                log.exception("tool %s failed", intent.tool)
                ok, message = False, f"I couldn't {intent.tool.replace('_', ' ')}."
            message = self.persona.polish(message, ok)
            results.append({"tool": intent.tool, "args": intent.args, "ok": ok, "message": message,
                            "source": intent.source})
            self.bus.emit("action", tool=intent.tool, args=intent.args, ok=ok, message=message)
            if message and (not ok or self.cfg.speak_confirmations or intent.tool not in _CONFIRMATIONS):
                spoken.append(message)
            previous = intent.tool
        if not spoken and results and all(r["ok"] for r in results) and \
                any(r["tool"] in _ACK_TOOLS for r in results):
            spoken.append(self.persona.ack())
        self.say(self._merge(spoken))
        return results

    def _certain(self, intents: list[Intent], leftovers: list[str]) -> bool:
        """True when the fixed commands fully understood the request and can carry it out."""
        if not intents or leftovers:
            return False
        for i in intents:
            if i.tool == "open" and not resolvable(self.ctx, i.args.get("target", ""), i.args.get("browser", "")):
                return False
            if i.tool == "focus_window":
                target = i.args.get("target", "")
                if _find_window(self.ctx, target) is None and not resolvable(self.ctx, target):
                    return False
            if i.tool == "lookup":
                return False
            if i.tool == "app_search" and not searchable_app(i.args.get("app", "")):
                return False                         # no recipe for that app: the model works it out on screen
        return True

    def _think(self, command: str) -> list[dict]:
        """Let the AI model carry the request out, one tool call at a time."""
        results: list[dict] = []

        def execute(name: str, args: dict) -> str:
            if self.flow_listening.is_set():
                while self.flow_listening.is_set():
                    time.sleep(0.05)
                return "Skipped: owner interrupted. Reassess the latest instruction before acting."
            value = str(args.get("target") or args.get("text") or "").strip()
            if (name in ("open", "type_text", "type_into") and
                    re.match(r"(?:https?://)?(?:www\.)?youtube\.com/watch\?", value, re.I) and
                    value not in command and not any(item.get("href") == value for item in self._items.values())):
                return "error: use a video URL supplied by the owner or observed on the current page"
            if name in ("click_item", "type_into"):
                try:
                    item = self._items.get(int(args.get("id", -1)))
                except (TypeError, ValueError):
                    item = None
                if item is None:
                    return "error: there is no item with that number. Call look_at_screen and use a number from it."
                try:
                    window = self.backend.active_window()
                    youtube = window and "youtube" in window.title.lower()
                    if name == "click_item":
                        button = args.get("button") if args.get("button") in ("right", "double") else "left"
                        if youtube and item.get("kind") == "Hyperlink" and button == "left":
                            self.ctx.memory["youtube_video"] = item["name"]
                            if not self.backend.click_control(item["name"], kinds=("video_link",)):
                                return "error: could not activate this YouTube link in the current window"
                        else:
                            self.backend.click_at(item["x"], item["y"], button)
                    else:
                        self.backend.click_at(item["x"], item["y"], "left")
                        self.ctx.pause(0.25)
                        if item.get("kind") == "Field" and "search" in item["name"].lower():
                            self.backend.hotkey("ctrl+a")
                        self.backend.type_text(str(args.get("text", "")))
                        if args.get("enter"):
                            self.ctx.pause(0.15)
                            self.backend.hotkey("enter")
                            if youtube and "search" in item["name"].lower():
                                self.ctx.memory.update(youtube_window=window, youtube_video=None,
                                                       youtube_search=(str(args.get("text", "")), "", time.monotonic()))
                except Exception:
                    log.exception("%s failed", name)
                    self.bus.emit("action", tool=name, args=args, ok=False, message="")
                    return "error: that failed"
                results.append({"tool": name, "args": args, "ok": True, "message": item["name"], "source": "llm"})
                self.bus.emit("action", tool=name, args=args, ok=True, message="")
                self.ctx.pause(0.5)                  # let the screen react
                return f"ok: {'clicked' if name == 'click_item' else 'typed into'} {item['kind']} \"{item['name']}\"" \
                    + "\nScreen now:\n" + look()
            tool = TOOLS.get(name)
            if tool is None or not tool.llm:
                return f"error: there is no tool called {name}"
            args = {k: v for k, v in args.items() if k in tool.params and v is not None}
            if tool.tier == "sensitive" and self.cfg.confirm_sensitive:
                self._pending = ([Intent(name, args, source="llm")], time.monotonic() + 25)
                return "not done: this needs the owner's spoken confirmation. Ask them to say confirm or cancel."
            ok, message = True, ""
            try:
                message = tool.fn(self.ctx, **args) or "done"
            except ToolError as e:
                ok, message = False, str(e)
            except TypeError as e:
                ok, message = False, f"wrong arguments: {e}"
            except Exception:
                log.exception("tool %s failed", name)
                ok, message = False, "that failed"
            results.append({"tool": name, "args": args, "ok": ok, "message": message, "source": "llm"})
            self.bus.emit("action", tool=name, args=args, ok=ok, message="")
            if ok and name in ("open", "focus_window", "open_chat", "app_search", "web_search", "press_keys", "scroll"):
                # Wait for the window, then hand the model the screen so it need not ask for it.
                self.ctx.pause({"open": 1.5, "web_search": 1.5, "open_chat": 0.8, "app_search": 0.8}.get(name, 0.4))
                return "ok: " + message + "\nScreen now:\n" + look()
            return ("ok: " if ok else "error: ") + message

        def look() -> str:
            try:
                screen = self.backend.describe_screen()
            except Exception:
                log.exception("could not describe the screen")
                return "error: the screen could not be read"
            self._items = {n: item for n, item in enumerate(screen.get("items", []), start=1)}
            lines = [f"Window: {screen.get('window', '')}"]
            lines += [f"{n} {item['kind']} \"{item['name']}\"" for n, item in self._items.items()]
            if not self._items:
                lines.append("(nothing clickable is exposed by this window; try keyboard shortcuts with press_keys)")
            if screen.get("text"):
                lines.append("Text on screen: " + " | ".join(screen["text"][:25]))
            return "\n".join(lines)[:7000]

        spoke = threading.Event()
        last = [float("-inf")]

        def narrate(text: str) -> None:              # the model's few words of progress; on long tasks, now and then
            if text and (not spoke.is_set() or time.monotonic() - last[0] > 15):
                spoke.set()
                last[0] = time.monotonic()
                self.say(text)

        def filler() -> None:                        # nothing said yet after a moment: acknowledge
            if not spoke.is_set():
                spoke.set()
                self.say(self.persona.working())

        def speak(sentence: str) -> None:            # the answer, spoken while it is still being written
            spoke.set()
            last[0] = time.monotonic()
            self._voice(sentence)

        waiting = threading.Timer(1.3, filler)
        waiting.daemon = True
        waiting.start()
        try:
            known = self.memory.context_for(command) if self.memory is not None else ""
            search = self.ctx.memory.get("youtube_search")
            if search and time.monotonic() - search[2] < 120:
                known += f"\nMost recent YouTube search: {search[0]}"
            reply = self.brain.run(command, situation(self.backend), execute, look, narrate, known,
                                   speak=speak if self._can_stream() else None)
        finally:
            waiting.cancel()
            spoke.set()
        self._expecting = False
        self._brain_turn = time.monotonic()
        if self.memory is not None and reply:
            try:                                     # so "what did I ask you yesterday" can be answered
                self.memory.remember(f"Owner: {command} / You: {reply}", "conversation")
            except Exception:
                log.debug("could not save the conversation", exc_info=True)
        self.bus.emit("brain", ok=True, model=f"{self.brain.provider} {self.brain.model}")
        already = list(getattr(self.brain, "last_spoken", []) or [])
        if reply and already:
            self.bus.emit("reply", text=reply)
            rest = reply
            for sentence in already:                 # say only what was not spoken while it was written
                rest = rest.replace(sentence, "", 1) if sentence in rest else rest
            if rest.strip(" .") and rest.strip() != reply.strip():
                self._voice(rest.strip())
            elif rest.strip() == reply.strip():      # the checked answer differs from what was streamed
                self._voice(reply)
        else:
            self.say(reply or self.persona.ack() or "Done.")
        return results

    def _voice(self, text: str) -> None:
        """Speak without adding a line to the conversation window."""
        if text and self.speaker is not None and self.cfg.tts_enabled and not self.flow_listening.is_set():
            self._question_pending = text.rstrip().endswith("?")
            self.speaker.say(text)

    def _can_stream(self) -> bool:
        return self.speaker is not None and self.cfg.tts_enabled

    def _editor_in_front(self) -> bool:
        try:
            return bool(dev.editor_in_front(self.backend.active_window()))
        except Exception:
            return False

    def _screen_context(self, intents: list[Intent]) -> list[Intent]:
        """A bare 'search X' while a chat or music app is in front of you searches inside that app."""
        if not intents:
            return intents
        first = intents[0]
        if not (first.tool == "web_search" and first.args.get("engine") == "google"
                and not first.args.get("browser") and not _EXPLICIT_WEB.search(first.raw)):
            return intents
        try:
            w = self.backend.active_window()
        except Exception:
            return intents
        if w is None:
            return intents
        where = f"{w.process} {w.title.split(' - ')[-1]}".lower()
        for key, app in _IN_APP_SEARCH.items():
            if key in where:
                intents[0] = Intent("app_search", {"query": first.args["query"], "app": app}, first.raw)
                break
        return intents

    @staticmethod
    def _merge(messages: list[str]) -> str:
        """'Opening Chrome.' + 'Opening Notepad.' -> 'Opening Chrome and Notepad.'"""
        opening = [re.sub(r", [\w' ]+$", "", m[8:-1]) if m.count(",") else m[8:-1]
                   for m in messages if m.startswith("Opening ") and m.endswith(".") and ". " not in m]
        if len(opening) > 1 and len(opening) == len(messages):
            tail = next((m[m.rindex(","):-1] for m in messages if m.count(",")), "")
            return "Opening " + ", ".join(opening[:-1]) + " and " + opening[-1] + tail + "."
        return " ".join(messages)

    def _log_command(self, command: str, results: list[dict], seconds: float) -> None:
        try:
            LOGS_DIR.mkdir(exist_ok=True)
            with open(LOGS_DIR / "commands.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"time": dt.datetime.now().isoformat(timespec="seconds"),
                                    "command": command, "seconds": round(seconds, 3),
                                    "results": results}, ensure_ascii=False) + "\n")
        except Exception:
            log.debug("could not write command log", exc_info=True)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

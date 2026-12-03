"""Direct command matcher: turns a transcript into tool calls without any LLM.

`parse(text)` returns `(intents, leftovers)`. Leftovers are clauses that matched
nothing here and can be handed to the LLM router.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Intent:
    tool: str
    args: dict = field(default_factory=dict)
    raw: str = ""
    source: str = "direct"


# --------------------------------------------------------------------- numbers
_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
          "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}


def to_number(text: str | None) -> int | None:
    """'25', 'twenty five', 'a', 'half a' -> int. None if not a number."""
    if not text:
        return None
    t = text.strip().lower().replace("-", " ").replace("%", "").replace(" percent", "")
    if t.isdigit():
        return int(t)
    if t in ("a", "an"):
        return 1
    if t in ("hundred", "a hundred", "one hundred"):
        return 100
    total, seen = 0, False
    for w in t.split():
        if w in _UNITS:
            total += _UNITS.index(w)
        elif w in _TENS:
            total += _TENS[w]
        else:
            return None
        seen = True
    return total if seen else None


# ------------------------------------------------------------------- cleaning
_LEAD = re.compile(
    r"^(?:(?:hey|ok|okay|hi|so|um|uh|well|now|and|then|also|please|kindly|just)[\s,]+)+", re.I)
_POLITE = re.compile(
    r"^(?:(?:can|could|would|will) you (?:please |kindly |just )?"
    r"|i (?:want|need|would like|'d like) (?:you )?to "
    r"|(?:let's|lets|let us) "
    r"|go ahead and |(?:now )?go and (?=\w))", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:please|for me|right now|thanks|thank you))+$", re.I)


# The speech model sometimes hears a command in another tense ("opened YouTube", "minimized this").
_TENSE = re.compile(
    r"^(open|close|launch|switch|click|type|press|search|scroll|start|mute|pause|play|lock|"
    r"minimi[sz]e|maximi[sz]e|save|paste|restore|snap|show)(?:ed|d|s)\b", re.I)


_VERB_PUNCT = re.compile(r"^(type|write|search|google|open|close|say|message|text|send|click|press|play|find|"
                         r"look up|go to|switch to|tell|reply)\s*[,:;.\-]+\s*", re.I)


def clean(text: str) -> str:
    """Strip filler and politeness; keeps the original casing of what remains."""
    t = text.strip().replace("’", "'")
    t = re.sub(r"[.!?]+$", "", t).strip()
    prev = None
    while prev != t:
        prev = t
        t = _LEAD.sub("", t)
        t = _POLITE.sub("", t)
    t = _TAIL.sub("", t)
    t = _TENSE.sub(lambda x: x.group(1), t)
    t = _VERB_PUNCT.sub(lambda x: x.group(1) + " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,")


# ----------------------------------------------------------------------- keys
_KEYMAP = {
    "control": "ctrl", "ctrl": "ctrl", "alt": "alt", "shift": "shift", "windows": "win", "win": "win",
    "enter": "enter", "return": "enter", "escape": "esc", "esc": "esc", "tab": "tab", "space": "space",
    "spacebar": "space", "backspace": "backspace", "delete": "delete", "del": "delete", "up": "up",
    "down": "down", "left": "left", "right": "right", "home": "home", "end": "end", "insert": "insert",
    "pageup": "pageup", "pagedown": "pagedown", "plus": "+", "minus": "-",
}


def parse_keys(spoken: str) -> str | None:
    """'control shift t' -> 'ctrl+shift+t'. None if any word is not a key."""
    t = spoken.lower().replace("page up", "pageup").replace("page down", "pagedown")
    t = re.sub(r"\b(?:the|key|keys|and)\b", " ", t).replace("+", " ")
    keys = []
    for w in t.split():
        if w in _KEYMAP:
            keys.append(_KEYMAP[w])
        elif re.fullmatch(r"f(?:[1-9]|1[0-2])", w) or re.fullmatch(r"[a-z0-9]", w):
            keys.append(w)
        else:
            return None
    return "+".join(keys) if keys else None


_HOTKEYS = {
    "copy": "ctrl+c", "copy that": "ctrl+c", "copy this": "ctrl+c", "copy it": "ctrl+c",
    "paste": "ctrl+v", "paste it": "ctrl+v", "paste that": "ctrl+v",
    "cut": "ctrl+x", "cut that": "ctrl+x",
    "undo": "ctrl+z", "undo that": "ctrl+z", "scratch that": "ctrl+z",
    "redo": "ctrl+y", "redo that": "ctrl+y",
    "select all": "ctrl+a", "select everything": "ctrl+a",
    "save": "ctrl+s", "save this": "ctrl+s", "save it": "ctrl+s", "save the file": "ctrl+s",
    "save file": "ctrl+s",
    "new tab": "ctrl+t", "open a new tab": "ctrl+t", "open new tab": "ctrl+t",
    "close tab": "ctrl+w", "close this tab": "ctrl+w", "close the tab": "ctrl+w",
    "reopen tab": "ctrl+shift+t", "reopen closed tab": "ctrl+shift+t",
    "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab",
    "new window": "ctrl+n", "open a new window": "ctrl+n",
    "refresh": "f5", "reload": "f5", "refresh the page": "f5", "reload the page": "f5",
    "refresh this page": "f5",
    "go back": "alt+left", "back": "alt+left", "go forward": "alt+right", "forward": "alt+right",
    "zoom in": "ctrl+=", "zoom out": "ctrl+-",
    "full screen": "f11", "fullscreen": "f11", "exit full screen": "f11",
    "switch window": "alt+tab", "next window": "alt+tab", "switch windows": "alt+tab",
    "task view": "win+tab",
    "show desktop": "win+d", "show the desktop": "win+d", "go to desktop": "win+d",
    "go to the desktop": "win+d", "minimize everything": "win+d", "minimize all": "win+d",
    "minimize all windows": "win+d",
    "send it": "enter", "send": "enter", "submit": "enter", "hit enter": "enter",
    "press enter": "enter", "enter": "enter", "new line": "enter", "next line": "enter",
    "escape": "esc", "backspace": "backspace", "delete that": "delete", "delete": "delete",
    "address bar": "ctrl+l", "go to the address bar": "ctrl+l",
    "find": "ctrl+f", "find on page": "ctrl+f",
    "open start menu": "win", "start menu": "win",
    "open notifications": "win+n", "open file explorer": "win+e",
    "open clipboard history": "win+v", "open emoji": "win+.",
    "open task manager": "ctrl+shift+esc", "task manager": "ctrl+shift+esc",
}

# Commands whose argument is free text: never split these on "and" / "then".
_FREE_TEXT_HEAD = re.compile(
    r"^(?:type|write|enter text|search|google|look up|say|repeat after me|play|find|remind me|youtube|"
    r"message|text|tell|whatsapp|send)\b", re.I)

_APPS = "whatsapp|slack|discord|telegram|teams|microsoft teams"
_SEARCHABLE = (_APPS + "|spotify|file explorer|explorer|files|my files|this pc|start menu|start|outlook|"
               "notion|vs code|visual studio code|browser")
_EDITORS = (r"vs code|vscode|visual studio code|cursor|windsurf|kiro|antigravity|intellij(?: idea)?|"
            r"pycharm|webstorm|android studio")
_BROWSERS = "chrome|google chrome|edge|microsoft edge|firefox|brave|opera"

_SPLIT = re.compile(r"\s*(?:[,;]|\band then\b|\bafter that\b|\bthen\b|\band also\b|\band\b|\balso\b)\s*", re.I)

# Verbs that carry over a list: "open chrome and notepad" -> open chrome, open notepad.
_CARRY = re.compile(r"^(open|launch|start|run|close|quit|minimi[sz]e|maximi[sz]e)\b(?!.*\b(?:chat|conversation)\b)", re.I)

_ENGINES = "google|youtube|bing|wikipedia|amazon|github|maps|google maps|duckduckgo|stack overflow|reddit"
_THIS = {"", "it", "this", "that", "this window", "the window", "window", "current window", "this app",
         "the app", "this one"}


def _target(s: str | None) -> str:
    s = (s or "").strip()
    s = re.sub(r"^(?:the|my|a|an)\s+", "", s)
    return "" if s in _THIS else s


def _one(orig: str) -> Intent | None:
    """Match a single clause. `orig` keeps casing; `t` is its lowercase twin."""
    t = orig.lower()
    I = lambda tool, **args: Intent(tool, args, raw=orig)  # noqa: E731,E741

    def m(pattern: str):
        return re.fullmatch(pattern, t)

    # -- assistant control
    if m(r"stop|stop talking|stop speaking|be quiet|quiet|shut up|silence|enough|never ?mind|cancel(?: that)?"):
        return I("stop_speaking")
    if m(r"thank you|thanks|thanks a lot|thank you very much|thank you so much|cheers|good job|well done|"
         r"nice work|great job|perfect|awesome|you're the best"):
        return I("thanks")
    if m(r"how are you(?: doing| today)?|how(?:'s| is) it going|how do you do|you okay|are you okay"):
        return I("how_are_you")
    if m(r"tell me (?:a|another) joke|make me laugh|say something funny|another joke|joke"):
        return I("joke")
    if m(r"status report|system status|system check|run (?:a )?diagnostics?|diagnostics|"
         r"how(?:'s| is) (?:the |my )?(?:system|computer|pc|laptop|machine)(?: doing)?|give me a status report"):
        return I("system_status")
    if m(r"(?:what(?:'s| is) (?:the |my )?battery(?: level| percentage| status)?(?: at)?|battery(?: level| status| percentage)?|"
         r"how much (?:battery|charge)(?: do i have| is left| left)?|check (?:the |my )?battery)"):
        return I("system_status", what="battery")
    if x := m(r"(?:what(?:'s| is) the weather(?: like)?|how(?:'s| is) the weather|weather(?: forecast| report)?|"
              r"(?:is it|will it) (?:going to )?rain(?:ing)?|do i need an umbrella)(?: (?:today|tomorrow|outside|right now|now))?"
              r"(?: in (.+?))?(?: (?:today|tomorrow))?"):
        return I("weather", **({"place": x.group(1)} if x.group(1) else {}))
    if m(r"go to sleep|sleep|that's all|that is all|that will be all|goodbye|bye|good ?night|"
         r"stop listening|dismissed"):
        return I("sleep")
    if m(r"(?:start|begin|enable|turn on) (?:dictation|dictating)(?: mode)?|dictation(?: mode)?(?: on)?|"
         r"take (?:a )?dictation"):
        return I("dictation", on=True)
    if m(r"(?:stop|end|exit|disable|turn off|finish) (?:dictation|dictating)(?: mode)?|dictation off"):
        return I("dictation", on=False)
    if m(r"what can you do|help|what can i say|list (?:the )?commands"):
        return I("help")
    if m(r"hello|hi|hey|hello there|are you there|you there|are you up|wake up|good (?:morning|afternoon|evening)|"
         r"i'm (?:back|home)|i am (?:back|home)"):
        return I("greet")
    if m(r"who are you|what are you|what(?:'s| is) your name"):
        return I("whoami")

    # -- free text
    if x := m(r"(?:type out|type in|type|write|enter text)\s+(.+)"):
        return I("type_text", text=orig[x.start(1):x.end(1)])
    if x := m(r"(?:say|repeat after me)\s+(.+)"):
        return I("say", text=orig[x.start(1):x.end(1)])

    # -- fixed hotkeys ("copy", "new tab", "go back", "send it" ...)
    if t in _HOTKEYS:
        return I("press_keys", keys=_HOTKEYS[t])

    # -- time, timers
    if m(r"(?:what(?:'s| is) the time|what time is it|tell me the time|time)(?: now)?"):
        return I("tell_time")
    if m(r"(?:what(?:'s| is) (?:the |today's )?date|what day is it|what(?:'s| is) today)(?: today)?"):
        return I("tell_date")
    if x := m(r"(?:set|start|create) (?:a |an )?timer (?:for|of) (.+?) (second|minute|hour)s?"):
        n = to_number(x.group(1))
        if n:
            return I("timer", seconds=n * {"second": 1, "minute": 60, "hour": 3600}[x.group(2)])
    if x := m(r"(?:set|start) (?:a |an )?(.+?)[ -](second|minute|hour) timer"):
        n = to_number(x.group(1))
        if n:
            return I("timer", seconds=n * {"second": 1, "minute": 60, "hour": 3600}[x.group(2)])
    if x := m(r"remind me in (.+?) (second|minute|hour)s?(?: to (.+))?"):
        n = to_number(x.group(1))
        if n:
            return I("timer", seconds=n * {"second": 1, "minute": 60, "hour": 3600}[x.group(2)],
                     label=x.group(3) or "")

    # -- volume and media
    if x := m(r"(?:set |change |turn )?(?:the )?volume (?:to|at) (.+?)"):
        n = to_number(x.group(1))
        if n is not None:
            return I("volume", set=max(0, min(100, n)))
    if x := m(r"(?:turn )?(?:the )?volume (up|down)(?: by)?(?: (.+))?"):
        return I("volume", change=(1 if x.group(1) == "up" else -1) * (to_number(x.group(2)) or 10))
    if x := m(r"turn (?:it |the volume |the sound )?(up|down)(?: by)?(?: (.+))?"):
        return I("volume", change=(1 if x.group(1) == "up" else -1) * (to_number(x.group(2)) or 10))
    if x := m(r"(increase|raise|decrease|lower|reduce) (?:the )?volume(?: by (.+))?"):
        sign = 1 if x.group(1) in ("increase", "raise") else -1
        return I("volume", change=sign * (to_number(x.group(2)) or 10))
    if x := m(r"(louder|quieter|softer)"):
        return I("volume", change=10 if x.group(1) == "louder" else -10)
    if m(r"(?:mute|unmute)(?: (?:the )?(?:sound|audio|volume|computer|speakers?))?"):
        return I("volume", mute=True)
    if m(r"(?:pause|play|resume|unpause)(?: (?:the |this )?(?:music|video|song|track|it|playback))?"):
        return I("media", key="playpause")
    if m(r"(?:next|skip)(?: (?:the |this )?(?:track|song|video))?|skip"):
        return I("media", key="nexttrack")
    if m(r"previous(?: (?:track|song|video))?|last (?:track|song)"):
        return I("media", key="prevtrack")

    if x := m(r"move (?:the |my )?(?:mouse|cursor|pointer) (?:to the )?(left|right|up|down)(?: (?:by )?(.+?) pixels?)?"):
        distance = to_number(x.group(2)) if x.group(2) else 120
        if distance is not None and distance > 0:
            return I("move_pointer", direction=x.group(1), pixels=distance)

    # -- scrolling
    if x := m(r"scroll (up|down)(?: (.+))?"):
        how = x.group(2) or ""
        amount = 12 if re.search(r"lot|more|far|way", how) else 3 if re.search(r"bit|little", how) else 6
        return I("scroll", direction=x.group(1), amount=amount)
    if x := m(r"page (up|down)"):
        return I("press_keys", keys="pageup" if x.group(1) == "up" else "pagedown")
    if x := m(r"(?:scroll|go) to (?:the )?(top|bottom)(?: of (?:the |this )?page)?"):
        return I("press_keys", keys="ctrl+home" if x.group(1) == "top" else "ctrl+end")

    # -- screen awareness
    if m(r"read (?:this|that|it|the screen|my screen|this page|this window|the page)(?: out)?(?: (?:to me|aloud|out loud))?|"
         r"what(?:'s| is| does) (?:on|it say on) (?:my|the|this)(?: screen)?|what do you see|what am i looking at|"
         r"what can you see|describe (?:the|my|this) screen|what does (?:this|it|that) say"):
        return I("read_screen")
    if m(r"(?:what|which) (?:window|app|application|program) (?:is this|am i (?:in|on|using))|where am i"):
        return I("describe_window")
    if m(r"what(?:'s| is) open|list (?:the |my |all )?(?:open )?windows|what windows are open|"
         r"what apps are (?:open|running)|what(?:'s| is) running"):
        return I("list_windows")
    if m(r"(?:take|grab|capture) (?:a )?(?:screenshot|screen shot|screen capture)|screenshot"):
        return I("screenshot")

    # -- system
    if m(r"lock(?: (?:the |my |this )?(?:computer|pc|screen|laptop|system|machine))?"):
        return I("lock")
    if x := m(r"(shut ?down|turn off|restart|reboot|hibernate) (?:the |my |this )?(?:computer|pc|laptop|system|machine)"):
        action = {"shutdown": "shutdown", "shut down": "shutdown", "turn off": "shutdown",
                  "restart": "restart", "reboot": "restart", "hibernate": "hibernate"}[x.group(1)]
        return I("power", action=action)

    # -- long-term memory
    if x := m(r"(?:remember|note down|make a note|keep in mind|don't forget|do not forget)(?: that)?[,:]?\s+(.+)"):
        return I("remember", text=orig[x.start(1):x.end(1)])
    if x := m(r"what do you (?:know|remember)(?: about (.+))?|do you remember (.+)"):
        return I("recall", query=x.group(1) or x.group(2) or "")
    if x := m(r"forget (?:that |about |what i said about )?(.+)"):
        return I("forget", about=x.group(1))

    # -- coding: projects, editor AI chat, git
    if x := m(rf"(?:open|launch|start|load|bring up)(?: up)?(?: the| my)? (.+?) (?:project|repo|repository|code ?base)"
              rf"(?: (?:in|with|using|on) ({_EDITORS}))?"):
        return I("open_project", name=x.group(1), editor=x.group(2) or "")
    if x := m(rf"(?:open|launch|load)(?: the| my)? (.+?) (?:in|with|using) ({_EDITORS})"):
        if not re.fullmatch(r"(?:a |the )?(?:new )?(?:copilot |ai |agent |composer )?chat", x.group(1)):
            return I("open_project", name=x.group(1), editor=x.group(2))
    if x := m(rf"(?:open|start|create|begin)(?: up)?(?: a)?(?: new)? (?:copilot |ai |agent |composer )?chat"
              rf"(?: (?:in|on|with) (?:this|here|the editor|({_EDITORS}|copilot)))?|open copilot(?: chat)?(?: in this| here)?"):
        if x.group(0).startswith("open copilot") or x.group(1) or re.search(r"\b(?:in|on|with) (?:this|here|the editor|copilot)$", t):
            return I("editor_chat", **({"editor": x.group(1)} if x.group(1) and x.group(1) != "copilot" else {}))
    if x := m(r"(?:ask|tell) (?:copilot|cursor|the ai|the agent|the editor|windsurf|kiro)(?: to)? (.+)"):
        return I("editor_chat", text=orig[x.start(1):x.end(1)], send=True)
    if m(r"git status|what(?:'s| has| have)? changed(?: in (?:this|the) (?:project|code|repo))?|"
         r"show (?:me )?(?:the )?changes|any changes"):
        return I("git_status")
    if m(r"git pull|pull (?:the )?latest(?: changes| code)?|pull (?:the |my )?changes|get the latest(?: code)?"):
        return I("git_pull")
    if x := m(r"(?:git )?commit(?: (?:all|my|the|these) changes| everything| it| this)?"
              r"(?: (?:with (?:the )?message|saying|message|as)[,:]? (.+))?"):
        return I("git_commit", **({"message": orig[x.start(1):x.end(1)]} if x.group(1) else {}))
    if m(r"git push|push(?: it| this| the code| the changes| my changes| my code| everything| the commits?)?"
         r"(?: to (?:git|github|gitlab|origin|the remote|remote))?"):
        return I("git_push")

    # -- chats and messages inside messaging apps
    if x := m(r"(?:tell|message|text|reply to|ask|whatsapp) (him|her|them) (?:that |saying |to say )?(.+)"):
        return I("message", name=x.group(1), text=orig[x.start(2):x.end(2)], app="whatsapp")
    if x := m(r"(?:open|show|go to|go back to) (his|her|their) chat"):
        return I("open_chat", name={"his": "him", "her": "her", "their": "them"}[x.group(1)], app="whatsapp")
    if x := m(rf"(?:message|text|whatsapp|ping|send (?:a |an )?(?:whatsapp )?(?:message|text|whatsapp)(?: message)? to) "
              rf"(.+?)(?: (?:on|in|via|through) ({_APPS}))? (?:saying|say|that says|that) (.+)"):
        return I("message", name=x.group(1), text=orig[x.start(3):x.end(3)], app=x.group(2) or "whatsapp")
    if x := m(rf"send (?:a |the )?(?:message |text )?(?:saying |that says )?(.+?) to (.*?)(?: ?(?:on|in|via|through) ({_APPS}))?"):
        text, name, app = orig[x.start(1):x.end(1)], x.group(2).strip(), x.group(3)
        if name.lower() in ("", "him", "her", "them", "this chat", "this person", "the chat", "current chat"):
            if name.lower() in ("him", "her", "them"):
                return I("message", name=name, text=text, app=app or "whatsapp", send=True)
            return I("type_text", text=text, send=True, app=app or "")
        if len(name.split()) <= 4:
            return I("message", name=name, text=text, app=app or "whatsapp", send=True)
    if x := m(r"send (?!it\b|that\b|this\b)(.+)"):
        if len(x.group(1).split()) >= 2:
            return I("type_text", text=orig[x.start(1):x.end(1)], send=True)
    if x := m(rf"tell (.+?) (?:on|in|via) ({_APPS}) (?:that )?(.+)"):
        return I("message", name=x.group(1), text=orig[x.start(3):x.end(3)], app=x.group(2))
    if x := m(rf"(?:open|show|go to|pull up|bring up|find)(?: me)?(?: the| my)? (?:chat|conversation|messages?|dm) "
              rf"(?:with|of|from|for) (.+?)(?: (?:on|in) ({_APPS}))?"):
        return I("open_chat", name=x.group(1), app=x.group(2) or "whatsapp")
    if (x := m(rf"(?:open|show|go to|pull up|bring up|find)(?: me)? (.+?)(?:'s|s)? (?:chat|conversation|messages|dm)"
               rf"(?: (?:on|in) ({_APPS}))?")) and not re.fullmatch(r"(?:a |the |my )?(?:new|another|fresh|this|a)", x.group(1)):
        return I("open_chat", name=x.group(1), app=x.group(2) or "whatsapp")
    if x := m(rf"(?:open|show|go to|pull up|bring up|find|chat with|message|text)(?: me)? (.+?) (?:on|in) ({_APPS})"):
        return I("open_chat", name=x.group(1), app=x.group(2))
    if x := m(r"chat with (.+)"):
        return I("open_chat", name=x.group(1), app="whatsapp")

    # -- searching in a named browser or app
    if x := m(rf"(?:search for|search up|search|google|look up|find)\s+(.+?) (?:on|in|using|with) (?:the )?({_BROWSERS})"):
        return I("web_search", query=x.group(1), engine="google", browser=x.group(2))
    if x := m(r"play (.+?) (?:on|in) spotify"):
        return I("app_search", query=x.group(1), app="spotify")
    if x := m(rf"(?:open|go to|visit|launch)(?: the| my)? (.+?) (?:on|in|with|using) (?:the )?({_BROWSERS})"):
        return I("open", target=x.group(1), browser=x.group(2))

    # -- web search
    if x := m(r"(?:search|look)(?: on| up on)? (?:the )?(?:web|internet|net)(?: for)? (.+)|search online for (.+)"):
        return I("web_search", query=x.group(1) or x.group(2), engine="google")
    if x := m(rf"(?:search|look) (?:on |in )?({_ENGINES}) for (.+)"):
        return I("web_search", query=x.group(2), engine=x.group(1))
    if x := m(rf"(?:search for|search up|search|google|look up)\s+(.+?) (?:on|in) ({_ENGINES})"):
        return I("web_search", query=x.group(1), engine=x.group(2))
    if x := m(rf"(?:search for|search up|search|look up|find)\s+(.+?) (?:on|in|inside) (?:the |my )?({_SEARCHABLE})"):
        return I("app_search", query=x.group(1), app=x.group(2))
    if x := m(r"(?:search for|search up|search|google|look up)\s+(.+)"):
        return I("web_search", query=x.group(1), engine="google")
    if x := m(r"play (.+?) (?:on|in) (youtube|spotify)"):
        return I("web_search", query=x.group(1), engine=x.group(2))
    if x := m(r"youtube (.+)"):
        return I("web_search", query=x.group(1), engine="youtube")

    # -- windows
    if x := m(r"(?:switch(?: over)? to|switch back to|focus(?: on)?|go back to|jump to|activate|bring up|"
              r"bring back)(?: the| my)? (.+?)(?: window| app)?"):
        return I("focus_window", target=x.group(1))
    if x := m(r"(?:snap|move|put|dock)(?: (?:this|the|it))?(?: window)?(?: to| on)?(?: the)? (left|right)(?: side| half)?"):
        return I("press_keys", keys=f"win+{x.group(1)}")
    if x := m(r"(minimi[sz]e|maximi[sz]e|restore)(?: (.+?))?(?: window)?"):
        verb = {"min": "minimize", "max": "maximize", "res": "restore"}[x.group(1)[:3]]
        return I("window_state", state=verb, target=_target(x.group(2)))
    if x := m(r"(?:close|quit|exit|kill)(?: (.+?))?(?: window| app)?"):
        return I("close_window", target=_target(x.group(1)))

    # -- files and opening things
    if x := m(r"(?:open|find|show)(?: me)?(?: the| my)? (?:file|document|doc) (?:called |named )?(.+)"):
        return I("open_file", query=x.group(1))
    if x := m(r"(?:go to|navigate to|visit|browse to|take me to)(?: the)? (.+)"):
        return I("open", target=x.group(1), prefer="url")
    if x := m(r"(?:open up|open|launch|start up|start|run|pull up|fire up|show me|show|load)(?: the| my| a| an)? (.+)"):
        return I("open", target=x.group(1))

    # -- keys and clicking
    if x := m(r"(?:press|hit|hold)\s+(.+)"):
        keys = parse_keys(x.group(1))
        if keys:
            return I("press_keys", keys=keys)
    if x := m(r"(double click|right click|click|tap|select|choose|press|hit)(?: on)?(?: the)? (.+?)"
              r"(?: button| link| tab| option| menu| icon| item)?"):
        button = {"double click": "double", "right click": "right"}.get(x.group(1), "left")
        return I("click_element", name=x.group(2), button=button)
    return None


# First words the recogniser commonly produces instead of the verb that was said.
_MISHEARD = {
    "open": ("one", "oben", "hopen", "opan", "opin", "oppen", "own", "upon", "oh pen", "o pen", "hope and",
             "opening", "opened", "often", "ofen", "pen", "happen", "oakland"),
    "close this": ("closeness", "close these", "close the", "closest"),
    "close": ("clothes", "cloze", "claws", "closed", "closing", "glows"),
    "switch to": ("which to", "switched to", "swich to", "sweet to", "stitch to", "switch two", "switch do"),
    "type": ("tight", "tape", "typed", "tie"),
    "click": ("clique", "clicked", "quick", "flick", "lick", "clip"),
    "scroll": ("scrolled", "school", "skull", "stroll", "scrawl"),
    "search for": ("searched for", "surge for", "such for"),
    "send": ("sent", "sand", "scent", "said"),
    "send it": ("sunday", "sent it", "send id", "sand it", "bend it", "ascended", "send in"),
}


_WEB_ENGINES = {"youtube", "wikipedia", "amazon", "github", "maps", "google maps", "reddit", "bing",
                "duckduckgo", "stack overflow"}
_BROWSER_SET = set(_BROWSERS.split("|"))
_CHAT_APPS = set(_APPS.split("|"))
_EDITOR_SET = {"vs code", "vscode", "visual studio code", "cursor", "windsurf", "kiro", "antigravity", "intellij",
               "pycharm", "webstorm"}
_EXPLICIT_WEB = re.compile(r"\b(?:google|web|internet|online|net)\b", re.I)


def contextualize(intents: list[Intent]) -> list[Intent]:
    """Read each step in the light of the one before it.

    "open WhatsApp and search Karthik" means search *in WhatsApp*, not on the web;
    "open YouTube and search for lo-fi" means a YouTube search; "open Chrome and search
    for flights" means a web search in Chrome.
    """
    out: list[Intent] = []
    for it in intents:
        prev = out[-1] if out else None
        if prev is not None and prev.tool == "open_project" and it.tool in ("open", "open_chat") and re.fullmatch(
                r"(?:a |the )?(?:new )?(?:copilot |ai |agent )?(?:chat|copilot|agent)(?: window)?", (it.args.get("target") or it.args.get("name", "") + " chat").lower()):
            out.append(Intent("editor_chat", {}, it.raw))
            continue
        if prev is not None and prev.tool in ("open", "focus_window") and not prev.args.get("browser"):
            app = re.sub(r"\s+(?:app|application)$", "", _target(prev.args.get("target", "")).lower())
            plain_search = (it.tool == "web_search" and it.args.get("engine") == "google"
                            and not it.args.get("browser") and not _EXPLICIT_WEB.search(it.raw))
            if app and plain_search:
                q = it.args["query"]
                if app in _BROWSER_SET:
                    it = Intent("web_search", {"query": q, "engine": "google", "browser": app}, it.raw)
                elif app in _WEB_ENGINES:
                    it = Intent("web_search", {"query": q, "engine": app}, it.raw)
                elif app == "google":
                    it = Intent("web_search", {"query": q, "engine": "google"}, it.raw)
                else:
                    it = Intent("app_search", {"query": q, "app": app}, it.raw)
                out[-1] = it                         # the search itself brings the app up
                continue
            if it.tool in ("open", "open_chat") and (app in _EDITOR_SET) and re.fullmatch(
                    r"(?:a |the )?(?:new )?(?:copilot |ai |agent )?(?:chat|copilot|agent)(?: window)?", (it.args.get("target") or it.args.get("name", "") + " chat").lower()):
                out[-1] = prev
                out.append(Intent("editor_chat", {}, it.raw))
                continue
            if app in _CHAT_APPS and it.tool in ("open_chat", "message") and \
                    not re.search(rf"\b(?:{_APPS})\b", it.raw, re.I):
                it.args["app"] = app
                out[-1] = it
                continue
            if app in _CHAT_APPS and it.tool == "open" and len(it.args.get("target", "").split()) <= 3 \
                    and not it.args.get("prefer"):
                pass                                 # "open WhatsApp and Chrome": two apps, leave as is
        out.append(it)
    return out


def rescue(text: str) -> str | None:
    """'One chrome' -> 'open chrome'. Returns a corrected command, or None."""
    t = clean(text).lower()
    for right, wrongs in _MISHEARD.items():
        for wrong in wrongs:
            if t == wrong or t.startswith(wrong + " "):
                fixed = (right + t[len(wrong):]).strip()
                if fixed != t and _one(fixed) is not None:
                    return fixed
    return None


def parse(text: str) -> tuple[list[Intent], list[str]]:
    intents, leftovers = _parse(text)
    return contextualize(intents), leftovers


def _parse(text: str) -> tuple[list[Intent], list[str]]:
    """Returns (intents in spoken order, clauses that matched nothing)."""
    cleaned = clean(text)
    if not cleaned:
        return [], []

    whole = _one(cleaned)
    if whole is not None and (_FREE_TEXT_HEAD.match(cleaned) or not _SPLIT.search(cleaned)):
        return [whole], []

    clauses = [c for c in _SPLIT.split(cleaned) if c and c.strip()]
    if len(clauses) <= 1:
        return ([whole], []) if whole else ([], [cleaned])

    intents: list[Intent] = []
    leftovers: list[str] = []
    carry: str | None = None
    for clause in clauses:
        clause = clean(clause)
        if not clause:
            continue
        intent = _one(clause)
        if intent is None and carry and len(clause.split()) <= 3:   # a list of names, not a new request
            intent = _one(f"{carry} {clause}")
        if intent is None:
            leftovers.append(clause)
            carry = None
            continue
        intents.append(intent)
        head = _CARRY.match(clause)
        if head:
            carry = head.group(1)
        elif intent.tool not in ("open", "close_window", "window_state"):
            carry = None

    # "click terms and conditions": the split left pieces that mean nothing, so it was one label.
    if whole is not None and whole.tool == "click_element" and leftovers:
        return [whole], []
    # Nothing parsed clause by clause, but the whole phrase reads as one command: use that.
    if whole is not None and not intents:
        return [whole], []
    return intents, leftovers

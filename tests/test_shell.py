"""The bridge between the engine and the app windows, run against a stand-in for pywebview."""
import json
import sys
import time
import types

import pytest


class _Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self


class _Window:
    def __init__(self, title, **kw):
        self.title, self.kw = title, kw
        self.events = types.SimpleNamespace(closing=_Event(), loaded=_Event())
        self.js, self.ops = [], []

    def evaluate_js(self, code):
        start = code.index("(", code.index("jarvisEvent(")) + 1
        self.js.append(json.loads(code[start:-1]))

    def __getattr__(self, name):
        if name in ("show", "hide", "restore", "minimize", "destroy", "resize", "move"):
            return lambda *a: self.ops.append((name,) + a)
        raise AttributeError(name)


@pytest.fixture
def shell(monkeypatch):
    windows, started = [], {}
    fake = types.ModuleType("webview")
    fake.screens = [types.SimpleNamespace(width=1920, height=1080)]
    fake.create_window = lambda title, **kw: windows.append(_Window(title, **kw)) or windows[-1]
    fake.start = lambda fn, **kw: started.update(fn=fn, kw=kw)
    monkeypatch.setitem(sys.modules, "webview", fake)

    from jarvis import config, models, webui
    from jarvis.actions.backend import DryRunBackend
    from jarvis.config import Config
    from jarvis.engine import Engine
    from jarvis.events import Bus
    monkeypatch.setattr(config, "read_state", lambda: {"onboarded": True})
    monkeypatch.setattr(models, "missing", lambda names: [])
    monkeypatch.setattr(webui, "input_devices", lambda: [("Windows default microphone", "")])
    monkeypatch.setattr(webui, "get_autostart", lambda: False)
    monkeypatch.setattr(webui.Shell, "_start_tray", lambda self: None)
    monkeypatch.setattr(webui.Shell, "_start_hotkeys", lambda self: None)
    # Never touch real windows: on Windows a running Jarvis has a window with the same title.
    monkeypatch.setattr(webui.Shell, "_pill_hwnd", lambda self: None)
    monkeypatch.setattr(webui.Shell, "_tool_window", lambda self: None)
    from jarvis import pillwin

    class NoNativePill:                  # these tests cover the web pill, so the native one must not start
        def __init__(self, *a, **kw):
            raise OSError("disabled for this test")
    monkeypatch.setattr(pillwin, "NativePill", NoNativePill)

    class Speaker:
        speaking = False
        def say(self, text): pass
        def stop(self): pass

    cfg, bus, backend = Config(), Bus(), DryRunBackend()
    engine = Engine(cfg, backend, bus, speaker=Speaker(), router=None)
    runtime = types.SimpleNamespace(parts={"mic": None, "recognizer": None}, boot=lambda: bus.emit("ready"),
                                    set_muted=engine.set_muted, level=lambda: 0.2, restart=lambda rerun=False: None)
    s = webui.Shell(cfg, engine, bus, runtime, start_hidden=True)
    s.run()
    main, pill = windows
    for handler in main.events.loaded.handlers:
        handler()
    started["fn"]()
    yield s, main, pill, backend
    s.quit()


def test_windows_are_created_the_right_way(shell):
    s, main, pill, _ = shell
    assert main.kw["hidden"] is True and main.kw["frameless"] is True       # started in the background
    assert pill.kw["on_top"] and pill.kw["focus"] is False and not pill.kw.get("transparent")
    assert not pill.kw.get("hidden")                                         # created visible so its page loads
    info = main.kw["js_api"].boot_info()
    assert info["name"] == "Jarvis" and info["onboarded"] and not info["needs_download"]
    assert "parakeet" not in json.dumps(info["devices"]).lower()


def test_pill_wakes_shows_text_and_settles(shell):
    s, main, pill, backend = shell
    pill.kw["js_api"].pill_ready(51.2, 11)         # page is 51.2 CSS px wide in a 64 px window: scale 1.25
    assert s.scale == 1.25 and ("show",) in pill.ops
    main.kw["js_api"].run_command("open WhatsApp and search Karthik")
    time.sleep(0.7)
    assert ("type", "karthik") in backend.calls and not any(c[0] == "open_url" for c in backend.calls)
    assert ("resize", int(170 * 1.25), int(52 * 1.25)) in pill.ops                     # woke: bars only
    wide = max(op[1] for op in pill.ops if op[0] == "resize")
    assert wide > int(300 * 1.25)                                                      # then grew to fit the words
    pill_events = [(e["event"], e.get("state") or e.get("text", "")) for e in pill.js if e["event"] != "level"]
    assert ("heard", "open WhatsApp and search Karthik") in pill_events
    assert any(kind == "reply" for kind, _ in pill_events)
    assert {"heard", "reply", "action", "state"} <= {e["event"] for e in main.js}
    assert any(e["event"] == "level" for e in pill.js)                                  # the bars get a live level


def test_closing_the_window_keeps_jarvis_running(shell):
    s, main, pill, _ = shell
    assert main.events.closing.handlers[0]() is False and main.ops[-1] == ("hide",)
    assert not s.quitting


def test_native_pill_is_used_on_windows_and_gets_the_events(monkeypatch):
    """With the native pill running, no web pill window is made and the pill receives state, words and level."""
    windows, started = [], {}
    fake = types.ModuleType("webview")
    fake.screens = [types.SimpleNamespace(width=1920, height=1080)]
    fake.create_window = lambda title, **kw: windows.append(_Window(title, **kw)) or windows[-1]
    fake.start = lambda fn, **kw: started.update(fn=fn, kw=kw)
    monkeypatch.setitem(sys.modules, "webview", fake)
    from jarvis import config, models, pillwin, webui
    from jarvis.actions.backend import DryRunBackend
    from jarvis.config import Config
    from jarvis.engine import Engine
    from jarvis.events import Bus
    monkeypatch.setattr(config, "read_state", lambda: {"onboarded": True})
    monkeypatch.setattr(models, "missing", lambda names: [])
    monkeypatch.setattr(webui, "input_devices", lambda: [("Windows default microphone", "")])
    monkeypatch.setattr(webui, "get_autostart", lambda: False)
    monkeypatch.setattr(webui.Shell, "_start_tray", lambda self: None)
    monkeypatch.setattr(webui.Shell, "_start_hotkeys", lambda self: None)
    # Never touch real windows: on Windows a running Jarvis has a window with the same title.
    monkeypatch.setattr(webui.Shell, "_pill_hwnd", lambda self: None)
    monkeypatch.setattr(webui.Shell, "_tool_window", lambda self: None)
    monkeypatch.setattr(webui.sys, "platform", "win32")

    calls = []

    class FakeNative:
        def __init__(self, on_click=None):
            self.on_click = on_click
        def start(self):
            return self
        def __getattr__(self, name):
            return lambda *a, **kw: calls.append((name,) + a)
    monkeypatch.setattr(pillwin, "NativePill", FakeNative)

    class Speaker:
        speaking = False
        def say(self, text): pass
        def stop(self): pass

    cfg, bus, backend = Config(), Bus(), DryRunBackend()
    engine = Engine(cfg, backend, bus, speaker=Speaker(), router=None)
    runtime = types.SimpleNamespace(parts={"mic": None, "recognizer": None}, boot=lambda: bus.emit("ready"),
                                    set_muted=engine.set_muted, level=lambda: 0.3, restart=lambda rerun=False: None)
    s = webui.Shell(cfg, engine, bus, runtime, start_hidden=True)
    s.run()
    assert [w.title for w in windows] == [cfg.name]                    # only the app window: no web pill
    main = windows[0]
    for handler in main.events.loaded.handlers:
        handler()
    started["fn"]()
    main.kw["js_api"].run_command("status report")
    time.sleep(0.6)
    names = [c[0] for c in calls]
    assert ("set_idle_visible", True) in calls
    assert "set_state" in names and "set_text" in names and "set_level" in names
    assert any(c[0] == "set_text" and "Battery" in c[1] for c in calls)
    s.quit()
    assert ("close",) in calls

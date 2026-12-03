from unittest.mock import Mock, patch

from jarvis.actions.backend import DryRunBackend
from jarvis.config import Config
from jarvis.engine import Engine
from jarvis.flow import FlowCapture


def test_interrupt_opens_flow_once_and_keeps_it_open_for_next_phrase():
    speaker = Mock(spoken=["Opening YouTube now."], speaking=True)
    engine = Engine(Config(), DryRunBackend(), speaker=speaker)
    flow = FlowCapture(engine.backend, engine)
    with patch.object(flow, "_capture") as capture:
        assert flow.take_wake("Jarvis again.", overlapped=True, partial=True)
        assert flow.take_wake("Jarvis", overlapped=True, partial=True)
        flow.ready.set()
        assert flow.consume_wake_tail()
        assert not flow.finished.is_set()
        engine._voice("Previous reply.")
        speaker.say.assert_not_called()
        assert flow.end_phrase()
        assert flow.finished.is_set()
        speaker.stop.assert_called_once()
    engine.shutdown()


def test_echo_cannot_start_flow():
    speaker = Mock(spoken=["Say Jarvis again."], speaking=True)
    engine = Engine(Config(), DryRunBackend(), speaker=speaker)
    flow = FlowCapture(engine.backend, engine)
    assert not flow.take_wake("Jarvis again.", overlapped=True)
    assert not flow.active.is_set()
    engine.shutdown()

def test_repeated_flow_turns_recover_missing_paste_without_duplicate_commands():
    import ctypes
    import itertools
    import threading

    backend, engine = Mock(), Mock(muted=False)
    engine.flow_listening = threading.Event()
    window = backend.active_window.return_value
    window.handle = 42
    flow = FlowCapture(backend, engine)
    clock = itertools.count()
    entry = Mock()
    for delivered in ("Open YouTube.", "", "Open the chat."):
        entry.get.return_value = delivered
        flow.finished.clear()
        flow.ready.clear()
        flow.active.set()
        recover = Mock(return_value="I have signed into YouTube.")
        def shortcut(*keys):
            if flow.ready.is_set():
                return
            flow.ready.set()
            flow.end_phrase(recover)
        with patch("tkinter.Tk"), patch("tkinter.Text", return_value=entry), \
             patch.object(ctypes.windll, "user32") as user, patch("pyautogui.hotkey", shortcut), \
             patch("jarvis.flow.time.monotonic", side_effect=lambda: next(clock)), patch("jarvis.flow.time.sleep"):
            user.GetAncestor.return_value = user.GetForegroundWindow.return_value = 42
            flow._capture()
        assert recover.call_count == int(not delivered)
        assert not flow.active.is_set()
    assert [c.args[0] for c in engine.submit_text.call_args_list] == [
        "Open YouTube.", "I have signed into YouTube.", "Open the chat."]

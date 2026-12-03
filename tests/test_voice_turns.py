import io
import threading
import wave
from unittest.mock import Mock, patch

import numpy as np

from jarvis.voice_turns import VoiceTurns, transcribe_turn


def test_transcription_upload_keeps_first_and_last_sample():
    with patch("urllib.request.urlopen", return_value=io.BytesIO(b'{"text":"Open my project"}')) as post:
        assert transcribe_turn(np.array([0.5, 0, -0.5]), "test") == "Open my project"
    body = post.call_args.args[0].data
    with wave.open(io.BytesIO(body[body.index(b"RIFF"):])) as recording:
        assert recording.getnframes() == 3
        assert list(np.frombuffer(recording.readframes(3), dtype="<i2")) == [16383, 0, -16383]


def test_delayed_transcript_cannot_replace_latest_request():
    engine = Mock(muted=False)
    turns = VoiceTurns(engine, "test")
    workers = []
    def defer(**kwargs):
        workers.append(kwargs["target"])
        return Mock()
    with patch.object(threading, "Thread", side_effect=defer), patch("jarvis.voice_turns.transcribe_turn", side_effect=["new", "old"]):
        turns.capture([], "old")
        turns.capture([], "new")
        workers[1]()
        workers[0]()
    engine.submit_text.assert_called_once_with("new")

"""Speaking: pieces are made ahead of playback and played back to back, and "stop" is immediate."""
import time
import types

import pytest

from jarvis import models
from jarvis.tts import Speaker, pieces


def test_long_opening_sentence_is_cut_so_speech_starts_sooner():
    text = "I have opened Zoho Mail and found the latest email from Karthik about the March invoice. Shall I read it?"
    fast, slow, too_slow = pieces(text, True, 0.3), pieces(text, True, 0.9), pieces(text, True, 1.2)
    assert fast[0] == "I have opened Zoho Mail" and fast[-1] == "Shall I read it?"
    assert len(slow[0].split()) > len(fast[0].split())             # slower computer: a longer first part
    assert too_slow[0].endswith("March invoice.")                   # no cut at all when it cannot keep up
    assert pieces("Done, sir.", True) == ["Done, sir."]
    assert " ".join(fast) == text


class FakeAudio:
    """Stands in for the sound card: 'plays' in real time and records when each bit was played."""

    def __init__(self):
        self.writes, self.aborted = [], 0
        audio = self

        class Stream:
            def __init__(self, samplerate, **kw):
                self.sr = samplerate

            def start(self):
                pass

            def write(self, a):
                audio.writes.append((time.monotonic(), len(a) / self.sr))
                time.sleep(len(a) / self.sr)

            def abort(self):
                audio.aborted += 1

            def close(self):
                pass
        self.OutputStream = Stream


def _speaker():
    for engine, folder in (("female", models.FEMALE_DIR), ("ryan", models.RYAN_DIR), ("piper", models.PIPER_DIR),
                           ("indian", models.KOKORO_MULTI_DIR)):
        if folder.exists():
            sp = Speaker(engine, 31, 1.1, threads=2, playback=False)
            sp._sd = FakeAudio()
            return sp
    pytest.skip("no voice model downloaded")


def test_sentences_play_back_to_back():
    sp = _speaker()
    sp.synthesize("Warm up.")
    sp.say("Opening your mail. The latest email is from Karthik. It is about the invoice.")
    sp.wait(60)
    writes = sp._sd.writes
    end, gaps = writes[0][0], []
    for at, length in writes:
        gaps.append(at - end)
        end = at + length
    slack = 0.08 + (0.0 if sp._ratio < 0.9 else 5.0)       # a computer slower than the voice may still pause
    assert max(gaps) < slack and not sp.speaking


def test_stop_cuts_speech_off_at_once():
    sp = _speaker()
    sp.say("This is a long sentence that keeps going for quite a while so that there is time to interrupt it.")
    for _ in range(400):
        if sp._sd.writes:
            break
        time.sleep(0.02)
    sp.stop()
    stopped = time.monotonic()
    time.sleep(0.3)
    assert not sp._sd.writes or sp._sd.writes[-1][0] - stopped < 0.1
    assert not sp.speaking
    sp.say("Yes?")
    sp.wait(30)
    assert sp._sd.writes and not sp.speaking                 # speaks normally again afterwards


def test_without_a_sound_card_nothing_hangs():
    sp = _speaker()
    sp._sd = None
    sp.say("Hello there. How are you?")
    sp.wait(30)
    assert not sp.speaking and sp.spoken == ["Hello there. How are you?"]

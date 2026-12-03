"""Hearing only the owner: voice matching and noise removal."""
import threading
import time

import numpy as np
import pytest

from jarvis import voice
from jarvis.voice import VoiceGate

SR = 16000
rng = np.random.default_rng(3)
_basis = np.linalg.qr(rng.standard_normal((16, 3)))[0].T                  # three unrelated voices
VOICES = dict(zip(["owner", "guest", "tv"], _basis))
TAG = {name: i + 1 for i, name in enumerate(VOICES)}


def speech(who, seconds=1.6, wobble=0.15):
    """Fake audio whose first sample says whose voice it is; the stand-in embedder reads it back."""
    a = np.zeros(int(seconds * SR), dtype=np.float32)
    a[0] = TAG[who] / 10
    a[1] = rng.uniform(-1, 1) * wobble
    return a


def embedder(samples):
    who = next(n for n, t in TAG.items() if round(float(samples[0]) * 10) == t)
    v = VOICES[who] + np.random.default_rng(int(abs(samples[1]) * 1e6)).standard_normal(16) * float(abs(samples[1]) * 0.2 + 0.04)
    return v / np.linalg.norm(v)


@pytest.fixture
def gate(tmp_path):
    return VoiceGate(profile=tmp_path / "voice.json", embedder=embedder)


def test_everyone_is_heard_until_the_voice_is_known(gate):
    assert not gate.enrolled and gate.check(speech("tv")) == (True, None)


def test_only_the_owner_once_learned(gate):
    for _ in range(3):
        assert gate.enroll(speech("owner"), "setup")
    assert gate.enrolled
    ok, score = gate.check(speech("owner"))
    assert ok and score > 0.8
    assert not gate.check(speech("guest"))[0] and not gate.check(speech("tv"))[0]
    assert gate.check(speech("tv", seconds=0.4)) == (True, None)           # too short to judge: let through


def test_profile_is_kept_and_can_be_forgotten(gate, tmp_path):
    for _ in range(3):
        gate.enroll(speech("owner"), "setup")
    again = VoiceGate(profile=tmp_path / "voice.json", embedder=embedder)
    assert again.enrolled and not again.check(speech("guest"))[0]
    again.forget()
    assert not again.enrolled and not (tmp_path / "voice.json").exists()


def test_learns_from_first_commands_but_not_from_a_stranger(gate):
    for who in ["owner", "owner", "guest", "owner", "owner"]:
        gate.learn_from_command(speech(who))
    assert gate.enrolled and gate.count == 4                               # the stranger's phrase was left out
    assert not gate.check(speech("guest"))[0]


def test_teach_my_voice(gate):
    for _ in range(3):
        gate.learn_from_command(speech("owner"))
    gate.start_enrollment(3)
    assert gate.enrolling and not gate.quick_ok(speech("owner"))            # lessons are not commands
    assert not gate.enroll(speech("owner", seconds=0.5))                    # too short to learn from
    for _ in range(3):
        assert gate.enroll(speech("owner"))
    assert not gate.enrolling and gate.status()["phrases"] == 3


def test_clear_matches_keep_the_profile_current(gate):
    for _ in range(3):
        gate.enroll(speech("owner", wobble=0.0), "setup")
    gate.check(speech("owner", seconds=2.0, wobble=0.0))
    assert gate.count == 4                                                  # a clear, long match was added


def test_strictness_levels(gate):
    for _ in range(3):
        gate.enroll(speech("owner"), "setup")
    assert gate.threshold(1.5) < gate.threshold(0.8)                         # short phrases need a closer match
    gate.level = "off"
    assert gate.check(speech("guest")) == (True, None)


def test_microphone_cleans_audio_and_hides_other_voices_in_previews():
    from jarvis.audio import Microphone
    from jarvis.stt import SAMPLE_RATE
    import soundfile as sf
    from pathlib import Path
    clip = Path(__file__).parent / "data" / "hello.wav"
    if not clip.exists():
        pytest.skip("test clip not available")
    audio = sf.read(clip, dtype="float32")[0]
    audio = np.concatenate([np.zeros(SAMPLE_RATE // 2, np.float32), audio, np.zeros(SAMPLE_RATE, np.float32)])

    def run(clean, is_owner):
        got, previews = [], []
        mic = Microphone(lambda u, t: got.append(u), 0.5, on_partial=previews.append,
                         transcribe=lambda a: "hello", clean=clean, is_owner=is_owner)
        threading.Thread(target=mic._run, daemon=True).start()
        threading.Thread(target=mic._preview, daemon=True).start()
        for i in range(0, len(audio), 512):
            mic._q.put(audio[i:i + 512])
            time.sleep(0.004)
        time.sleep(0.6)
        mic._stop.set()
        return got, previews
    got, previews = run(None, lambda a: True)
    assert len(got) == 1 and previews
    got, previews = run(lambda c: c * 0, None)                              # noise removal sees only noise
    assert got == []
    got, previews = run(None, lambda a: False)                              # someone else: no live words shown
    assert previews == []


@pytest.mark.skipif(not voice.SPEAKER_MODEL.exists(), reason="voice model not downloaded")
def test_real_model_tells_voices_apart(tmp_path):
    """TitaNet on synthetic voices: the owner (one Kokoro voice) against two others and Jarvis's own voice."""
    import sherpa_onnx
    from jarvis.models import KOKORO_DIR
    if not (KOKORO_DIR / "model.int8.onnx").exists():
        pytest.skip("voice synthesis model not downloaded")
    d = KOKORO_DIR
    tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(model=str(d / "model.int8.onnx"), voices=str(d / "voices.bin"),
                                                       tokens=str(d / "tokens.txt"), data_dir=str(d / "espeak-ng-data")),
        num_threads=2)))

    def say(text, sid):
        a = tts.generate(text, sid=sid, speed=1.0)
        x = np.array(a.samples, dtype=np.float32)
        t = np.arange(int(len(x) * SR / a.sample_rate)) * a.sample_rate / SR
        return np.interp(t, np.arange(len(x)), x).astype(np.float32)
    gate = VoiceGate(profile=tmp_path / "voice.json")
    for line in ["Jarvis, what time is it", "Jarvis, open Notepad", "Jarvis, volume up"]:
        assert gate.enroll(say(line, 5), "setup")
    assert gate.check(say("open the hands free assistant project in Cursor", 5))[0]
    for sid in (6, 1):
        assert not gate.check(say("did you see the match yesterday, it was unbelievable", sid))[0]


def tail_of(who, seconds=3.0):
    """Audio heard while Jarvis talks; the voice of its latest moments is `who` ("tv" plays Jarvis here)."""
    a = np.zeros(int(seconds * SR), dtype=np.float32)
    i = max(0, len(a) - int(voice.OVER_SECONDS * SR))
    a[i], a[i + 1] = TAG[who] / 10, 0.01
    return a


def test_talking_over_jarvis_is_judged_by_voice_not_words(gate):
    for _ in range(3):
        gate.enroll(speech("owner"), "setup")
    assert gate.talking_over(tail_of("tv"))[0] is False                    # Jarvis's own echo
    gate.learn_echo(tail_of("tv", seconds=voice.OVER_SECONDS))             # remembered as Jarvis's voice
    ok, owner, echo = gate.talking_over(tail_of("owner"))
    assert ok and owner > 0.8 and echo < 0.3
    ok, owner, echo = gate.talking_over(tail_of("tv"))
    assert not ok and echo > 0.8
    assert gate.talking_over(tail_of("owner", seconds=0.5)) == (False, None, None)   # too short to judge

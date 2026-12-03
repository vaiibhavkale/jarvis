"""Transcribe addressed microphone turns without moving desktop focus."""
import io
import json
import logging
import threading
import urllib.request
import uuid
import wave

import numpy as np

from .stt import SAMPLE_RATE

log = logging.getLogger(__name__)


def transcribe_turn(samples, key):
    recording = io.BytesIO()
    with wave.open(recording, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    boundary = uuid.uuid4().hex
    header = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\ngpt-transcribe\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="turn.wav"\r\n'
              'Content-Type: audio/wav\r\n\r\n').encode()
    body = header + recording.getvalue() + f'\r\n--{boundary}--\r\n'.encode()
    request = urllib.request.Request("https://api.openai.com/v1/audio/transcriptions", data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)["text"].strip()


class VoiceTurns:
    def __init__(self, engine, key):
        self.engine = engine
        self.key = key
        self.sequence = 0
        self.lock = threading.Lock()

    def capture(self, samples, local_text):
        with self.lock:
            self.sequence += 1
            seq = self.sequence
        def finish():
            try:
                text = transcribe_turn(samples, self.key) or local_text
            except Exception:
                log.warning("Voice transcription unavailable; using the local transcript", exc_info=True)
                text = local_text
            with self.lock:
                if seq == self.sequence and not self.engine.muted:
                    self.engine.submit_text(text)
        threading.Thread(target=finish, name="voice-turn", daemon=True).start()

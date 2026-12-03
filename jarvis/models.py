"""Speech model manifest and downloader.

Run `python -m jarvis.models` to fetch everything the current config needs.
All files come from the sherpa-onnx project's GitHub releases.
"""
from __future__ import annotations

import sys
import tarfile
import urllib.request
from pathlib import Path

from .config import MODELS_DIR, load

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

# name -> (url, path that must exist once installed, approx download MB, licence note)
MANIFEST = {
    "vad": (f"{BASE}/asr-models/silero_vad.onnx", "silero_vad.onnx", 1, "Silero VAD, MIT"),
    "stt-parakeet": (f"{BASE}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2",
                     "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/encoder.int8.onnx", 460,
                     "NVIDIA Parakeet TDT 0.6B v2 (English), CC-BY-4.0"),
    "stt-whisper": (f"{BASE}/asr-models/sherpa-onnx-whisper-small.en.tar.bz2",
                    "sherpa-onnx-whisper-small.en/small.en-encoder.int8.onnx", 606,
                    "OpenAI Whisper small.en, MIT"),
    "stt-moonshine": (f"{BASE}/asr-models/sherpa-onnx-moonshine-base-en-int8.tar.bz2",
                      "sherpa-onnx-moonshine-base-en-int8/encode.int8.onnx", 240, "Moonshine base (English), MIT"),
    "kokoro": (f"{BASE}/tts-models/kokoro-int8-en-v0_19.tar.bz2",
               "kokoro-int8-en-v0_19/model.int8.onnx", 99, "Kokoro-82M, Apache 2.0"),
    "kokoro-multi": (f"{BASE}/tts-models/kokoro-int8-multi-lang-v1_0.tar.bz2",
                     "kokoro-int8-multi-lang-v1_0/model.int8.onnx", 126, "Kokoro-82M multilingual, Apache 2.0"),
    "hfc": (f"{BASE}/tts-models/vits-piper-en_US-hfc_female-medium.tar.bz2",
            "vits-piper-en_US-hfc_female-medium/en_US-hfc_female-medium.onnx", 64, "Piper voice 'hfc_female', see MODEL_CARD"),
    "ryan": (f"{BASE}/tts-models/vits-piper-en_US-ryan-medium.tar.bz2",
             "vits-piper-en_US-ryan-medium/en_US-ryan-medium.onnx", 64, "Piper voice 'ryan', see MODEL_CARD"),
    "voice-id": (f"{BASE}/speaker-recongition-models/nemo_en_titanet_small.onnx", "nemo_en_titanet_small.onnx", 39,
                 "NVIDIA TitaNet small (voice matching), CC-BY-4.0"),
    "denoise": (f"{BASE}/speech-enhancement-models/dpdfnet_baseline.onnx", "dpdfnet_baseline.onnx", 9,
                "DPDFNet baseline (noise removal), Apache 2.0"),
    "piper": (f"{BASE}/tts-models/vits-piper-en_GB-alan-medium.tar.bz2",
              "vits-piper-en_GB-alan-medium/en_GB-alan-medium.onnx", 64, "Piper voice 'alan', see MODEL_CARD"),
}

KOKORO_DIR = MODELS_DIR / "kokoro-int8-en-v0_19"
PIPER_DIR = MODELS_DIR / "vits-piper-en_GB-alan-medium"
RYAN_DIR = MODELS_DIR / "vits-piper-en_US-ryan-medium"
FEMALE_DIR = MODELS_DIR / "vits-piper-en_US-hfc_female-medium"
KOKORO_MULTI_DIR = MODELS_DIR / "kokoro-int8-multi-lang-v1_0"

# Voice choice (config [tts] engine) -> model to download
VOICE_MODEL = {"indian": "kokoro-multi", "female": "hfc", "ryan": "ryan", "piper": "piper", "kokoro": "kokoro"}
VAD_FILE = MODELS_DIR / "silero_vad.onnx"


def stt_name(cfg) -> str:
    return cfg.stt_model if cfg.stt_model in ("parakeet", "whisper", "moonshine") else "parakeet"


def needed(cfg, speech_in: bool = True) -> list[str]:
    names = ["vad", f"stt-{stt_name(cfg)}"] if speech_in else []
    if speech_in and getattr(cfg, "voice_match", "normal") != "off":
        names.append("voice-id")
    if speech_in and getattr(cfg, "noise_removal", True):
        names.append("denoise")
    if cfg.tts_enabled:
        names.append(VOICE_MODEL.get(cfg.tts_engine, "kokoro-multi"))
    return names


LABELS = {"vad": "Voice detection", "stt-parakeet": "Speech recognition", "stt-whisper": "Speech recognition",
          "stt-moonshine": "Speech recognition", "kokoro": "Voice", "piper": "Voice", "ryan": "Voice", "kokoro-multi": "Voice", "hfc": "Voice",
          "voice-id": "Voice matching", "denoise": "Noise removal"}


def missing(names: list[str]) -> list[str]:
    return [n for n in names if not (MODELS_DIR / MANIFEST[n][1]).exists()]


def _download(url: str, dest: Path, label: str, progress=None) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-assistant"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        last = -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(label, done, total)
            pct = int(done * 100 / total) if total else 0
            if pct != last and pct % 5 == 0:
                print(f"\r  {label}: {done >> 20} MB" + (f" / {total >> 20} MB ({pct}%)" if total else ""),
                      end="", flush=True)
                last = pct
    print()
    tmp.replace(dest)


def ensure(names: list[str], progress=None) -> None:
    """Download whatever is missing. `progress(name, bytes_done, bytes_total)` is called as data arrives;
    `progress(name, -1, 0)` while an archive is being unpacked."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for name in missing(names):
        url, _, mb, licence = MANIFEST[name]
        print(f"Downloading {name} model (~{mb} MB, one time) - {licence}")
        fname = url.rsplit("/", 1)[1]
        dest = MODELS_DIR / fname
        _download(url, dest, name, progress)
        if fname.endswith(".tar.bz2"):
            print(f"  unpacking {fname} ...")
            if progress:
                progress(name, -1, 0)
            with tarfile.open(dest, "r:bz2") as tar:
                tar.extractall(MODELS_DIR, filter="data")
            dest.unlink()
    still = missing(names)
    if still:
        raise RuntimeError(f"Model download incomplete: {still}")


if __name__ == "__main__":
    cfg = load()
    wanted = needed(cfg) if "--all" not in sys.argv else list(MANIFEST)
    ensure(wanted)
    print("Models ready:", ", ".join(wanted))

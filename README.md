# Jarvis

A hands-free voice assistant for Windows. Speech recognition and the voice run on the computer; an optional AI model (OpenAI) handles anything the built-in commands do not cover, including working inside any app by reading its buttons.

**End users:** see [docs/INSTALL.md](docs/INSTALL.md), the full manual.

## Build and run

| | |
|---|---|
| `setup.bat` | One time: creates `.venv`, installs packages, downloads the voice components. Needs Python 3.11 to 3.13. |
| `build-installer.bat` | Runs the tests, builds `Jarvis.exe`, and makes `dist\JarvisSetup-<version>.exe`. |
| `run.bat` | Runs from source with a console (useful for seeing what it hears). |
| `run-background.bat` | Runs from source without a console. |
| `test-brain.bat` | Checks the AI model connections with the saved keys; results in `logs\brain-test.json` and `logs\live-test.json`. |

Switches for `run.bat` / `Jarvis.exe`: `--text` (type commands), `--dry-run` (understand but do not act), `--mic-test`, `--brain-test`, `--setup`, `--background`, `--list-devices`, `-v`.

The OpenAI key lives in `secrets.json` (`openai_api_key`), next to `config.toml` when running from source and in `%LOCALAPPDATA%\Jarvis` when installed. It is git-ignored; never share it or an installer built with it.

## How a sentence is handled

1. **Only the owner** (`voice.py`): DPDFNet removes room noise from the microphone stream; TitaNet voice prints drop any phrase that is not in the owner's voice (other people, TV, Jarvis's own voice) before it is transcribed.
1. **Hearing** (`stt.py`, `audio.py`): Silero voice detection cuts phrases; Parakeet transcribes them. While you are still talking, the words so far are previewed every half second, so the pill wakes the moment "Jarvis" is heard and shows your words live.
2. **Built-in commands** (`nlu/parser.py`): instant, free, no internet. Open, switch, type, keys, volume, chats in WhatsApp/Slack/Telegram/Discord/Teams, searches, timers and more. Each step is read in the light of the previous one ("open WhatsApp and search Karthik" searches inside WhatsApp).
3. **AI model** (`brain.py`): anything the built-in commands cannot carry out with certainty. It works step by step: bring the app up, read the numbered buttons and fields of the window, click or type, look again, until done, and speaks short progress lines and a result. No step limit: it stops when done, when the owner says "stop", when it must wait for the owner (it keeps its working memory for "continue"), or when several steps in a row show nothing new (then it says what is blocking it). Numbers and email addresses in an answer must appear in something it read, or it is made to check again. OpenAI models in order; a slow or busy one is skipped for a while.
4. **Acting** (`actions/`): Windows UI Automation, keyboard and mouse, with OCR as a fallback. Shutdown and restart need a spoken "confirm"; messages are never sent unless the owner said "send".
5. **Memory** (`memory.py`): SQLite full-text index on this computer. Facts the owner asked to remember, plus a one-line note of each AI conversation, are retrieved and handed to the AI model with each request.
6. **Answering** (`tts.py`, `persona.py`): Kokoro (Indian female, default) or Piper voices, made ahead of playback and played back to back through one open audio stream, so there are no pauses between sentences. AI answers are streamed and spoken sentence by sentence while still being written (sentences with unchecked figures are held back). Jarvis's own voice is trimmed out of what it hears next.

## Code map

```
jarvis/
  __main__.py      start-up, run modes, wiring
  audio.py, stt.py microphone, voice detection, transcription, live preview
  echo.py          keeps Jarvis's own voice out of the next phrase
  engine.py        wake word, conversation window, confirmations, dictation, AI hand-off
  nlu/parser.py    built-in command matcher        nlu/router.py  optional local LLM server
  memory.py        long-term memory (local SQLite, full-text search)
  voice.py         noise removal and owner-only voice matching
  actions/dev.py   projects, editors, editor AI chat shortcuts
  brain.py         AI model loop (OpenAI)    brainprobe.py, liveprobe.py  connection tests
  actions/         tools.py (what Jarvis can do), backend_windows.py (doing it), backend.py (dry run)
  persona.py       how it speaks                    tts.py  voices
  pillwin.py       the wake pill, drawn natively    webui.py, web/  app window and setup screens
  ui.py, onboarding.py   fallback interface if the web view is unavailable
packaging/         PyInstaller recipe, Inno Setup script, icon
tests/             pytest suite (runs anywhere; Windows-only parts are faked)
```

Licences of bundled models: TitaNet small (CC-BY-4.0), DPDFNet (Apache 2.0), Silero VAD (MIT), Parakeet TDT 0.6B v2 (CC-BY-4.0), Whisper small.en (MIT), Moonshine base (MIT), Kokoro-82M (Apache 2.0), Piper voices (see each MODEL_CARD), RapidOCR (Apache 2.0).

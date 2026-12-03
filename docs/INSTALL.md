# Jarvis manual

Jarvis is a voice assistant for Windows 10 and 11. You talk; it opens apps and websites, switches windows, types, clicks what you name, opens chats, searches, and reads the screen. Speech is recognised on your own computer, and local AI models (through Ollama) hold the conversation and handle anything the built-in commands do not cover. It speaks Indian English, and Hindi or Marathi when you ask.

- [1. What you need](#1-what-you-need)
- [2. Install](#2-install)
- [3. First-run setup](#3-first-run-setup)
- [4. Using Jarvis](#4-using-jarvis)
- [5. Settings](#5-settings)
- [6. Troubleshooting](#6-troubleshooting)
- [7. Update and uninstall](#7-update-and-uninstall)
- [8. Privacy](#8-privacy)
- [9. For the person building the installer](#9-for-the-person-building-the-installer)

## 1. What you need

| | Minimum |
|---|---|
| Windows | 10 or 11, 64-bit |
| Memory | 8 GB |
| Disk | 2.5 GB free for Jarvis, plus about 28 GB for the three local AI models |
| Microphone | Any; a headset gives the best results |
| Local AI | [Ollama](https://ollama.com/download) with qwen3.5:4b, gemma4:12b and qwen3.8:27b. Setup checks this and offers to download what is missing. A graphics card with 16 GB is recommended. |
| Internet | Only to download Ollama models once, and for web searches. Speech models are inside the installer. |
| WebView2 | Included with Windows 11 and current Windows 10. If the window looks plain, install "Microsoft Edge WebView2 Runtime" from Microsoft. |

No administrator rights are needed. Without Ollama the built-in voice commands still work.

## 2. Install

1. Double-click **JarvisSetup-x.y.z.exe**.
2. If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**. This appears because the installer is not code-signed yet.
3. Choose whether you want a desktop shortcut, then click **Install**.
4. Leave **Check Ollama and the local AI models** and **Start Jarvis now** ticked and click **Finish**.
   A window checks that Ollama is installed and running and that the three models are downloaded, and
   offers to install or download whatever is missing. Run it again any time from the Start menu:
   **Jarvis > Set up local AI (Ollama)**.

Jarvis installs for your Windows account only, into `%LOCALAPPDATA%\Programs\Jarvis`.

## 3. First-run setup

The first time Jarvis starts it walks you through five short screens.

1. **Meet Jarvis.** What it does and what stays private.
2. **Getting Jarvis ready.** The voice components come with the installer, so this screen passes at once.
3. **Check your microphone.** Pick your microphone and say a few words. The bar should reach the green zone; the screen tells you if the level is too low or too high.
4. **Say it out loud.** Three lines appear one at a time, for example "Jarvis, what time is it". Say each one. Nothing is actually opened during this test. If your "Jarvis" is heard as another word, it learns that for you. You can press **Skip**.
5. **You're all set.** Example commands, and a switch to start Jarvis with Windows.

To see these screens again later: open Jarvis, **Settings**, **Run setup again**. Or use the Start menu entry **Jarvis setup wizard**.

## 4. Using Jarvis

Jarvis runs quietly in the background with an icon in the system tray, next to the clock. A small dark pill sits above the taskbar. The moment you say its name the pill grows, its bars move with your voice, and your words appear in it as you speak. While it works the bars turn amber; while it answers they turn green and show its reply. Then it shrinks back. You can hide the idle pill in Settings.

Opening Jarvis from the Start menu or the tray icon shows the app window:

- **Home** greets you, shows what Jarvis is doing, keeps the conversation so far, and has a box where you can type a command instead of saying it.
- **What to say** lists example commands by topic. Click one to run it.
- **Settings** and **Help**.

Closing the window does not stop Jarvis; use **Quit Jarvis** in Help or in the tray menu.

**Talking to it:** say the name and the command in one breath ("Jarvis, open Chrome"), or say "Jarvis", wait for the answer, then speak. After that it is a conversation: it keeps listening between sentences (about 25 seconds with the AI model on, 8 without), so follow-ups and corrections need no name. Say "Jarvis" while it is talking to interrupt it. "That's all" or "go to sleep" ends the conversation.

On longer tasks it tells you what it is doing ("Opening Claude now") and then what it did.

| You want to | Say |
|---|---|
| Open apps, sites, folders | "open Chrome and Notepad" · "open downloads" · "go to github dot com" · "open YouTube in Chrome" |
| Open a chat | "open Rahul's chat in WhatsApp" · "open the chat with design team in Slack" |
| Write a message | "message Mom on WhatsApp saying I'll be late" then "send it" · "send good morning to Papa on WhatsApp" (sends at once) |
| Search | "open WhatsApp and search Karthik" (searches inside WhatsApp) · "open YouTube and search for lo-fi" · "search for mechanical keyboards" · "search this in Chrome" (with text selected) · "play lo-fi on Spotify" · "search for invoice in File Explorer" |
| Work with windows | "switch to VS Code" · "close this" · "minimize Chrome" · "snap this to the left" · "what's open" |
| Type and edit | "type hello world" · "start dictation" … "stop dictation" · "copy that" · "paste" · "undo" · "save" |
| Press keys | "press control shift T" · "new tab" · "go back" · "send it" |
| Do anything in an app (AI model) | "open new chat in Claude" · "open ChatGPT and search my chats for the budget" · "turn on dark mode in settings" |
| Use what's on screen | "click Save" · "click sign in" · "click search and type hello" · "read this" · "what window is this" |
| Control the PC | "volume up" · "set the volume to 40 percent" · "mute" · "pause the music" · "take a screenshot" · "lock the computer" |
| Ask and chat | "status report" · "what's my battery" · "what's the weather" · "what is the tallest building in the world" · "tell him I'm on my way" · "thank you" |
| Time | "what time is it" · "set a timer for five minutes" · "remind me in ten minutes to stretch" |
| Chain things | "open Notepad and type hello" · "minimize this and open YouTube" |
| Remember things | "remember that Papa is saved as Papa Ji on WhatsApp" · "remember my dashboard is at dash.example.com" · "what do you know about Papa" · "forget my dashboard" |
| Read a site for you | "what's the latest amount on my dashboard" · "read the top headline on this page" (AI model). If the site asks you to sign in, Jarvis stops and asks you to; sign in yourself, then say "continue". |
| Code by voice | "open the hands free assistant project in Cursor" · "open the billing project" (uses your default editor) · "open a new chat" · "open Copilot" · "ask Cursor to add a dark mode toggle" · "ask Copilot to explain this file" |
| Git | "what changed" · "pull the latest" · "commit with message fix login" · "commit and push" ("push" asks for "confirm") |
| Control Jarvis | "stop" (stops talking) · "go to sleep" · "what can you do" |

**Things to know**

- "Message …" types a message and waits for "send it". "Send … to …" sends it straight away, because you said send.
- Shutting down or restarting asks for a spoken "confirm".
- "Search this" uses whatever text is highlighted on screen.
- Chats are supported in WhatsApp, Slack, Discord, Telegram and Teams desktop apps.
- A plain "search ..." while WhatsApp, Slack, Telegram, Discord, Teams or Spotify is in front searches inside that app. Say "google ..." or "search the web for ..." for a web search.
- With the AI model on, anything outside the built-in commands is worked out step by step: Jarvis brings the app up, reads the names of its buttons, and clicks or types. Simple commands (open, switch, scroll, type) never use it, so they stay instant.
- Jarvis remembers what you tell it to remember, plus a short note of each conversation it had with the AI model, so "what did I ask you about the invoice yesterday" works and later requests use what it knows ("open my dashboard"). Memory stays on this computer in `memory.db`.
- Projects are found by name in your usual folders (Projects, source\repos, Documents\GitHub, IdeaProjects, lookatclay-projects …). Add others under `project_roots` in the settings file. Supported editors: VS Code, Cursor, Windsurf, Kiro, Antigravity, IntelliJ IDEA, PyCharm, WebStorm, Android Studio.
- Git commands work on the project of the editor in front, or the last project you opened. Pushing uses your normal Git sign-in, so push once by hand first if Git has never asked you to sign in on this PC.
- Jarvis never types passwords or one-time codes. Sign-ins are always yours.
- Longer jobs ("open Zoho Mail, find Karthik's last email and tell me what it says") run until they are finished; there is no step limit. While it works you can talk to it without the name: "stop" stops it, and anything else ("and check the attachment too") is added to the job. If it gets stuck it says what is blocking it instead of guessing; if it pauses for you (a sign-in, a question), "continue" or "yes" picks up exactly where it stopped. It only reports what it actually read on screen.
- Only your voice: once your voice is learned, phrases in any other voice are dropped before they are even transcribed, so background talk cannot turn into commands. Very short phrases ("yes", "stop") are always let through, because a voice cannot be judged from half a second.
- Open questions ("what is ...") are answered aloud when the AI model is on, and looked up in your browser when it is off.

**Shortcuts:** Ctrl+Alt+J turns the microphone off and on. Ctrl+Alt+Space wakes Jarvis without saying its name. Clicking the pill opens the app window.

## 5. Settings

Open Jarvis and go to **Settings**, or right-click the tray icon and choose **Settings**.

| Setting | What it does |
|---|---|
| Name it answers to | The wake word. |
| Microphone | Which microphone to listen on. |
| Only my voice | On by default. Once Jarvis knows your voice it ignores other people, the TV and its own voice coming back through the speakers. "Strict" for a noisy home or office, "Relaxed" if it sometimes ignores you, "Off" so anyone can talk to it. |
| Teach my voice | Read five sentences aloud so Jarvis learns your voice. Setup's "Try it" page already teaches it; if you skipped that, it learns from your first few "Jarvis, …" commands. "Forget" erases it. |
| Remove background noise | Cleans fan, traffic and room noise out of the microphone signal. |
| Hearing | "Fast and accurate" is the default. "Best with accents" is slower but often better with strong accents. "Lightest" uses the least memory and is the least accurate. |
| Keep listening after a command | Seconds during which follow-ups need no name. |
| Only act after hearing the name | Turn off only with a headset in a quiet room. |
| Speak replies / Say what it is doing | Voice feedback. |
| Voice | "Indian female" (default) sounds natural but starts a second or two later. "Female", "Neutral male" and "British male" answer instantly. |
| Manner, It calls you | Jarvis's butler manner or plain facts, and how it addresses you ("sir", your name, or nothing). |
| Think with an AI model | Lets Jarvis handle open requests ("open a new chat in Claude"), work inside any app, and answer questions. |
| Conversation, task and deep thinking models | Which Ollama model does each job. Defaults: qwen3.5:4b (fastest, for talking), gemma4:12b (desktop tasks), qwen3.8:27b ("think harder"). |
| Show the pill when idle | Hide the small bar above the taskbar until Jarvis wakes. |
| Ask before shutting down or restarting | Safety confirmation. |
| Use a local AI model for open requests | For loosely worded requests. Needs LM Studio, llama.cpp or Ollama running on this PC; without one Jarvis simply uses its built-in commands. |
| Start when Windows starts | Launches Jarvis at sign-in. |

In the settings file (**Help**, **Edit config file**): `[dev] editor` is the editor used when you do not name one, `[dev] project_roots` adds project folders, `[editor_chat]` sets the shortcut that opens each editor's AI chat (VS Code Ctrl+Alt+I, Cursor Ctrl+L), and `[memory] enabled = false` switches memory off.

Click **Save and restart** to apply. A newly selected hearing option or voice is downloaded on the next start.

Nicknames for sites, apps and folders ("open client work") are added in the settings file: open Jarvis, **Help**, **Edit config file**.

## 6. Troubleshooting

| Problem | What to do |
|---|---|
| It does not react to its name | Run the setup wizard again and do the "Try it" page; it learns how your "Jarvis" is heard. Check the dot is not red (microphone off). |
| It mishears commands | Check the microphone level in the setup wizard. If the level is fine, set Hearing to "Best with accents" in Settings. |
| It reacts to its own voice or other people | Make sure "Only my voice" is on and Jarvis knows your voice (Settings shows "Knows your voice"). Press **Teach** if not. |
| It ignores me | Set "Only my voice" to "Relaxed", or press **Teach** again from where you usually sit. |
| "Click …" cannot find something | The app does not expose that control's name and the text is not readable on screen. Try the exact visible label. |
| A chat does not open | Make sure the desktop app is installed and signed in. Say the contact's name as it appears in the chat list. |
| An app will not open by name | Add a nickname under `[aliases]` in config.toml with the exact Start-menu name. |
| "My AI models are not answering" / an "AI model error" in the conversation | Double-click **test-brain.bat** in the project folder (or run `Jarvis.exe --brain-test`). It tries both services with your keys and writes the result to `logs\brain-test.json`. A quota error means the free tier is used up for now; a 401 means the key is wrong. |
| Model download fails | Check the internet connection, then **Try again**. A firewall must allow github.com. |
| "Jarvis is already running" | It is in the tray. Right-click its icon, **Quit Jarvis**, then start it again. |
| Something else | The log is at `%LOCALAPPDATA%\Jarvis\logs\jarvis.log`. Open Jarvis, **Help**, **Open logs folder**. |

## 7. Update and uninstall

- **Update:** run the newer JarvisSetup file. Your settings and downloaded models are kept.
- **Uninstall:** Windows Settings, Apps, Installed apps, Jarvis, Uninstall. This also removes the settings, logs and speech models in `%LOCALAPPDATA%\Jarvis`.

## 8. Privacy

- Audio is processed in memory on your computer. It is not saved and not sent anywhere.
- Without the AI model, the only internet use is the one-time model download from GitHub.
- A text log of recognised commands and the actions taken is kept locally in the logs folder. Delete it any time.
- **The AI models run on this computer** through Ollama (qwen3.5:4b for conversation, gemma4:12b for desktop tasks, qwen3.8:27b for "think harder"). Nothing you say is sent to a cloud AI. Only web searches go online: the search words go to DuckDuckGo, Bing, Google News, Wikipedia or Open-Meteo, and the local model answers from what comes back.
- **Your voice print** (192 numbers per phrase that describe how your voice sounds, not a recording) is kept in `voice.json` in Jarvis's data folder and never leaves the computer. Settings, **Forget** deletes it.
- The API keys are stored in `secrets.json` in Jarvis's data folder. Anyone who has that file, or an installer built from a folder that contains it, can use your keys. Do not share either.
- Long-term memory is a file on this computer (`memory.db` in Jarvis's data folder). With the AI model on, the facts you asked it to remember and the few past conversations that match a request go along with that request so the model can use them. Say "forget …", or delete the file, to remove them.
- When Jarvis reads a page for you, the visible text of that page is sent to the AI model.
- If you enable a local LLM server, the text of commands Jarvis could not understand directly is sent to that server on your own machine, never to the internet.

## 9. For the person building the installer

The installer has to be compiled on a Windows PC.

1. Install Python 3.11, 3.12 or 3.13.
2. In the project folder, run **setup.bat** once.
3. Run **build-installer.bat**. It runs the tests, builds `Jarvis.exe` with PyInstaller, installs Inno Setup through winget if it is missing, and compiles the installer.
4. The result is **`dist\JarvisSetup-x.y.z.exe`**. That single file is what you give to other people.

Notes

- The version number comes from `jarvis/__init__.py`.
- Without Inno Setup the build still produces `dist\Jarvis\`, a folder you can zip and share; `Jarvis.exe` inside it runs without installing.
- To remove the "Windows protected your PC" warning for other people, sign the installer with a code-signing certificate (`signtool sign /fd SHA256 /a dist\JarvisSetup-x.y.z.exe`).
- Running from source without building: `run.bat` (console) or `run-background.bat`. Developer switches: `--text`, `--dry-run`, `--mic-test`, `--brain-test`, `--setup`, `--background`, `-v`.
- A `secrets.json` in the project folder is bundled into the build, so the installed app starts with those keys. Delete it before building an installer for anyone else.
- The speech models in `models\` (about 870 MB) are put inside the installer, so the installer is about 1 GB. The build downloads any that are missing first.
- The build asks whether to make a **personal build**. Yes carries over this PC's `voice.json` (your voice print), `memory.db` and `state.json`, so the installed Jarvis knows your voice at once. Never share a personal build. No makes an installer for anyone.
- The Ollama models are not inside the installer (they are about 28 GB); `setup-ollama.ps1` checks and fetches them at the end of setup.

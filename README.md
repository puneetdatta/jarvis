# Jarvis

A personal voice assistant for Windows, built on top of [Claude Code](https://code.claude.com). Say **"Hey Jarvis"** (or press **Ctrl+Alt+J**), speak, and it answers out loud. It can also be reached from your phone through Telegram.

Speech-to-text, the wake word and the voice all run locally and cost nothing. The thinking is done by Claude Code with your own Claude account.

## What it does
- **Voice loop:** wake word or hotkey → local Whisper transcribes → Claude Code answers, with read-only tools, in your work folder → local Kokoro voice speaks the reply. Press the hotkey while it talks to interrupt.
- **Panel:** a small always-on-top window with an animated ring (blue ready, red listening, orange thinking, green speaking) and live captions. Drag it anywhere; right-click it for the menu.
- **Morning briefing:** on the first start of each day (the day starts at 4 AM), Claude reads the status files you list and speaks a short briefing about what is new and what needs action. Each day's briefing is saved in `briefings/`.
- **Telegram:** text or voice notes from your phone; replies come back as text. It answers one paired chat only.
- **Hot-leads reminder:** every morning (never before 7 AM), Telegram gets your follow-up list from `hot_leads.md`. `/leads` shows it, and `/note Acme called, meeting Friday` adds a dated note.
- **Read-only by design:** Claude runs with `Read, Glob, Grep, WebSearch, WebFetch` only, so a misheard command cannot send, post, buy or delete anything.

## Setup
You need Windows 10/11, Python 3.12, a microphone, and [Claude Code](https://code.claude.com) installed and signed in (run `claude` once).

1. Put this folder inside the folder you want Claude to work in, e.g. `C:\Work\Jarvis`. Claude can read everything in the **parent** folder (`C:\Work`).
2. In PowerShell, inside the Jarvis folder:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe download_models.py
   ```

3. Copy `.env.example` to `.env` and set at least `JARVIS_OWNER_NAME`.
4. Double-click **Start Jarvis.bat**. You should hear "Jarvis online." Errors go to `jarvis.log`.

To start it with Windows, put a shortcut to `Start Jarvis.bat` in the Startup folder (Win+R, `shell:startup`). Only one copy can run at a time.

## Telegram (optional)
1. In Telegram, message **@BotFather**, send `/newbot` and follow the steps.
2. Paste the token into `.env` as `TELEGRAM_BOT_TOKEN=`, never into a chat or a commit.
3. Restart Jarvis. The panel shows a 6-digit code; send it to your bot. It replies "Linked".

Commands: `/briefing`, `/leads`, `/note <lead> <what happened>`, `/new`, `/help`. Messages that waited more than 10 minutes (computer off) are not acted on.

## Make it yours
| Where | What |
|---|---|
| top of `jarvis.py` | hotkey, wake-word sensitivity (`WAKE_THRESHOLD`), Whisper size (`base` faster, `medium` better), voice (`bm_george`, `bm_lewis`, `am_michael` ...), speed |
| `jarvis.py` `SYSTEM_PROMPT`, `telegram_link.py` `PHONE_PROMPT` | Jarvis's personality and rules |
| `briefing.py` `STATUS_FILES` | which files the morning briefing reads |
| `briefing.py` `collect_facts()` | add your own read-only data sources (a database, an inbox search, an API) |
| `hot_leads.md` | your follow-up list |
| `claude-skill/SKILL.md` | optional Claude Code skill: copy it to `%USERPROFILE%\.claude\skills\jarvis\` and fix the path, then typing "Jarvis" in Claude Code starts it |

## Code map
| File | Job |
|---|---|
| `jarvis.py` | settings, microphone hub, recorder, wake word, Whisper (`Ears`), Claude (`Brain`), Kokoro voice (`Mouth`), panel (`Hud`), main loop |
| `config.py` | reads your name and work folder from `.env` |
| `briefing.py` | morning briefing |
| `telegram_link.py` | Telegram bot |
| `hot_leads.py` | follow-up list, `/leads`, `/note` |
| `download_models.py` | fetches the local models |
| `start_jarvis.ps1`, `Start Jarvis.bat` | launchers |

## Models and licences
`download_models.py` fetches these from their official sources:
- [faster-whisper small](https://huggingface.co/Systran/faster-whisper-small) (MIT)
- [Kokoro v1.0 ONNX](https://github.com/thewh1teagle/kokoro-onnx) (Apache-2.0)
- [openWakeWord](https://github.com/dscripka/openWakeWord) `hey_jarvis` model: the code is Apache-2.0, but the pre-trained models are **CC BY-NC-SA 4.0 (non-commercial)**. For commercial use, train your own wake word.

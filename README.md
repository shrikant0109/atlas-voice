# Atlas Voice — Full-Laptop Voice Assistant for Windows 10/11

Control your entire Windows 10/11 laptop hands-free with your voice. Atlas combines **always-listening offline wake-word detection** (`"Hey Atlas"`), **instant local fast-path commands**, **Windows SAPI5 voice replies**, and **Gemini AI (`gemini-helium` via the Interactions API)** with tool-calling and live screen vision.

## Features

- **Always Listening with Wake Word**: Say `"Hey Atlas"` (or `"Atlas"`) anytime — uses offline **Vosk** for near-zero CPU background listening, with an automatic energy-gated fallback and a global hotkey (`Ctrl+Alt+Space`).
- **Follow-up Conversation Window**: Stay natural after Atlas replies — for 8 seconds you can say follow-up commands without repeating `"Hey Atlas"`.
- **Hybrid Speed + Smarts**:
  - **Instant local fast-path (<50ms)**: Volume, brightness, mute, play/pause, lock screen, screenshot, open/close apps, browser search, scroll, click, shortcuts, dictation, clock, battery — works even without internet or an API key.
  - **Gemini AI brain (`gemini-helium`)**: Handles natural, multi-step, file, shell, and visual commands (*"Find my resume PDF and open it"*, *"What's on my screen right now?"*, *"Summarize the notes file on my Desktop"*).
- **Full Laptop Control**:
  - **Apps, Windows & Browser**: Open/close apps, list/focus/minimize/maximize/snap windows, open URLs, search Google/YouTube/GitHub/Wikipedia/Maps.
  - **Mouse, Keyboard & Dictation**: Click, double-click, right-click, move, drag, scroll, type, copy/paste, hotkeys, and continuous dictation mode.
  - **System Controls**: Exact volume & mute (`pycaw`), screen brightness, media keys, screenshots, battery/CPU/RAM/disk status, lock, sleep, restart, shutdown.
  - **Files & Terminal**: List, search, read, write, copy, move/rename, Recycle Bin delete, and PowerShell/CMD execution.
- **Built-in Safety Guardrails**:
  - Risky shell commands, file deletions, sleep, restart, and shutdown **always require confirmation** — say **"Yes / Confirm"** or **"No / Cancel"**, or click **Approve / Cancel** on the floating HUD banner.
  - Catastrophic commands (`format c:`, deleting `System32`, etc.) are hard-blocked.
  - PyAutoGUI failsafe is enabled: slam your mouse to the **top-left corner** of the screen to instantly abort any automation.
- **Floating Desktop HUD**: Always-on-top draggable pill showing status (`idle`, `listening`, `thinking`, `speaking`, `dictating`, `confirm`), expandable drawer with live transcript/action log, mic pause button, and a **typed command input** for quiet rooms.

---

## Quick Start (Windows 10/11)

1. **Copy the `atlas_voice` folder** onto your Windows laptop (e.g., `C:\Users\<You>\atlas_voice`).
2. Make sure **Python 3.10–3.12** is installed (with **"Add Python to PATH"** checked).
3. Double-click **`setup_windows.bat`**.
   - Creates `.venv` and installs all dependencies (uses `sounddevice` — no tricky PyAudio builds!).
   - Creates `.env` from `.env.example`.
   - Offers to download the ~40 MB offline Vosk English model for instant, low-CPU wake-word detection.
4. Open **`.env`** and paste your Gemini API key:
   ```env
   GEMINI_API_KEY=your_key_here
   ```
   *(Get a key from https://aistudio.google.com/apikey — skip this step if you only want instant offline commands.)*
5. Double-click **`run_atlas.bat`**.

### Optional: Auto-Start With Windows
Press `Win + R`, type `shell:startup`, and place a shortcut to **`run_atlas_silent.vbs`** inside that folder. Atlas will launch quietly in the background every time you sign in.

---

## Voice Command Examples

### Instant Commands (Offline / <50ms)
| Category | Say `"Hey Atlas, ..."` |
|---|---|
| Apps | `open Chrome`, `open VS Code`, `open Notepad`, `open Settings`, `close Spotify` |
| Windows | `minimize window`, `maximize window`, `snap left`, `snap right`, `show desktop`, `switch to Chrome` |
| Browser | `search Google for weather in Mumbai`, `search YouTube for lo-fi beats`, `open github.com` |
| Volume | `set volume to 40`, `volume up`, `volume down`, `mute`, `unmute` |
| Brightness | `set brightness to 70`, `brightness up`, `brightness down` |
| Media | `play`, `pause`, `next track`, `previous track` |
| System | `take a screenshot`, `battery status`, `what time is it`, `lock my laptop`, `sleep laptop` |
| Mouse/Keys | `scroll down`, `scroll up`, `click`, `double click`, `right click`, `copy`, `paste`, `undo`, `save`, `new tab`, `close tab` |
| Dictation | `type Hello everyone`, `start dictation` → *(speak freely)* → `stop dictation` |
| Controls | `go to sleep`, `new conversation`, `exit Atlas` |

### Smart Natural Commands (Powered by Gemini)
- *"Find my resume PDF in Downloads and open it."*
- *"What's on my screen right now? Explain the error message."*
- *"Create a note called todo.txt on my Desktop with milk, eggs, and call mom."*
- *"Check how much RAM and free disk space I have."*
- *"Run ipconfig and tell me my IP address."*
- *"Open Chrome, snap it to the left, and open VS Code on the right."*

---

## Configuration

Edit `.env` or `config.json` to customize:
- `wake_words`: e.g., `["hey atlas", "atlas"]`
- `push_to_talk_hotkey`: default `ctrl+alt+space`
- `gemini_model`: default `gemini-helium`
- `confirm_shell_commands`, `confirm_file_deletes`, `confirm_power_actions`: safety gates (recommended `true`)
- `app_aliases`: add shortcuts for your own installed apps and paths

---

## Project Layout

```text
atlas_voice/
├── atlas/
│   ├── app.py            # Main orchestrator (wake loop, hotkey, confirmations, HUD)
│   ├── brain.py          # Gemini Interactions API agent + tool declarations + screen vision
│   ├── config.py         # .env & config.json loader
│   ├── fast_commands.py  # Instant zero-latency local command router
│   ├── hud.py            # Floating always-on-top Tkinter pill HUD
│   ├── safety.py         # Shell/delete/power safety guardrails
│   ├── speech.py         # sounddevice mic, Vosk offline wake word, STT, SAPI5 TTS
│   └── actions/
│       ├── apps.py       # App launching, window control, browser search
│       ├── input_ctrl.py # Mouse, keyboard, dictation, clipboard
│       ├── system_ctrl.py# Volume, brightness, media, power, screenshots, status
│       └── files_shell.py# File operations and safe PowerShell/CMD runner
├── tests/test_atlas.py   # Cross-platform unit tests
├── download_vosk_model.py
├── setup_windows.bat
├── run_atlas.bat
├── run_atlas_silent.vbs
├── config.json
├── .env.example
└── requirements.txt
```

## Troubleshooting

- **Microphone not detected**: Check Windows Settings → Privacy & security → Microphone → ensure desktop apps can access your microphone.
- **No voice heard during confirmation**: You can always click **Approve (Yes)** or **Cancel (No)** directly on the floating HUD banner.
- **Logs**: Check `%USERPROFILE%\.atlas_voice\atlas.log` for full diagnostics and action history.
- **Run tests**: `python -m unittest discover -s tests -v`

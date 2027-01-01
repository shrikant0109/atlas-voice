# ARGON — JARVIS-Style Voice Assistant for Windows 10/11

![Argon AI Command Center](assets/argon-command-center.png)

Control your entire Windows 10/11 laptop hands-free with **Argon** (formerly Atlas Voice) — featuring a **live holographic JARVIS Command Center UI**, an **auto floating always-on-top AI pop-up**, **Phone ↔ Laptop Wi-Fi Remote Link (QR code + PIN)**, **WhatsApp read-ask-confirm-reply**, **native `F9` / `Ctrl+Alt+Space` global hotkeys**, and **Gemini AI (`gemini-3.5-flash-lite`)** with screen vision.

## Key Features

- **Live JARVIS Command Center UI**: Rotating 3D wireframe neural sphere, live oscilloscope audio waveform, real-time `psutil` CPU/RAM/Disk/Network/Battery/Health gauge, live activity feed, quick controls, and emergency stop — opens automatically as a frameless Edge/Chrome desktop app.
- **Auto Floating AI Pop-up**: Switch away to Chrome, WhatsApp, or VS Code and a compact glowing always-on-top **Argon** pop-up floats right over your screen. Click **`⤢`** anytime to return to the full Command Center.
- **Phone ↔ Laptop Remote Link (No Extra App Needed)**:
  - Open **Settings → Phone ↔ Laptop Remote Link** and scan the QR code with your Android or iPhone on the same Wi-Fi.
  - Speak commands through your phone mic, tap remote controls (`Chrome`, `WhatsApp`, `Vol +/-`, `Mute`, `Brightness`, `Screenshot`, `Lock PC`), view your live laptop screen, push clipboard text/URLs, and approve/decline actions right from your phone.
  - Protected with a rotating **6-digit pairing PIN** (localhost requires no PIN).
- **Hands-Free WhatsApp Assistant**: Click **`💬 WhatsApp`** or say *"Hey Argon, check my WhatsApp"*. Argon reads the open chat on screen, speaks the latest message aloud, asks for your reply, confirms the exact recipient and text, and sends only after you approve.
- **Instant Activation**:
  - **Voice**: Energy-gated Google Speech (`en-IN`) wake word (`"Hey Argon"` / `"Hey Atlas"`), with offline **Vosk** backup.
  - **Single key**: Native Windows `RegisterHotKey` for **`F9`** and **`Ctrl+Alt+Space`** (no admin needed).
  - **One click**: Glowing **`🎙 F9`** button on both the Command Center and floating pop-up.
- **Full Laptop Control + Safety Guardrails**:
  - Open/close apps, switch/snap windows, search Google/YouTube/GitHub, mouse & keyboard automation, continuous dictation, volume (`pycaw`), brightness, media keys, screenshots, file search/edit/Recycle Bin delete, and PowerShell/CMD execution.
  - Catastrophic shell commands are hard-blocked; risky commands, deletes, power actions, and WhatsApp replies always ask for confirmation (**voice "Yes"/"No"** or **HUD / phone Approve/Decline**).
  - PyAutoGUI failsafe is enabled (slam mouse to top-left corner to abort).

---

## Quick Start (Windows 10/11)

1. **Download or clone this repo**:
   ```cmd
   git clone https://github.com/shrikant0109/atlas-voice.git
   cd atlas-voice
   ```
   *(Or click **Code → Download ZIP** and extract it.)*
2. **Run one-click setup** (requires Python 3.10–3.13; detects both `python` and `py`):
   ```cmd
   setup_windows.bat
   ```
3. **Add your Gemini API key** to `.env` (free key: https://aistudio.google.com/apikey):
   ```env
   GEMINI_API_KEY=your_key_here
   ```
4. **Launch Argon**:
   ```cmd
   run_atlas.bat
   ```

*(Optional auto-start on boot: press `Win + R` → `shell:startup` → add a shortcut to `run_atlas_silent.vbs`.)*

---

## Voice Command Examples

| Category | Say `"Hey Argon, ..."` |
|---|---|
| WhatsApp | `check my WhatsApp`, `what is he saying on WhatsApp` |
| Apps & Windows | `open Chrome`, `open VS Code`, `snap left`, `show desktop`, `close window` |
| Vision & AI | `what's on my screen?`, `find my resume PDF in Downloads and open it` |
| System | `set volume to 50`, `mute`, `brightness up`, `take a screenshot`, `battery status`, `lock my laptop` |
| Dictation | `type Hello everyone`, `start dictation` → *(speak freely)* → `stop dictation` |
| Identity | `change your name to Jarvis` *(updates wake word & saves to `config.json` live!)* |

---

## Architecture & Tests

```text
atlas_voice/
├── atlas/
│   ├── app.py            # Main orchestrator, native Win32 hotkeys, _MultiHUD sync
│   ├── brain.py          # Gemini Interactions API (gemini-3.5-flash-lite + fast fallback)
│   ├── config.py         # .env & config.json loader + live persistence
│   ├── fast_commands.py  # Instant zero-latency local command router
│   ├── hud.py            # Always-on-top floating AI pop-up pill
│   ├── safety.py         # Shell/delete/power confirmation guardrails
│   ├── speech.py         # sounddevice mic, Google/Vosk hybrid STT, Windows SAPI TTS
│   ├── ui_server.py      # Localhost/LAN API bridge, psutil telemetry, PIN auth
│   ├── web/
│   │   ├── index.html    # Holographic JARVIS Command Center UI
│   │   └── mobile.html   # Phone ↔ Laptop mobile remote web app
│   └── actions/          # apps.py, input_ctrl.py, system_ctrl.py, files_shell.py, whatsapp.py
├── assets/argon-command-center.png
├── tests/test_atlas.py
├── setup_windows.bat / run_atlas.bat / run_atlas_silent.vbs
└── config.json / .env.example / requirements.txt
```

Run tests:
```bash
python -m unittest discover -s tests -v
```

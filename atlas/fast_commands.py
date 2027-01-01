"""Instant local command router for zero-latency everyday voice commands."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .actions.apps import AppActions
from .actions.input_ctrl import InputActions
from .actions.system_ctrl import SystemActions


@dataclass
class FastResult:
    handled: bool
    reply: str = ""
    control: str = ""  # Optional app control signal: "dictation_on", "dictation_off", "sleep_mode", "exit", "reset_context"


class FastCommandRouter:
    """Executes common laptop commands locally in <50ms without an LLM round-trip."""

    def __init__(self, apps: AppActions, inputs: InputActions, system: SystemActions) -> None:
        self.apps = apps
        self.inputs = inputs
        self.system = system

    def try_handle(self, transcript: str) -> FastResult:
        raw = (transcript or "").strip()
        if not raw:
            return FastResult(False)

        text = re.sub(r"[.!?,]+$", "", raw.lower()).strip()
        # Strip polite filler prefixes
        text = re.sub(r"^(please|can you|could you|would you|atlas)\s+", "", text).strip()

        # ── Assistant mode controls ──────────────────────────────────────────
        if text in {"start dictation", "dictation mode", "dictate", "start typing mode"}:
            return FastResult(True, "Dictation mode on. Say 'stop dictation' when done.", control="dictation_on")
        if text in {"stop dictation", "exit dictation", "end dictation"}:
            return FastResult(True, "Dictation mode off.", control="dictation_off")
        if text in {"go to sleep", "stop listening", "never mind", "nevermind", "cancel"}:
            return FastResult(True, "Okay, standing by.", control="sleep_mode")
        if text in {"new conversation", "reset context", "forget that"}:
            return FastResult(True, "Conversation context cleared.", control="reset_context")
        if text in {"exit atlas", "quit atlas", "shut down atlas", "close atlas", "exit argon", "quit argon"}:
            return FastResult(True, "Shutting down. Goodbye!", control="exit")

        # ── WhatsApp hands-free read & reply flow ────────────────────────────
        if "whatsapp" in text and any(
            word in text
            for word in ("read", "check", "reply", "chat", "message", "saying", "sent", "say")
        ):
            return FastResult(True, "", control="whatsapp_reply_flow")

        # ── Instant greetings & info (0ms, no API call) ──────────────────────
        if text in {"hi", "hello", "hey", "good morning", "good afternoon", "good evening"}:
            name = getattr(self.apps.config, "assistant_name", "Argon")
            return FastResult(True, f"Hi! I am {name}. How can I help you?")
        if text in {"who are you", "what is your name", "what's your name"}:
            name = getattr(self.apps.config, "assistant_name", "Argon")
            return FastResult(True, f"I am {name}, your voice assistant.")
        if text in {"close window", "close this", "close this window"}:
            self.inputs.press_hotkey(["alt", "f4"])
            return FastResult(True, "Closed the active window.")
        if text in {"open downloads", "show downloads"}:
            import os
            os.startfile(str(os.path.join(os.path.expanduser("~"), "Downloads"))) if hasattr(os, "startfile") else None
            return FastResult(True, "Opening Downloads.")
        if text in {"open documents", "show documents"}:
            import os
            os.startfile(str(os.path.join(os.path.expanduser("~"), "Documents"))) if hasattr(os, "startfile") else None
            return FastResult(True, "Opening Documents.")
        if text in {"open desktop", "show desktop folder"}:
            import os
            os.startfile(str(os.path.join(os.path.expanduser("~"), "Desktop"))) if hasattr(os, "startfile") else None
            return FastResult(True, "Opening Desktop folder.")

        # ── Volume ───────────────────────────────────────────────────────────
        m = re.match(r"^(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*(?:percent|%)?$", text)
        if m:
            res = self.system.set_volume(int(m.group(1)))
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if re.match(r"^(?:turn\s+)?(?:the\s+)?volume\s+up$|^louder$|^increase\s+(?:the\s+)?volume$", text):
            res = self.system.change_volume(+12)
            return FastResult(True, res.get("message") or res.get("error", "Volume up."))

        if re.match(r"^(?:turn\s+)?(?:the\s+)?volume\s+down$|^quieter$|^softer$|^decrease\s+(?:the\s+)?volume$", text):
            res = self.system.change_volume(-12)
            return FastResult(True, res.get("message") or res.get("error", "Volume down."))

        if text in {"mute", "mute audio", "mute sound", "mute volume", "silence"}:
            res = self.system.set_mute(True)
            return FastResult(True, res.get("message") or res.get("error", "Muted."))

        if text in {"unmute", "unmute audio", "unmute sound", "unmute volume"}:
            res = self.system.set_mute(False)
            return FastResult(True, res.get("message") or res.get("error", "Unmuted."))

        if text in {"what is the volume", "what's the volume", "volume level", "check volume"}:
            res = self.system.get_volume()
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        # ── Brightness ───────────────────────────────────────────────────────
        m = re.match(r"^(?:set\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*(?:percent|%)?$", text)
        if m:
            res = self.system.set_brightness(int(m.group(1)))
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if re.match(r"^(?:turn\s+)?brightness\s+up$|^brighter$|^increase\s+(?:the\s+)?brightness$", text):
            res = self.system.change_brightness(+15)
            return FastResult(True, res.get("message") or res.get("error", "Brightness up."))

        if re.match(r"^(?:turn\s+)?brightness\s+down$|^dimmer$|^decrease\s+(?:the\s+)?brightness$", text):
            res = self.system.change_brightness(-15)
            return FastResult(True, res.get("message") or res.get("error", "Brightness down."))

        # ── Media ────────────────────────────────────────────────────────────
        if text in {"play", "pause", "play pause", "pause music", "resume music", "play music"}:
            res = self.system.media_control("play_pause")
            return FastResult(True, res.get("message") or res.get("error", "Done."))
        if text in {"next song", "next track", "skip song", "skip track"}:
            res = self.system.media_control("next")
            return FastResult(True, "Skipped to next track.")
        if text in {"previous song", "previous track", "last song", "go back track"}:
            res = self.system.media_control("previous")
            return FastResult(True, "Previous track.")

        # ── Power & System ───────────────────────────────────────────────────
        if text in {"lock laptop", "lock my laptop", "lock screen", "lock computer", "lock pc", "lock"}:
            res = self.system.lock_screen()
            return FastResult(True, res.get("message") or res.get("error", "Locked."))

        if text in {"sleep laptop", "sleep my laptop", "put laptop to sleep", "sleep computer"}:
            res = self.system.sleep_laptop()
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"shutdown laptop", "shut down laptop", "shut down my laptop", "shutdown computer", "turn off laptop"}:
            res = self.system.shutdown_laptop(restart=False)
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"restart laptop", "restart my laptop", "reboot laptop", "restart computer", "reboot"}:
            res = self.system.shutdown_laptop(restart=True)
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"cancel shutdown", "abort shutdown", "cancel restart"}:
            res = self.system.cancel_shutdown()
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"take a screenshot", "take screenshot", "screenshot", "capture screen"}:
            res = self.system.take_screenshot()
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"what time is it", "what's the time", "time", "current time", "what is the date", "what's today's date", "date"}:
            res = self.system.get_time_and_date()
            return FastResult(True, res.get("message", "Done."))

        if text in {"battery", "battery level", "battery status", "check battery", "how much battery"}:
            info = self.system.get_system_status()
            if "battery_percent" in info:
                state = "charging" if info.get("plugged_in") else "on battery"
                return FastResult(True, f"Battery is at {info['battery_percent']} percent, {state}.")
            return FastResult(True, f"CPU is at {info.get('cpu_percent', '?')} percent and RAM at {info.get('ram_percent', '?')} percent.")

        # ── Browser & Search ─────────────────────────────────────────────────
        m = re.match(r"^(?:search\s+)?youtube\s+(?:for\s+)?(.+)$", text)
        if m:
            res = self.apps.web_search(m.group(1), engine="youtube")
            return FastResult(True, res.get("message") or res.get("error", "Searching YouTube."))

        m = re.match(r"^(?:search\s+(?:google\s+)?for|google)\s+(.+)$", text)
        if m:
            res = self.apps.web_search(m.group(1), engine="google")
            return FastResult(True, res.get("message") or res.get("error", "Searching Google."))

        m = re.match(r"^open\s+([a-z0-9.-]+\.(?:com|org|net|io|dev|in|ai|gov|edu|co|app)(?:/\S*)?)$", text)
        if m:
            res = self.apps.open_url(m.group(1))
            return FastResult(True, res.get("message") or res.get("error", "Opening website."))

        # ── Windows & Apps ───────────────────────────────────────────────────
        if text in {"show desktop", "minimize all", "minimize everything"}:
            res = self.apps.control_window("show_desktop")
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"switch window", "next window", "alt tab"}:
            res = self.apps.control_window("switch_next")
            return FastResult(True, "Switched window.")

        if text in {"minimize window", "minimize this", "minimize"}:
            res = self.apps.control_window("minimize")
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"maximize window", "maximize this", "maximize"}:
            res = self.apps.control_window("maximize")
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"snap left", "window left"}:
            res = self.apps.control_window("snap_left")
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        if text in {"snap right", "window right"}:
            res = self.apps.control_window("snap_right")
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        m = re.match(r"^(?:switch|go|focus)\s+(?:to\s+)?(.+)$", text)
        if m and m.group(1) not in {"desktop"}:
            target = m.group(1).strip()
            res = self.apps.control_window("focus", target)
            if res.get("ok"):
                return FastResult(True, res["message"])

        # Simple direct app launch — let multi-clause requests go to Gemini
        m = re.match(r"^(?:open|launch|start)\s+([a-z0-9 ]{2,25})$", text)
        if m and not any(w in m.group(1) for w in ("and ", "then ", "file ", "folder ", "that ", "my ", "the ")):
            app_name = m.group(1).strip()
            if app_name in self.apps.config.app_aliases:
                res = self.apps.open_app(app_name)
                return FastResult(True, res.get("message") or res.get("error", "Opening."))

        m = re.match(r"^(?:close|quit)\s+([a-z0-9 ]{2,25})$", text)
        if m and m.group(1).strip() in self.apps.config.app_aliases:
            res = self.apps.close_app(m.group(1).strip())
            return FastResult(True, res.get("message") or res.get("error", "Done."))

        # ── Mouse, Scroll & Keyboard shortcuts ───────────────────────────────
        if text in {"scroll down", "page down"}:
            self.inputs.scroll("down", 600)
            return FastResult(True, "Scrolled down.")
        if text in {"scroll up", "page up"}:
            self.inputs.scroll("up", 600)
            return FastResult(True, "Scrolled up.")
        if text in {"click", "left click"}:
            self.inputs.mouse_click(button="left")
            return FastResult(True, "Clicked.")
        if text in {"double click"}:
            self.inputs.mouse_click(button="left", clicks=2)
            return FastResult(True, "Double clicked.")
        if text in {"right click"}:
            self.inputs.mouse_click(button="right")
            return FastResult(True, "Right clicked.")

        simple_hotkeys = {
            "copy": ["ctrl", "c"],
            "paste": ["ctrl", "v"],
            "cut": ["ctrl", "x"],
            "undo": ["ctrl", "z"],
            "redo": ["ctrl", "y"],
            "select all": ["ctrl", "a"],
            "save": ["ctrl", "s"],
            "save file": ["ctrl", "s"],
            "new tab": ["ctrl", "t"],
            "close tab": ["ctrl", "w"],
            "reopen tab": ["ctrl", "shift", "t"],
            "refresh": ["f5"],
            "reload page": ["ctrl", "r"],
        }
        if text in simple_hotkeys:
            self.inputs.press_hotkey(simple_hotkeys[text])
            return FastResult(True, f"{text.title()}.")

        simple_keys = {
            "press enter": "enter",
            "hit enter": "enter",
            "enter": "enter",
            "press escape": "escape",
            "escape": "escape",
            "press tab": "tab",
            "backspace": "backspace",
        }
        if text in simple_keys:
            self.inputs.press_key(simple_keys[text])
            return FastResult(True, f"Pressed {simple_keys[text]}.")

        # Direct inline typing (preserve original capitalization)
        m = re.match(r"^(?:please\s+)?(?:type|dictate|write)\s+(.+)$", raw, flags=re.IGNORECASE)
        if m and not re.search(r"\b(in notepad|into notepad|an email|a script|a file|code)\b", raw, flags=re.IGNORECASE):
            payload = m.group(1).strip()
            res = self.inputs.type_text(payload)
            return FastResult(True, "Typed." if res.get("ok") else res.get("error", "Typing failed."))

        return FastResult(False)

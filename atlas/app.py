"""Main application orchestrator for Argon / Atlas Voice."""

from __future__ import annotations

import logging
import queue
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from .actions.apps import AppActions
from .actions.files_shell import FileAndShellActions
from .actions.input_ctrl import InputActions
from .actions.system_ctrl import SystemActions
from .actions.whatsapp import WhatsAppActions
from .brain import AtlasBrain
from .config import AtlasConfig, load_config, save_config_updates
from .fast_commands import FastCommandRouter
from .hud import AtlasHUD
from .safety import SafetyGuard
from .speech import SpeechEngine
from .ui_server import ArgonUIServer


def _setup_logging(config: AtlasConfig) -> None:
    Path(config.log_file).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(config.log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def _friendly_action_phrase(desc: str) -> str:
    """Turn a tool call log string into a crisp spoken status update."""
    name = desc.split("(", 1)[0].strip()
    m_app = re.search(r"app_name=['\"]([^'\"]+)['\"]", desc)
    m_q = re.search(r"query=['\"]([^'\"]+)['\"]", desc)
    m_url = re.search(r"url=['\"]([^'\"]+)['\"]", desc)
    if name == "open_app" and m_app:
        return f"Opening {m_app.group(1)}."
    if name == "close_app" and m_app:
        return f"Closing {m_app.group(1)}."
    if name == "web_search" and m_q:
        return f"Searching for {m_q.group(1)}."
    if name == "open_url" and m_url:
        return f"Opening {m_url.group(1)}."
    if name == "look_at_screen":
        return "Looking at your screen."
    if name == "take_screenshot":
        return "Taking a screenshot."
    if name == "search_files":
        return "Searching your files."
    if name == "run_shell_command":
        return "Running command."
    if name == "set_assistant_name":
        return "Updating my name."
    return ""


class _MultiHUD:
    """Broadcasts every HUD update to both the JARVIS Command Center and the floating AI pop-up."""

    def __init__(self, targets: list[object]) -> None:
        self._targets = [t for t in targets if t is not None]

    def __getattr__(self, name: str):
        def _fanout(*args, **kwargs):
            for t in self._targets:
                fn = getattr(t, name, None)
                if callable(fn):
                    try:
                        fn(*args, **kwargs)
                    except Exception:
                        pass
        return _fanout


class AtlasApp:
    """Coordinates wake-word listening, hotkey trigger, fast router, Gemini brain, TTS, and HUD."""

    def __init__(self, config: AtlasConfig) -> None:
        self.config = config
        self.logger = logging.getLogger("atlas.app")

        self.stop_event = threading.Event()
        self.paused = threading.Event()
        self.manual_listen_event = threading.Event()
        self.dictation_mode = False
        self.follow_up_until = 0.0

        self._cmd_lock = threading.Lock()
        self._text_q: queue.Queue[str] = queue.Queue()
        self._last_announced = ""

        # Interactive confirmation synchronization (supports BOTH HUD buttons and voice yes/no)
        self._confirm_lock = threading.Lock()
        self._confirm_event = threading.Event()
        self._confirm_result: Optional[bool] = None

        # Wire UI: full holographic JARVIS Command Center + auto floating always-on-top AI pop-up
        self.ui_server: Optional[ArgonUIServer] = None
        self.mini_pill: Optional[AtlasHUD] = None
        self.hud: Optional[object] = None
        if config.show_hud and config.ui_mode == "jarvis":
            self.ui_server = ArgonUIServer(
                get_meta=self._get_ui_meta,
                on_listen=self.trigger_listen,
                on_command=self.enqueue_text_command,
                on_confirm=self.resolve_confirmation,
                on_toggle=self._handle_ui_toggle,
                on_test_voice=self.test_voice,
                on_reset_context=self.reset_context,
                on_rename=self.rename_assistant,
                on_update_settings=self._update_settings,
                on_quit=self.shutdown,
                on_ui_focus=self._on_ui_focus,
                on_clipboard=self._handle_phone_clipboard,
                on_get_screen=lambda: self.system.capture_screen_base64(max_width=1024),
                enable_phone_link=True,
            )
            self.mini_pill = AtlasHUD(
                assistant_name=config.assistant_name,
                activate_key=config.push_to_talk_hotkey.upper(),
                opacity=config.hud_opacity,
                tts_enabled=config.tts_enabled,
                start_hidden=not config.top_widget_always_on,
                dock_top=True,
                on_open_full=self.open_command_center,
                on_toggle_pause=self.toggle_pause,
                on_toggle_tts=self.toggle_tts,
                on_toggle_dictation=self.toggle_dictation,
                on_test_voice=self.test_voice,
                on_trigger_listen=self.trigger_listen,
                on_text_command=self.enqueue_text_command,
                on_reset_context=self.reset_context,
                on_quit=self.shutdown,
                on_confirm_choice=self.resolve_confirmation,
            )
            self.hud = _MultiHUD([self.ui_server, self.mini_pill])
        elif config.show_hud:
            self.mini_pill = AtlasHUD(
                assistant_name=config.assistant_name,
                activate_key=config.push_to_talk_hotkey.upper(),
                opacity=config.hud_opacity,
                tts_enabled=config.tts_enabled,
                dock_top=True,
                on_toggle_pause=self.toggle_pause,
                on_toggle_tts=self.toggle_tts,
                on_toggle_dictation=self.toggle_dictation,
                on_test_voice=self.test_voice,
                on_trigger_listen=self.trigger_listen,
                on_text_command=self.enqueue_text_command,
                on_reset_context=self.reset_context,
                on_quit=self.shutdown,
                on_confirm_choice=self.resolve_confirmation,
            )
            self.hud = self.mini_pill

        # Wire subsystems
        self.safety = SafetyGuard(config, confirm_cb=self._confirm_action)
        self.apps = AppActions(config, self.safety)
        self.inputs = InputActions()
        self.system = SystemActions(config, self.safety)
        self.files_shell = FileAndShellActions(config, self.safety)
        self.whatsapp = WhatsAppActions(config, self.safety, self.apps, self.inputs, self.system)
        self.fast = FastCommandRouter(self.apps, self.inputs, self.system)
        self.speech = SpeechEngine(
            config,
            on_level=self._on_mic_level,
            on_speaking_change=self._on_speaking_change,
        )

        self.brain = AtlasBrain(
            config=config,
            apps=self.apps,
            inputs=self.inputs,
            system=self.system,
            files_shell=self.files_shell,
            on_action=self._on_action,
            on_rename=self.rename_assistant,
        )

    def rename_assistant(self, new_name: str) -> dict:
        """Persist a new assistant name & wake word and reload the Vosk grammar immediately."""
        clean = re.sub(r"[^a-zA-Z0-9 ]+", "", new_name or "").strip()
        if not clean:
            return {"ok": False, "error": "Please provide a simple name using letters or numbers."}
        display_name = clean.title()
        low = clean.lower()
        new_wake_words = [f"hey {low}", low]
        self.config.assistant_name = display_name
        self.config.wake_words = new_wake_words
        save_config_updates({"assistant_name": display_name, "wake_words": new_wake_words})
        self.speech.reload_wake_words()
        if self.hud:
            self.hud.set_assistant_name(display_name)
        self._set_state("idle", f'Say "Hey {display_name}"')
        return {
            "ok": True,
            "name": display_name,
            "wake_words": new_wake_words,
            "message": f"Renamed to {display_name}. Wake word updated to Hey {display_name} and saved permanently.",
        }

    # ── Callbacks ────────────────────────────────────────────────────────────
    def _set_state(self, state: str, label: str = "") -> None:
        if state == "idle" and not label:
            key_lbl = self.config.push_to_talk_hotkey.upper()
            label = f'Press {key_lbl} or "Hey {self.config.assistant_name}"'
        if self.hud:
            self.hud.set_state(state, label)

    def _on_mic_level(self, level: float) -> None:
        if self.hud:
            self.hud.set_mic_level(level)

    def _on_speaking_change(self, speaking: bool, text: str) -> None:
        if speaking:
            short = text if len(text) <= 34 else text[:31] + "..."
            self._set_state("speaking", short)
        else:
            if self.paused.is_set():
                self._set_state("paused")
            elif self.dictation_mode:
                self._set_state("dictating")
            elif time.monotonic() < self.follow_up_until:
                self._set_state("listening", "Listening (follow-up)...")
            else:
                self._set_state("idle")

    def _on_action(self, desc: str) -> None:
        self.logger.info("Action: %s", desc)
        if self.hud:
            self.hud.set_action(desc)
        phrase = _friendly_action_phrase(desc)
        if phrase and phrase != self._last_announced:
            self._last_announced = phrase
            self._set_state("thinking", phrase)
            self.speech.speak(phrase)

    def toggle_pause(self) -> None:
        if self.paused.is_set():
            self.paused.clear()
            self._set_state("idle")
            if self.hud:
                self.hud.set_paused(False)
            self.speech.speak("Listening resumed.")
        else:
            self.paused.set()
            self.follow_up_until = 0.0
            self._set_state("paused")
            if self.hud:
                self.hud.set_paused(True)
            self.speech.speak("Microphone paused.")

    def toggle_tts(self) -> None:
        new_state = not self.speech.tts_enabled
        self.speech.set_tts_enabled(new_state)
        self.config.tts_enabled = new_state
        if self.hud:
            self.hud.set_tts_enabled(new_state)
            self.hud.set_action("Voice replies ON" if new_state else "Voice replies MUTED")
        if new_state:
            self.speech.speak("Voice replies enabled.")

    def toggle_dictation(self) -> None:
        self.dictation_mode = not self.dictation_mode
        if self.hud:
            self.hud.set_dictating(self.dictation_mode)
        if self.dictation_mode:
            self.follow_up_until = time.monotonic() + 60.0
            self._respond("Dictation mode on. Speak to type.")
        else:
            self.follow_up_until = time.monotonic() + self.config.follow_up_seconds
            self._respond("Dictation mode off.")

    def test_voice(self) -> None:
        msg = f"Hi! I am {self.config.assistant_name}. Voice output is working."
        if self.hud:
            self.hud.set_reply(msg)
        self.speech.speak(msg, force=True)

    def reset_context(self) -> None:
        self.brain.reset_context()
        self._respond("Conversation context cleared.")

    def trigger_listen(self) -> None:
        if self.paused.is_set():
            self.paused.clear()
            if self.hud:
                self.hud.set_paused(False)
        self.manual_listen_event.set()

    def enqueue_text_command(self, text: str) -> None:
        self._text_q.put(text)

    def resolve_confirmation(self, approved: bool) -> None:
        self._confirm_result = bool(approved)
        self._confirm_event.set()

    def _confirm_action(self, title: str, detail: str) -> bool:
        """Ask the user via HUD banner AND voice ('yes'/'no')."""
        with self._confirm_lock:
            self._confirm_result = None
            self._confirm_event.clear()

            self._set_state("confirm", title)
            if self.hud:
                self.hud.show_confirmation(title, detail)
            self.speech.play_chime("confirm")
            self.speech.speak(f"{title}. Say yes to approve or no to cancel.")

            def _listen_yes_no() -> None:
                deadline = time.monotonic() + 25.0
                while not self._confirm_event.is_set() and not self.stop_event.is_set() and time.monotonic() < deadline:
                    pcm = self.speech.record_utterance(self._confirm_event, wait_timeout=1.5, max_seconds=4.0)
                    if not pcm:
                        continue
                    heard = self.speech.transcribe(pcm).lower().strip()
                    heard = re.sub(r"[.!?,]+", "", heard)
                    self.logger.info("Confirmation heard: %s", heard)
                    if any(w in heard.split() for w in ("yes", "approve", "confirm", "proceed", "yeah", "yep", "ok", "okay")):
                        self.resolve_confirmation(True)
                        return
                    if any(w in heard.split() for w in ("no", "cancel", "stop", "abort", "nope", "deny")):
                        self.resolve_confirmation(False)
                        return

            vt = threading.Thread(target=_listen_yes_no, daemon=True)
            vt.start()

            self._confirm_event.wait(timeout=30.0)
            approved = bool(self._confirm_result)
            self._confirm_event.set()

            if self.hud:
                self.hud.hide_confirmation()
            self._set_state("thinking")
            self.speech.play_chime("wake" if approved else "cancel")
            return approved

    # ── Command handling ─────────────────────────────────────────────────────
    def handle_command(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        with self._cmd_lock:
            self._last_announced = ""
            self.logger.info("Command: %s", cleaned)
            if self.hud:
                self.hud.set_transcript(cleaned)

            # Dictation mode types everything directly until user says "stop dictation"
            if self.dictation_mode:
                low = re.sub(r"[.!?,]+$", "", cleaned.lower()).strip()
                if low in {"stop dictation", "exit dictation", "end dictation"}:
                    self.dictation_mode = False
                    if self.hud:
                        self.hud.set_dictating(False)
                    self._respond("Dictation mode off.")
                    return
                res = self.inputs.type_text(cleaned + " ")
                if not res.get("ok"):
                    self._respond(res.get("error", "Typing failed."))
                elif self.hud:
                    self.hud.set_action(f"Typed: {cleaned[:40]}")
                self.follow_up_until = time.monotonic() + 20.0
                return

            low_clean = re.sub(r"[.!?,]+$", "", cleaned.lower()).strip()
            if low_clean in {"the", "a", "an", "uh", "um", "er", "ah", "huh", "hmm", "hm"}:
                self.logger.info("Ignoring filler transcript: %s", cleaned)
                return

            self._set_state("thinking", "Working on it...")

            # 1. Instant local fast-path router
            fast_res = self.fast.try_handle(cleaned)
            if fast_res.handled:
                if fast_res.control == "dictation_on":
                    self.dictation_mode = True
                    if self.hud:
                        self.hud.set_dictating(True)
                    self.follow_up_until = time.monotonic() + 60.0
                elif fast_res.control == "dictation_off":
                    self.dictation_mode = False
                    if self.hud:
                        self.hud.set_dictating(False)
                elif fast_res.control == "sleep_mode":
                    self.follow_up_until = 0.0
                elif fast_res.control == "reset_context":
                    self.brain.reset_context()
                elif fast_res.control == "whatsapp_reply_flow":
                    self._run_whatsapp_reply_flow()
                    return
                elif fast_res.control == "exit":
                    self._respond(fast_res.reply, block=True)
                    self.shutdown()
                    return
                if self.hud:
                    self.hud.set_action(f"fast → {fast_res.reply}")
                self._respond(fast_res.reply, block=True)
                if fast_res.control != "sleep_mode":
                    self.follow_up_until = time.monotonic() + self.config.follow_up_seconds
                return

            # 2. Gemini Interactions API brain for natural, multi-step, or visual commands
            self._set_state("thinking", f"{self.config.assistant_name} is thinking...")
            reply = self.brain.process(cleaned)
            self._respond(reply, block=True)
            self.follow_up_until = time.monotonic() + self.config.follow_up_seconds

    def _run_whatsapp_reply_flow(self) -> None:
        """Read the open WhatsApp chat, ask the user what to reply, confirm, then send."""
        self._set_state("thinking", "Checking WhatsApp chat...")
        self._respond("Checking your WhatsApp chat.", block=True)

        open_res = self.whatsapp.focus_or_open()
        if not open_res.get("focused"):
            self._respond(
                "I opened WhatsApp. Please click into the chat you want, then click WhatsApp or say read WhatsApp again.",
                block=True,
            )
            return

        shot = self.system.capture_screen_base64(max_width=1440)
        if not shot:
            self._respond("I couldn't capture your screen to read WhatsApp.", block=True)
            return

        reading = self.brain.read_whatsapp_screen(shot)
        if not reading.get("ok"):
            self._respond(reading.get("error", "I couldn't read WhatsApp right now."), block=True)
            return

        if not reading.get("whatsapp_visible", True):
            self._respond(
                "Please open a WhatsApp chat first, then say check WhatsApp again.",
                block=True,
            )
            return

        sender = reading.get("sender") or "They"
        last_msg = reading.get("last_message") or ""
        input_x = reading.get("input_x")
        input_y = reading.get("input_y")

        if last_msg:
            prompt_speech = f"{sender} says: {last_msg}. What is your reply?"
        else:
            prompt_speech = f"I see your chat with {sender}, but no message text clearly. What would you like to reply?"

        if self.hud:
            self.hud.set_action(f"WhatsApp • {sender}")
        self._respond(prompt_speech, block=True)

        # Listen for the user's reply (voice)
        self._set_state("listening", "Listening for your reply...")
        self.speech.play_chime("wake")
        pcm = self.speech.record_utterance(self.stop_event, wait_timeout=10.0, max_seconds=18.0)
        if not pcm:
            self._respond("I didn't hear a reply, so I didn't send anything.", block=True)
            return

        reply_text = self.speech.transcribe(pcm).strip()
        if not reply_text:
            self._respond("I couldn't catch your reply, so I didn't send anything.", block=True)
            return

        if self.hud:
            self.hud.set_transcript(reply_text)

        low = re.sub(r"[.!?,]+$", "", reply_text.lower()).strip()
        if low in {"cancel", "stop", "never mind", "nevermind", "skip", "no", "nothing", "don't send"}:
            self._respond("Okay, cancelled. No message sent.", block=True)
            return

        # Confirm exact message BEFORE sending (both voice yes/no AND HUD Approve/Cancel buttons!)
        send_res = self.whatsapp.send_reply(
            message=reply_text,
            recipient=sender,
            input_x=input_x,
            input_y=input_y,
        )
        if send_res.get("ok"):
            self._respond(f"Reply sent to {sender}.", block=True)
        else:
            self._respond(send_res.get("error", "Reply cancelled."), block=True)
        self.follow_up_until = time.monotonic() + self.config.follow_up_seconds

    def _respond(self, reply: str, block: bool = False) -> None:
        self.logger.info("%s: %s", self.config.assistant_name, reply)
        if self.hud:
            self.hud.set_reply(reply)
        short = reply if len(reply) <= 34 else reply[:31] + "..."
        self._set_state("speaking", short)
        self.speech.speak(reply, block=block)
        if not block:
            # _on_speaking_change will restore the state when TTS finishes.
            return
        if self.paused.is_set():
            self._set_state("paused")
        elif self.dictation_mode:
            self._set_state("dictating")
        elif time.monotonic() < self.follow_up_until:
            self._set_state("listening", "Listening (follow-up)...")
        else:
            self._set_state("idle")

    # ── Background loops ─────────────────────────────────────────────────────
    def _text_loop(self) -> None:
        co_inited = False
        try:
            import pythoncom  # type: ignore

            pythoncom.CoInitialize()
            co_inited = True
        except Exception:
            pass

        try:
            while not self.stop_event.is_set():
                try:
                    cmd = self._text_q.get(timeout=0.3)
                except queue.Empty:
                    continue
                try:
                    self.handle_command(cmd)
                except Exception as exc:
                    self.logger.error("Quick/text command '%s' failed: %s", cmd, exc, exc_info=True)
                    if self.hud:
                        self.hud.set_action(f"Error: {exc}")
                    self._respond(f"Sorry, that command failed: {exc}")
        finally:
            if co_inited:
                try:
                    import pythoncom  # type: ignore

                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def _voice_loop(self) -> None:
        try:
            self.speech.start_mic()
        except Exception as exc:
            self.logger.error("Could not start microphone: %s", exc)
            self._set_state("error", "No mic found")
            if self.hud:
                self.hud.set_reply(f"Microphone error: {exc}. You can still type commands in the panel.")
            return

        mode_msg = (
            "offline Vosk wake word" if self.speech.has_offline_wake_word else "energy-gated wake word"
        )
        self.logger.info(
            "%s ready (%s; wake words=%s)",
            self.config.assistant_name,
            mode_msg,
            self.config.wake_words,
        )
        self.speech.speak(f"{self.config.assistant_name} is ready. Say {self.config.wake_words[0]} anytime.")

        while not self.stop_event.is_set():
            if self.paused.is_set() or self._confirm_lock.locked() or self._cmd_lock.locked():
                time.sleep(0.15)
                continue

            # Active follow-up / dictation / manual push-to-talk
            if self.manual_listen_event.is_set() or self.dictation_mode or time.monotonic() < self.follow_up_until:
                was_manual = self.manual_listen_event.is_set()
                self.manual_listen_event.clear()
                if was_manual:
                    self.speech.play_chime("wake")
                    self._set_state("listening", "Yes? Listening...")
                else:
                    self._set_state("dictating" if self.dictation_mode else "listening")
                wait = 6.0 if was_manual else max(1.0, min(self.follow_up_until - time.monotonic(), 5.0))
                pcm = self.speech.record_utterance(self.stop_event, wait_timeout=wait)
                if pcm:
                    self._set_state("thinking", "Transcribing...")
                    text = self.speech.transcribe(pcm)
                    if text:
                        self.handle_command(text)
                    else:
                        if was_manual:
                            self._respond("I didn't catch that.")
                elif not self.dictation_mode and time.monotonic() >= self.follow_up_until:
                    self._set_state("idle")
                continue

            # Always-listening wake word mode
            self._set_state("idle")
            trailing = self.speech.listen_for_wake_word(
                self.stop_event, interrupt_event=self.manual_listen_event
            )
            if self.manual_listen_event.is_set():
                continue
            if self.stop_event.is_set() or self.paused.is_set() or trailing is None:
                continue

            self.speech.play_chime("wake")
            if trailing:
                self.handle_command(trailing)
            else:
                self.manual_listen_event.set()

    def _register_hotkey(self) -> None:
        """Register BOTH single-key F9 and Ctrl+Alt+Space globally using native Win32 RegisterHotKey (no admin needed)."""
        import platform

        primary = (self.config.push_to_talk_hotkey or "f9").strip().lower()
        registered_native: set[str] = set()

        if platform.system() == "Windows":
            # Win32 virtual key map for common single keys
            vk_map = {
                "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
                "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
                "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
                "insert": 0x2D, "pause": 0x13, "scroll lock": 0x91,
                "space": 0x20,
            }
            mod_map = {"alt": 0x0001, "ctrl": 0x0002, "control": 0x0002, "shift": 0x0004, "win": 0x0008}
            MOD_NOREPEAT = 0x4000
            WM_HOTKEY = 0x0312

            def _parse_hotkey(spec: str) -> Optional[tuple[int, int]]:
                parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
                if not parts:
                    return None
                mods = MOD_NOREPEAT
                key_part = parts[-1]
                for p in parts[:-1]:
                    if p not in mod_map:
                        return None
                    mods |= mod_map[p]
                vk = vk_map.get(key_part)
                if vk is None and len(key_part) == 1 and key_part.isalnum():
                    vk = ord(key_part.upper())
                if vk is None:
                    return None
                return mods, vk

            targets = [primary]
            if primary != "ctrl+alt+space":
                targets.append("ctrl+alt+space")

            parsed_targets: list[tuple[int, str, int, int]] = []
            for idx, spec in enumerate(targets, start=1):
                parsed = _parse_hotkey(spec)
                if parsed:
                    parsed_targets.append((idx, spec, parsed[0], parsed[1]))

            if parsed_targets:
                ready = threading.Event()

                def _hotkey_pump() -> None:
                    import ctypes
                    from ctypes import wintypes

                    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                    active_ids: list[int] = []
                    for hk_id, spec, mods, vk in parsed_targets:
                        if user32.RegisterHotKey(None, hk_id, mods, vk):
                            active_ids.append(hk_id)
                            registered_native.add(spec)
                            self.logger.info("Registered native Windows hotkey: %s", spec.upper())
                        else:
                            self.logger.warning(
                                "Native Windows hotkey %s is in use by another app; trying fallback hook.",
                                spec.upper(),
                            )
                    ready.set()
                    if not active_ids:
                        return
                    try:
                        msg = wintypes.MSG()
                        while not self.stop_event.is_set():
                            # PeekMessageW keeps shutdown responsive
                            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                                if msg.message == WM_HOTKEY and msg.wParam in active_ids:
                                    self.logger.info("Hotkey triggered (id=%s)", msg.wParam)
                                    self.trigger_listen()
                            else:
                                time.sleep(0.03)
                    finally:
                        for hk_id in active_ids:
                            user32.UnregisterHotKey(None, hk_id)

                threading.Thread(target=_hotkey_pump, daemon=True).start()
                ready.wait(timeout=1.0)

        # Fallback to `keyboard` library for any hotkey not handled natively
        remaining = [spec for spec in dict.fromkeys([primary, "ctrl+alt+space"]) if spec not in registered_native]
        if remaining:
            try:
                import keyboard  # type: ignore

                for spec in remaining:
                    keyboard.add_hotkey(spec, self.trigger_listen)
                    self.logger.info("Registered fallback hotkey: %s", spec.upper())
            except Exception as exc:
                self.logger.warning("Fallback hotkey unavailable (%s).", exc)

    def _get_ui_meta(self) -> dict:
        return {
            "assistant_name": self.config.assistant_name,
            "hotkey": self.config.push_to_talk_hotkey,
            "wake_words": list(self.config.wake_words),
            "gemini_model": self.config.gemini_model,
            "stt_engine": self.config.stt_engine,
            "language": self.config.language,
            "tts_enabled": self.speech.tts_enabled,
            "paused": self.paused.is_set(),
            "dictating": self.dictation_mode,
            "has_api_key": bool(self.config.gemini_api_key),
            "has_vosk": bool(self.config.vosk_model_path),
            "confirm_shell": self.config.confirm_shell_commands,
            "confirm_delete": self.config.confirm_file_deletes,
            "confirm_power": self.config.confirm_power_actions,
        }

    def _handle_ui_toggle(self, target: str) -> None:
        if target == "pause":
            self.toggle_pause()
        elif target == "tts":
            self.toggle_tts()
        elif target == "dictation":
            self.toggle_dictation()
        elif target == "emergency_stop":
            self.dictation_mode = False
            self.follow_up_until = 0.0
            self.paused.set()
            if self.hud:
                self.hud.set_dictating(False)
                self.hud.set_paused(True)
                self.hud.set_action("EMERGENCY STOP — Mic paused & dictation halted.")
            self._set_state("paused", "Emergency stop — mic paused")
            self.speech.speak("Emergency stop. Microphone paused.")

    def _update_settings(self, body: dict) -> dict:
        updates: dict = {}
        if "stt_engine" in body:
            eng = str(body["stt_engine"]).strip().lower()
            if eng in {"google", "auto", "vosk"}:
                self.config.stt_engine = eng
                updates["stt_engine"] = eng
                self.speech.reload_wake_words()
        if "push_to_talk_hotkey" in body:
            hk = str(body["push_to_talk_hotkey"]).strip().lower()
            if hk:
                self.config.push_to_talk_hotkey = hk
                updates["push_to_talk_hotkey"] = hk
        for key, attr in (
            ("confirm_shell_commands", "confirm_shell_commands"),
            ("confirm_file_deletes", "confirm_file_deletes"),
            ("confirm_power_actions", "confirm_power_actions"),
        ):
            if key in body:
                val = bool(body[key])
                setattr(self.config, attr, val)
                updates[key] = val
        if updates:
            save_config_updates(updates)
            if self.hud:
                self.hud.set_action(f"Saved settings: {', '.join(updates.keys())}")
            self._respond("Settings saved.")
        return {"ok": True, "updated": list(updates.keys())}

    def _handle_phone_clipboard(self, text: str, open_url: bool = False) -> dict:
        if open_url:
            res = self.apps.open_url(text)
            if res.get("ok"):
                self._respond(f"Opened link from phone.")
            return res
        res = self.inputs.write_clipboard(text)
        if res.get("ok"):
            if self.hud:
                self.hud.set_action(f"Phone clipboard: {text[:40]}")
            self._respond("Copied text from phone to laptop clipboard.")
        return res

    def _on_ui_focus(self, focused: bool) -> None:
        """Show/keep the top-side quick-access Argon widget on top across apps."""
        if self.mini_pill is None:
            return
        if self.config.top_widget_always_on:
            # Always keep the sleek top-edge widget visible for instant quick access
            self.mini_pill.show()
            return
        if focused:
            self.mini_pill.hide()
        else:
            self.mini_pill.show()

    def open_command_center(self) -> None:
        """Bring the full JARVIS Command Center window back to front."""
        if self.mini_pill is not None and not self.config.top_widget_always_on:
            self.mini_pill.hide()
        res = self.apps.control_window("focus", self.config.assistant_name)
        if not res.get("ok"):
            res = self.apps.control_window("focus", "ai command center")
        if not res.get("ok") and self.ui_server is not None:
            self.ui_server.open_window()

    # ── Lifecycle ────────────────────────────────────────────────────────────
    def start(self) -> None:
        self._register_hotkey()
        threading.Thread(target=self._text_loop, daemon=True).start()
        threading.Thread(target=self._voice_loop, daemon=True).start()

        if self.ui_server is not None:
            url = self.ui_server.start()
            self.ui_server.open_window()
            print(f"{self.config.assistant_name} Command Center running at {url} (Ctrl+C to quit)")
            if self.ui_server.mobile_url:
                print(f"Phone Link (same Wi-Fi): {self.ui_server.mobile_url}")
            if self.mini_pill is not None:
                try:
                    self.mini_pill.run()
                except Exception as exc:
                    self.logger.warning("Floating pop-up unavailable (%s); continuing with web UI only.", exc)
                    try:
                        while not self.stop_event.is_set():
                            time.sleep(0.4)
                    except KeyboardInterrupt:
                        self.shutdown()
            else:
                try:
                    while not self.stop_event.is_set():
                        time.sleep(0.4)
                except KeyboardInterrupt:
                    self.shutdown()
        elif self.mini_pill is not None:
            self.mini_pill.run()
        else:
            print(
                f"{self.config.assistant_name} Voice running (headless). "
                f"Wake words: {self.config.wake_words}. Press Ctrl+C to exit."
            )
            try:
                while not self.stop_event.is_set():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                self.shutdown()

    def shutdown(self) -> None:
        if self.stop_event.is_set():
            return
        self.logger.info("Shutting down %s Voice...", self.config.assistant_name)
        self.stop_event.set()
        self._confirm_event.set()
        self.speech.close()
        if self.ui_server is not None:
            self.ui_server.stop()
        if self.mini_pill is not None:
            self.mini_pill.stop()


def main() -> None:
    config = load_config()
    _setup_logging(config)
    app = AtlasApp(config)
    signal.signal(signal.SIGINT, lambda *_a: app.shutdown())
    app.start()


if __name__ == "__main__":
    main()

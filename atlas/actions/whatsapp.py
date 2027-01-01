"""Hands-free WhatsApp Desktop / WhatsApp Web assistant (read chat → ask reply → confirm → send)."""

from __future__ import annotations

import logging
import platform
import time
import webbrowser
from typing import Dict, Optional

from ..config import AtlasConfig
from ..safety import SafetyGuard
from .apps import AppActions
from .input_ctrl import InputActions
from .system_ctrl import SystemActions

logger = logging.getLogger("atlas.actions.whatsapp")

IS_WINDOWS = platform.system() == "Windows"


class WhatsAppActions:
    """Focuses WhatsApp Desktop or Web, captures the active chat, and sends confirmed replies."""

    def __init__(
        self,
        config: AtlasConfig,
        safety: SafetyGuard,
        apps: AppActions,
        inputs: InputActions,
        system: SystemActions,
    ) -> None:
        self.config = config
        self.safety = safety
        self.apps = apps
        self.inputs = inputs
        self.system = system

    def focus_or_open(self) -> Dict:
        """Focus an existing WhatsApp Desktop/Web window, or launch WhatsApp if not open."""
        win_res = self.apps.control_window("focus", "whatsapp")
        if win_res.get("ok"):
            time.sleep(0.35)
            return {"ok": True, "message": "Focused WhatsApp.", "focused": True}

        # Try WhatsApp Desktop URI first, then fall back to WhatsApp Web
        if IS_WINDOWS:
            try:
                import os

                os.startfile("whatsapp:")  # type: ignore[attr-defined]
                time.sleep(1.5)
                self.apps.control_window("focus", "whatsapp")
                return {"ok": True, "message": "Opening WhatsApp Desktop.", "focused": False}
            except Exception as exc:
                logger.debug("whatsapp: URI unavailable (%s), opening WhatsApp Web.", exc)

        webbrowser.open("https://web.whatsapp.com", new=2)
        return {"ok": True, "message": "Opening WhatsApp Web in your browser.", "focused": False}

    def capture_chat_screenshot(self) -> Optional[Dict[str, str]]:
        """Focus WhatsApp and capture a resized JPEG screenshot for Gemini Vision reading."""
        self.focus_or_open()
        time.sleep(0.35)
        return self.system.capture_screen_base64(max_width=1440)

    def send_reply(
        self,
        message: str,
        recipient: str = "",
        input_x: Optional[int] = None,
        input_y: Optional[int] = None,
    ) -> Dict:
        """Send a WhatsApp reply ONLY after explicit user confirmation."""
        reply_text = (message or "").strip()
        if not reply_text:
            return {"ok": False, "error": "Reply message is empty."}

        target_label = recipient.strip() if recipient else "the open WhatsApp chat"
        approved = self.safety.request_confirmation(
            "Send WhatsApp Reply?",
            f"To: {target_label}\nMessage: {reply_text}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "error": "WhatsApp reply cancelled by user."}

        # Ensure WhatsApp is focused right before clicking & pasting
        self.apps.control_window("focus", "whatsapp")
        time.sleep(0.25)

        info = self.inputs.get_screen_and_mouse_info()
        screen_w = int(info.get("screen_width", 1920)) if info.get("ok") else 1920
        screen_h = int(info.get("screen_height", 1080)) if info.get("ok") else 1080

        if input_x is not None and input_y is not None and 0 < int(input_x) < screen_w and 0 < int(input_y) < screen_h:
            click_x, click_y = int(input_x), int(input_y)
        else:
            # Safe fallback: standard bottom-center coordinates of WhatsApp message box
            click_x, click_y = int(screen_w * 0.62), int(screen_h * 0.92)

        click_res = self.inputs.mouse_click(x=click_x, y=click_y, button="left", clicks=1)
        if not click_res.get("ok"):
            return {"ok": False, "error": f"Could not focus WhatsApp input box: {click_res.get('error')}"}

        time.sleep(0.18)
        type_res = self.inputs.type_text(reply_text, press_enter=True, use_clipboard=True)
        if not type_res.get("ok"):
            return {"ok": False, "error": f"Could not type WhatsApp reply: {type_res.get('error')}"}

        return {"ok": True, "message": f"Sent reply to {target_label}."}

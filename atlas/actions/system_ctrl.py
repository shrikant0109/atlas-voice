"""Windows system controls: volume, brightness, media, power, screenshots, and status."""

from __future__ import annotations

import base64
import ctypes
import datetime
import io
import logging
import platform
import subprocess
from pathlib import Path
from typing import Dict, Optional

from ..config import AtlasConfig
from ..safety import SafetyGuard

logger = logging.getLogger("atlas.actions.system")

IS_WINDOWS = platform.system() == "Windows"


class SystemActions:
    def __init__(self, config: AtlasConfig, safety: SafetyGuard) -> None:
        self.config = config
        self.safety = safety

    # ── Volume ────────────────────────────────────────────────────────────────
    def _get_windows_endpoint_volume(self):
        from ctypes import POINTER, cast

        try:
            import pythoncom  # type: ignore

            pythoncom.CoInitialize()
        except Exception:
            pass

        from comtypes import CLSCTX_ALL  # type: ignore
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # type: ignore

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(interface, POINTER(IAudioEndpointVolume))

    def get_volume(self) -> Dict:
        if IS_WINDOWS:
            try:
                vol = self._get_windows_endpoint_volume()
                level = round(vol.GetMasterVolumeLevelScalar() * 100)
                muted = bool(vol.GetMute())
                return {"ok": True, "volume": level, "muted": muted, "message": f"Volume is {level}%{' (muted)' if muted else ''}."}
            except Exception as exc:
                logger.debug("pycaw get_volume failed: %s", exc)
        return {"ok": False, "error": "Exact volume reading requires Windows + pycaw."}

    def set_volume(self, level: int) -> Dict:
        level = max(0, min(int(level), 100))
        if IS_WINDOWS:
            try:
                vol = self._get_windows_endpoint_volume()
                vol.SetMasterVolumeLevelScalar(level / 100.0, None)
                if level > 0 and vol.GetMute():
                    vol.SetMute(0, None)
                return {"ok": True, "volume": level, "message": f"Volume set to {level}%."}
            except Exception as exc:
                logger.debug("pycaw set_volume failed: %s", exc)
        return {"ok": False, "error": "Setting exact volume requires Windows + pycaw."}

    def change_volume(self, delta: int) -> Dict:
        """Increase or decrease volume by delta percent."""
        if IS_WINDOWS:
            try:
                vol = self._get_windows_endpoint_volume()
                current = round(vol.GetMasterVolumeLevelScalar() * 100)
                target = max(0, min(current + int(delta), 100))
                vol.SetMasterVolumeLevelScalar(target / 100.0, None)
                if target > 0 and vol.GetMute():
                    vol.SetMute(0, None)
                return {"ok": True, "volume": target, "message": f"Volume {'up' if delta > 0 else 'down'} to {target}%."}
            except Exception as exc:
                logger.debug("pycaw unavailable, falling back to media keys: %s", exc)

        try:
            import pyautogui  # type: ignore

            key = "volumeup" if delta > 0 else "volumedown"
            steps = max(1, min(abs(int(delta)) // 2, 15))
            pyautogui.press(key, presses=steps)
            return {"ok": True, "message": f"Adjusted volume {'up' if delta > 0 else 'down'}."}
        except Exception as exc:
            return {"ok": False, "error": f"Volume change failed: {exc}"}

    def set_mute(self, mute: Optional[bool] = None) -> Dict:
        """Mute, unmute, or toggle system audio."""
        if IS_WINDOWS:
            try:
                vol = self._get_windows_endpoint_volume()
                target = (not bool(vol.GetMute())) if mute is None else bool(mute)
                vol.SetMute(1 if target else 0, None)
                return {"ok": True, "muted": target, "message": "Audio muted." if target else "Audio unmuted."}
            except Exception as exc:
                logger.debug("pycaw set_mute failed: %s", exc)
        try:
            import pyautogui  # type: ignore

            pyautogui.press("volumemute")
            return {"ok": True, "message": "Toggled mute."}
        except Exception as exc:
            return {"ok": False, "error": f"Mute failed: {exc}"}

    # ── Brightness ────────────────────────────────────────────────────────────
    def set_brightness(self, level: int) -> Dict:
        level = max(0, min(int(level), 100))
        try:
            import screen_brightness_control as sbc  # type: ignore

            sbc.set_brightness(level)
            return {"ok": True, "brightness": level, "message": f"Brightness set to {level}%."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not change brightness: {exc}"}

    def change_brightness(self, delta: int) -> Dict:
        try:
            import screen_brightness_control as sbc  # type: ignore

            current_list = sbc.get_brightness()
            current = current_list[0] if isinstance(current_list, list) and current_list else int(current_list)
            target = max(0, min(int(current) + int(delta), 100))
            sbc.set_brightness(target)
            return {"ok": True, "brightness": target, "message": f"Brightness set to {target}%."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not adjust brightness: {exc}"}

    # ── Media Keys ────────────────────────────────────────────────────────────
    def media_control(self, action: str) -> Dict:
        act = (action or "").strip().lower()
        mapping = {
            "play": "playpause",
            "pause": "playpause",
            "play_pause": "playpause",
            "toggle": "playpause",
            "next": "nexttrack",
            "previous": "prevtrack",
            "prev": "prevtrack",
            "stop": "stop",
        }
        key = mapping.get(act)
        if not key:
            return {"ok": False, "error": f"Unknown media action '{action}'."}
        try:
            import pyautogui  # type: ignore

            pyautogui.press(key)
            return {"ok": True, "message": f"Media: {act.replace('_', ' ')}."}
        except Exception as exc:
            return {"ok": False, "error": f"Media control failed: {exc}"}

    # ── Power & Session ───────────────────────────────────────────────────────
    def lock_screen(self) -> Dict:
        if not IS_WINDOWS:
            return {"ok": False, "error": "Lock screen requires Windows."}
        try:
            ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
            return {"ok": True, "message": "Laptop locked."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not lock screen: {exc}"}

    def sleep_laptop(self) -> Dict:
        allowed, reason = self.safety.check_power_action("Sleep", "Put your laptop to sleep now.")
        if not allowed:
            return {"ok": False, "cancelled": True, "error": reason}
        if not IS_WINDOWS:
            return {"ok": False, "error": "Sleep requires Windows."}
        try:
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return {"ok": True, "message": "Putting laptop to sleep."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not sleep laptop: {exc}"}

    def shutdown_laptop(self, restart: bool = False) -> Dict:
        label = "Restart" if restart else "Shutdown"
        allowed, reason = self.safety.check_power_action(
            label, f"{label} the laptop in 10 seconds. Unsaved work may be lost."
        )
        if not allowed:
            return {"ok": False, "cancelled": True, "error": reason}
        if not IS_WINDOWS:
            return {"ok": False, "error": f"{label} requires Windows."}
        flag = "/r" if restart else "/s"
        try:
            subprocess.Popen(["shutdown", flag, "/t", "10"])
            return {"ok": True, "message": f"{label} scheduled in 10 seconds. Say 'cancel shutdown' to abort."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not {label.lower()}: {exc}"}

    def cancel_shutdown(self) -> Dict:
        if not IS_WINDOWS:
            return {"ok": False, "error": "Cancel shutdown requires Windows."}
        try:
            subprocess.run(["shutdown", "/a"], capture_output=True, text=True, timeout=5)
            return {"ok": True, "message": "Cancelled pending shutdown or restart."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not cancel shutdown: {exc}"}

    # ── Screenshot & Screen Vision ────────────────────────────────────────────
    def take_screenshot(self, filename: str = "") -> Dict:
        """Save a screenshot into Pictures/AtlasScreenshots."""
        out_dir = Path(self.config.screenshots_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = (filename.strip() if filename else f"atlas_{stamp}.png")
        if not name.lower().endswith(".png"):
            name += ".png"
        out_path = out_dir / name
        try:
            from PIL import ImageGrab  # type: ignore

            img = ImageGrab.grab()
            img.save(out_path)
            return {"ok": True, "path": str(out_path), "message": f"Screenshot saved to {out_path.name}."}
        except Exception as exc:
            return {"ok": False, "error": f"Screenshot failed: {exc}"}

    def capture_screen_base64(self, max_width: int = 1280) -> Optional[Dict[str, str]]:
        """Capture a resized JPEG screenshot encoded as base64 for Gemini vision."""
        try:
            from PIL import ImageGrab  # type: ignore

            img = ImageGrab.grab().convert("RGB")
            orig_w, orig_h = img.size
            if orig_w > max_width:
                ratio = max_width / float(orig_w)
                img = img.resize((max_width, int(orig_h * ratio)))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=72)
            return {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(buf.getvalue()).decode("utf-8"),
                "orig_width": str(orig_w),
                "orig_height": str(orig_h),
            }
        except Exception as exc:
            logger.error("Screen capture failed: %s", exc)
            return None

    # ── Status / Clock ────────────────────────────────────────────────────────
    def get_system_status(self) -> Dict:
        """Return battery, CPU, RAM, and disk usage."""
        info: Dict = {"ok": True, "platform": platform.platform()}
        try:
            import psutil  # type: ignore

            info["cpu_percent"] = psutil.cpu_percent(interval=0.2)
            mem = psutil.virtual_memory()
            info["ram_percent"] = mem.percent
            info["ram_used_gb"] = round(mem.used / (1024**3), 1)
            info["ram_total_gb"] = round(mem.total / (1024**3), 1)
            disk = psutil.disk_usage("C:\\" if IS_WINDOWS else "/")
            info["disk_percent"] = disk.percent
            info["disk_free_gb"] = round(disk.free / (1024**3), 1)
            batt = psutil.sensors_battery()
            if batt is not None:
                info["battery_percent"] = round(batt.percent)
                info["plugged_in"] = bool(batt.power_plugged)
        except Exception as exc:
            info["note"] = f"Partial status ({exc})"
        return info

    def get_time_and_date(self) -> Dict:
        now = datetime.datetime.now()
        return {
            "ok": True,
            "time": now.strftime("%I:%M %p").lstrip("0"),
            "date": now.strftime("%A, %B %d, %Y"),
            "message": f"It's {now.strftime('%I:%M %p').lstrip('0')} on {now.strftime('%A, %B %d')}.",
        }

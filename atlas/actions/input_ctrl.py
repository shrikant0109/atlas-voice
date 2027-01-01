"""Mouse, keyboard, dictation, and clipboard automation using PyAutoGUI."""

from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

logger = logging.getLogger("atlas.actions.input")

# Friendly spoken names -> PyAutoGUI key names
KEY_ALIASES: Dict[str, str] = {
    "control": "ctrl",
    "cmd": "win",
    "windows": "win",
    "super": "win",
    "return": "enter",
    "esc": "escape",
    "del": "delete",
    "bs": "backspace",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "spacebar": "space",
    "plus": "add",
    "minus": "subtract",
}


def _normalize_key(key: str) -> str:
    k = (key or "").strip().lower()
    return KEY_ALIASES.get(k, k)


def _get_pyautogui():
    import pyautogui  # type: ignore

    # Safety failsafe: moving mouse to top-left corner immediately aborts automation.
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.04
    return pyautogui


class InputActions:
    def type_text(self, text: str, press_enter: bool = False, use_clipboard: bool = True) -> Dict:
        """Type text at the active cursor. Uses clipboard paste for Unicode/speed when available."""
        if not text:
            return {"ok": False, "error": "No text provided to type."}
        try:
            pag = _get_pyautogui()
            if use_clipboard and any(ord(ch) > 127 for ch in text) or (use_clipboard and len(text) > 40):
                try:
                    import pyperclip  # type: ignore

                    previous = None
                    try:
                        previous = pyperclip.paste()
                    except Exception:
                        previous = None
                    pyperclip.copy(text)
                    time.sleep(0.05)
                    pag.hotkey("ctrl", "v")
                    time.sleep(0.08)
                    if previous is not None:
                        try:
                            pyperclip.copy(previous)
                        except Exception:
                            pass
                except ImportError:
                    pag.write(text, interval=0.01)
            else:
                pag.write(text, interval=0.012)

            if press_enter:
                pag.press("enter")
            return {"ok": True, "message": f"Typed {len(text)} character(s)."}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to type text: {exc}"}

    def press_key(self, key: str, presses: int = 1) -> Dict:
        """Press a single keyboard key one or more times."""
        k = _normalize_key(key)
        if not k:
            return {"ok": False, "error": "No key provided."}
        presses = max(1, min(int(presses or 1), 20))
        try:
            pag = _get_pyautogui()
            pag.press(k, presses=presses, interval=0.05)
            return {"ok": True, "message": f"Pressed {k}" + (f" x{presses}" if presses > 1 else "") + "."}
        except Exception as exc:
            return {"ok": False, "error": f"Failed pressing '{k}': {exc}"}

    def press_hotkey(self, keys: List[str] | str) -> Dict:
        """Press a keyboard shortcut such as ['ctrl', 'c'] or 'ctrl+shift+s'."""
        if isinstance(keys, str):
            parts = [_normalize_key(p) for p in keys.replace("-", "+").split("+") if p.strip()]
        else:
            parts = [_normalize_key(str(p)) for p in keys if str(p).strip()]

        if not parts:
            return {"ok": False, "error": "No keys provided for hotkey."}
        try:
            pag = _get_pyautogui()
            pag.hotkey(*parts)
            return {"ok": True, "message": f"Pressed shortcut {'+'.join(parts)}."}
        except Exception as exc:
            return {"ok": False, "error": f"Failed shortcut {'+'.join(parts)}: {exc}"}

    def mouse_click(
        self,
        x: Optional[int] = None,
        y: Optional[int] = None,
        button: str = "left",
        clicks: int = 1,
    ) -> Dict:
        """Click at screen coordinates (or current mouse position if omitted)."""
        btn = (button or "left").strip().lower()
        if btn not in {"left", "right", "middle"}:
            return {"ok": False, "error": f"Invalid mouse button '{button}'."}
        clicks = max(1, min(int(clicks or 1), 3))
        try:
            pag = _get_pyautogui()
            if x is not None and y is not None:
                pag.click(x=int(x), y=int(y), button=btn, clicks=clicks, duration=0.18)
                return {"ok": True, "message": f"{btn.title()} clicked at ({int(x)}, {int(y)})."}
            pag.click(button=btn, clicks=clicks)
            return {"ok": True, "message": f"{btn.title()} clicked at current position."}
        except Exception as exc:
            return {"ok": False, "error": f"Mouse click failed: {exc}"}

    def mouse_move(self, x: int, y: int, duration: float = 0.25) -> Dict:
        """Move the mouse cursor to (x, y)."""
        try:
            pag = _get_pyautogui()
            pag.moveTo(int(x), int(y), duration=max(0.0, min(float(duration), 2.0)))
            return {"ok": True, "message": f"Moved cursor to ({int(x)}, {int(y)})."}
        except Exception as exc:
            return {"ok": False, "error": f"Mouse move failed: {exc}"}

    def mouse_drag(self, to_x: int, to_y: int, button: str = "left", duration: float = 0.4) -> Dict:
        """Drag from the current cursor position to (to_x, to_y)."""
        try:
            pag = _get_pyautogui()
            pag.dragTo(int(to_x), int(to_y), duration=max(0.1, min(float(duration), 3.0)), button=button)
            return {"ok": True, "message": f"Dragged to ({int(to_x)}, {int(to_y)})."}
        except Exception as exc:
            return {"ok": False, "error": f"Mouse drag failed: {exc}"}

    def scroll(self, direction: str = "down", amount: int = 500) -> Dict:
        """Scroll up, down, left, or right."""
        d = (direction or "down").strip().lower()
        amt = max(50, min(abs(int(amount or 500)), 5000))
        try:
            pag = _get_pyautogui()
            if d == "up":
                pag.scroll(amt)
            elif d == "down":
                pag.scroll(-amt)
            elif d == "left":
                pag.hscroll(-amt)
            elif d == "right":
                pag.hscroll(amt)
            else:
                return {"ok": False, "error": f"Unknown scroll direction '{direction}'."}
            return {"ok": True, "message": f"Scrolled {d}."}
        except Exception as exc:
            return {"ok": False, "error": f"Scroll failed: {exc}"}

    def get_screen_and_mouse_info(self) -> Dict:
        """Return screen resolution and current cursor coordinates."""
        try:
            pag = _get_pyautogui()
            size = pag.size()
            pos = pag.position()
            return {
                "ok": True,
                "screen_width": int(size.width),
                "screen_height": int(size.height),
                "mouse_x": int(pos.x),
                "mouse_y": int(pos.y),
            }
        except Exception as exc:
            return {"ok": False, "error": f"Could not get screen info: {exc}"}

    def read_clipboard(self) -> Dict:
        try:
            import pyperclip  # type: ignore

            content = pyperclip.paste()
            if len(content) > 4000:
                content = content[:4000] + "\n...[truncated]"
            return {"ok": True, "content": content}
        except Exception as exc:
            return {"ok": False, "error": f"Could not read clipboard: {exc}"}

    def write_clipboard(self, text: str) -> Dict:
        try:
            import pyperclip  # type: ignore

            pyperclip.copy(text or "")
            return {"ok": True, "message": "Copied text to clipboard."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not write clipboard: {exc}"}

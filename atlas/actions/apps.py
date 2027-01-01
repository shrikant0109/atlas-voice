"""Application launching, window management, and browser control for Windows."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import urllib.parse
import webbrowser
from typing import Dict, List, Optional

from ..config import AtlasConfig
from ..safety import SafetyGuard

logger = logging.getLogger("atlas.actions.apps")

IS_WINDOWS = platform.system() == "Windows"


class AppActions:
    def __init__(self, config: AtlasConfig, safety: SafetyGuard) -> None:
        self.config = config
        self.safety = safety

    def open_app(self, app_name: str) -> Dict:
        """Open a desktop application, Windows Settings page, or alias."""
        raw = (app_name or "").strip()
        if not raw:
            return {"ok": False, "error": "No application name provided."}

        target = self.config.app_aliases.get(raw.lower(), raw)
        logger.info("Opening app: %s -> %s", raw, target)

        if not IS_WINDOWS:
            return {"ok": False, "error": f"App launching '{target}' requires Windows."}

        try:
            # Handle Windows URI schemes (ms-settings:, whatsapp:, outlookmail:, etc.)
            if target.endswith(":") or "://" in target:
                os.startfile(target)  # type: ignore[attr-defined]
                return {"ok": True, "message": f"Opened {raw}."}

            # Try exact executable on PATH or known path
            exe_path = shutil.which(target) or (target if os.path.exists(target) else None)
            if exe_path:
                subprocess.Popen([exe_path], shell=False)
                return {"ok": True, "message": f"Opened {raw}."}

            # Use Windows shell 'start' to resolve App Paths & Start Menu apps
            subprocess.Popen(f'start "" "{target}"', shell=True)
            return {"ok": True, "message": f"Opening {raw}."}
        except Exception as exc:
            # Last resort: launch via Start Menu search with PowerShell Start-Process
            try:
                safe_target = target.replace('"', "")
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", f'Start-Process "{safe_target}"'],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return {"ok": True, "message": f"Opening {raw}."}
            except Exception as inner:
                logger.error("Failed opening %s: %s / %s", raw, exc, inner)
                return {"ok": False, "error": f"Could not open '{raw}': {exc}"}

    def close_app(self, app_name: str, force: bool = False) -> Dict:
        """Close an application by process/window name."""
        name = (app_name or "").strip()
        if not name:
            return {"ok": False, "error": "No application name provided."}

        allowed, reason = self.safety.check_close_app(name, force=force)
        if not allowed:
            return {"ok": False, "cancelled": True, "error": reason}

        target = self.config.app_aliases.get(name.lower(), name).lower()
        target = target.rstrip(":")
        exe_guess = target if target.endswith(".exe") else f"{target}.exe"

        if not IS_WINDOWS:
            return {"ok": False, "error": "Closing Windows apps requires Windows."}

        # Prefer graceful close via matching window titles first if not forced
        if not force:
            closed_windows = self._close_matching_windows(name)
            if closed_windows > 0:
                return {"ok": True, "message": f"Closed {closed_windows} window(s) for {name}."}

        # Fall back to taskkill
        args = ["taskkill", "/IM", exe_guess]
        if force:
            args.append("/F")
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=8)
            if proc.returncode == 0:
                return {"ok": True, "message": f"Closed {name}."}
            return {
                "ok": False,
                "error": (proc.stderr or proc.stdout or f"Could not find running app '{name}'.").strip(),
            }
        except Exception as exc:
            return {"ok": False, "error": f"Failed closing {name}: {exc}"}

    def _close_matching_windows(self, title_query: str) -> int:
        try:
            import pygetwindow as gw  # type: ignore

            q = title_query.lower()
            count = 0
            for win in gw.getAllWindows():
                if win.title and q in win.title.lower():
                    win.close()
                    count += 1
            return count
        except Exception:
            return 0

    def list_windows(self) -> Dict:
        """List currently open desktop windows."""
        try:
            import pygetwindow as gw  # type: ignore

            titles: List[str] = []
            for win in gw.getAllWindows():
                t = (win.title or "").strip()
                if t and win.visible:
                    titles.append(t)
            # Deduplicate preserving order
            unique = list(dict.fromkeys(titles))
            return {"ok": True, "windows": unique[:30], "count": len(unique)}
        except ImportError:
            return {"ok": False, "error": "pygetwindow is not installed."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not list windows: {exc}"}

    def control_window(self, action: str, title_query: str = "") -> Dict:
        """Focus, minimize, maximize, restore, close, or snap a window."""
        act = (action or "").strip().lower()
        try:
            import pyautogui  # type: ignore
            import pygetwindow as gw  # type: ignore
        except ImportError as exc:
            return {"ok": False, "error": f"Missing GUI dependency: {exc}"}

        if act == "show_desktop":
            pyautogui.hotkey("win", "d")
            return {"ok": True, "message": "Showing desktop."}

        if act == "switch_next":
            pyautogui.hotkey("alt", "tab")
            return {"ok": True, "message": "Switched to next window."}

        win = self._find_window(gw, title_query)
        if win is None:
            return {
                "ok": False,
                "error": f"No open window matched '{title_query}'." if title_query else "No active window found.",
            }

        try:
            if act in {"focus", "switch", "activate"}:
                if win.isMinimized:
                    win.restore()
                win.activate()
                return {"ok": True, "message": f"Switched to {win.title}."}
            if act == "minimize":
                win.minimize()
                return {"ok": True, "message": f"Minimized {win.title}."}
            if act == "maximize":
                win.maximize()
                return {"ok": True, "message": f"Maximized {win.title}."}
            if act == "restore":
                win.restore()
                return {"ok": True, "message": f"Restored {win.title}."}
            if act == "close":
                win.close()
                return {"ok": True, "message": f"Closed {win.title}."}
            if act in {"snap_left", "left"}:
                win.activate()
                pyautogui.hotkey("win", "left")
                return {"ok": True, "message": f"Snapped {win.title} left."}
            if act in {"snap_right", "right"}:
                win.activate()
                pyautogui.hotkey("win", "right")
                return {"ok": True, "message": f"Snapped {win.title} right."}
            return {"ok": False, "error": f"Unknown window action '{action}'."}
        except Exception as exc:
            return {"ok": False, "error": f"Window action failed: {exc}"}

    @staticmethod
    def _find_window(gw, title_query: str):
        q = (title_query or "").strip().lower()
        if not q:
            return gw.getActiveWindow()
        matches = [w for w in gw.getAllWindows() if w.title and q in w.title.lower()]
        if matches:
            return matches[0]
        return None

    def open_url(self, url: str) -> Dict:
        """Open a URL in the default browser."""
        target = (url or "").strip()
        if not target:
            return {"ok": False, "error": "No URL provided."}
        if not target.startswith(("http://", "https://")):
            target = "https://" + target
        try:
            webbrowser.open(target, new=2)
            return {"ok": True, "message": f"Opened {target}."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not open URL: {exc}"}

    def web_search(self, query: str, engine: str = "google") -> Dict:
        """Search Google, YouTube, GitHub, Wikipedia, or Bing in the browser."""
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "Empty search query."}
        encoded = urllib.parse.quote_plus(q)
        eng = (engine or "google").strip().lower()
        urls = {
            "google": f"https://www.google.com/search?q={encoded}",
            "youtube": f"https://www.youtube.com/results?search_query={encoded}",
            "github": f"https://github.com/search?q={encoded}",
            "wikipedia": f"https://en.wikipedia.org/wiki/Special:Search?search={encoded}",
            "bing": f"https://www.bing.com/search?q={encoded}",
            "maps": f"https://www.google.com/maps/search/{encoded}",
        }
        url = urls.get(eng, urls["google"])
        try:
            webbrowser.open(url, new=2)
            return {"ok": True, "message": f"Searching {eng.title()} for '{q}'.", "url": url}
        except Exception as exc:
            return {"ok": False, "error": f"Search failed: {exc}"}

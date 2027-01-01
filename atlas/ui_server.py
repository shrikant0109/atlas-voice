"""Lightweight stdlib HTTP + JSON API bridge powering the live JARVIS-style Argon Command Center UI."""

from __future__ import annotations

import base64
import collections
import datetime
import json
import logging
import os
import platform
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

logger = logging.getLogger("atlas.ui_server")

WEB_DIR = Path(__file__).resolve().parent / "web"


def get_lan_ip() -> str:
    """Return the laptop's local Wi-Fi/LAN IPv4 address without sending network traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


class SystemTelemetry:
    """Collects live laptop CPU, RAM, disk, battery, uptime, and network throughput via psutil."""

    def __init__(self) -> None:
        self._last_net_bytes: Optional[int] = None
        self._last_net_ts: float = 0.0
        self._last_mbps: float = 0.0
        self._cached: Dict[str, Any] = {}
        self._cached_at: float = 0.0
        self._lock = threading.Lock()

    def snapshot(self) -> Dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if now - self._cached_at < 1.2 and self._cached:
                return dict(self._cached)

            data: Dict[str, Any] = {
                "cpu": 0,
                "memory": 0,
                "disk": 0,
                "network_mbps": 0.0,
                "battery": 100,
                "plugged_in": True,
                "has_battery": False,
                "uptime": "—",
                "health": 98,
                "hostname": socket.gethostname(),
            }
            try:
                import psutil  # type: ignore

                cpu = int(round(psutil.cpu_percent(interval=None)))
                mem = psutil.virtual_memory()
                mem_pct = int(round(mem.percent))
                disk_root = "C:\\" if platform.system() == "Windows" else "/"
                disk_pct = int(round(psutil.disk_usage(disk_root).percent))

                net = psutil.net_io_counters()
                total_bytes = int(net.bytes_sent + net.bytes_recv)
                if self._last_net_bytes is not None and now > self._last_net_ts:
                    dt = now - self._last_net_ts
                    delta = max(0, total_bytes - self._last_net_bytes)
                    self._last_mbps = round((delta * 8) / (dt * 1_000_000), 2)
                self._last_net_bytes = total_bytes
                self._last_net_ts = now

                boot_sec = max(0, int(time.time() - psutil.boot_time()))
                days, rem = divmod(boot_sec, 86400)
                hours, rem = divmod(rem, 3600)
                mins, _ = divmod(rem, 60)
                if days > 0:
                    uptime_str = f"{days}d {hours}h"
                elif hours > 0:
                    uptime_str = f"{hours}h {mins}m"
                else:
                    uptime_str = f"{mins}m"

                batt = psutil.sensors_battery()
                has_batt = batt is not None
                batt_pct = int(round(batt.percent)) if batt is not None else 100
                plugged = bool(batt.power_plugged) if batt is not None else True

                # Practical health score weighted by headroom
                penalty = (cpu * 0.25) + (mem_pct * 0.35) + (disk_pct * 0.20)
                if has_batt and not plugged and batt_pct < 20:
                    penalty += 15
                health = max(25, min(100, int(round(100 - max(0.0, penalty - 25.0) * 0.7))))

                data.update(
                    {
                        "cpu": cpu,
                        "memory": mem_pct,
                        "memory_used_gb": round(mem.used / (1024**3), 1),
                        "memory_total_gb": round(mem.total / (1024**3), 1),
                        "disk": disk_pct,
                        "network_mbps": self._last_mbps,
                        "battery": batt_pct,
                        "plugged_in": plugged,
                        "has_battery": has_batt,
                        "uptime": uptime_str,
                        "health": health,
                    }
                )
            except Exception as exc:
                logger.debug("Telemetry snapshot partial: %s", exc)

            self._cached = data
            self._cached_at = now
            return dict(data)


class ArgonUIServer:
    """In-process localhost API & static UI server for the JARVIS-style Command Center."""

    def __init__(
        self,
        get_meta: Callable[[], Dict[str, Any]],
        on_listen: Callable[[], None],
        on_command: Callable[[str], None],
        on_confirm: Callable[[bool], None],
        on_toggle: Callable[[str], None],
        on_test_voice: Callable[[], None],
        on_reset_context: Callable[[], None],
        on_rename: Callable[[str], Dict[str, Any]],
        on_update_settings: Callable[[Dict[str, Any]], Dict[str, Any]],
        on_quit: Callable[[], None],
        on_ui_focus: Optional[Callable[[bool], None]] = None,
        on_clipboard: Optional[Callable[[str, bool], Dict[str, Any]]] = None,
        on_get_screen: Optional[Callable[[], Optional[Dict[str, str]]]] = None,
        enable_phone_link: bool = True,
        port: int = 0,
    ) -> None:
        self._get_meta = get_meta
        self._on_listen = on_listen
        self._on_command = on_command
        self._on_confirm = on_confirm
        self._on_toggle = on_toggle
        self._on_test_voice = on_test_voice
        self._on_reset_context = on_reset_context
        self._on_rename = on_rename
        self._on_update_settings = on_update_settings
        self._on_quit = on_quit
        self._on_ui_focus = on_ui_focus
        self._on_clipboard = on_clipboard
        self._on_get_screen = on_get_screen
        self._enable_phone_link = enable_phone_link

        self._lock = threading.Lock()
        self._state = "idle"
        self._label = "Ready"
        self._mic_level = 0.0
        self._messages: Deque[Dict[str, str]] = collections.deque(maxlen=60)
        self._actions: Deque[Dict[str, str]] = collections.deque(maxlen=30)
        self._confirm: Optional[Dict[str, str]] = None
        self._telemetry = SystemTelemetry()

        self._pairing_pin = f"{secrets.randbelow(900000) + 100000}"
        self._lan_ip = get_lan_ip()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: int = port
        self.url: str = ""
        self.mobile_url: str = ""

    def rotate_pin(self) -> str:
        with self._lock:
            self._pairing_pin = f"{secrets.randbelow(900000) + 100000}"
            self.mobile_url = f"http://{self._lan_ip}:{self.port}/mobile?pin={self._pairing_pin}"
            return self._pairing_pin

    # ── Thread-safe state updaters (matching AtlasHUD interface) ────────────
    def set_state(self, state: str, label: str = "") -> None:
        with self._lock:
            self._state = state
            if label:
                self._label = label
            else:
                self._label = state.title()

    def set_assistant_name(self, name: str) -> None:
        self.set_action(f"Renamed assistant to {name}")

    def set_transcript(self, text: str) -> None:
        self._push_message("user", text)

    def set_reply(self, text: str) -> None:
        self._push_message("assistant", text)

    def set_action(self, text: str) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._actions.appendleft({"time": stamp, "text": str(text)})

    def _push_message(self, role: str, text: str) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M")
        with self._lock:
            self._messages.append({"role": role, "text": str(text), "time": stamp})

    def set_mic_level(self, level: float) -> None:
        with self._lock:
            self._mic_level = max(0.0, min(1.0, float(level)))

    def show_confirmation(self, title: str, detail: str) -> None:
        with self._lock:
            self._confirm = {"title": str(title), "detail": str(detail)}

    def hide_confirmation(self) -> None:
        with self._lock:
            self._confirm = None

    def set_tts_enabled(self, _enabled: bool) -> None:
        pass  # Read directly from get_meta()

    def set_paused(self, _paused: bool) -> None:
        pass  # Read directly from get_meta()

    def set_dictating(self, _active: bool) -> None:
        pass  # Read directly from get_meta()

    def clear_chat(self) -> None:
        with self._lock:
            self._messages.clear()
            self._actions.clear()

    def get_snapshot(self, include_pin: bool = False) -> Dict[str, Any]:
        with self._lock:
            base = {
                "state": self._state,
                "label": self._label,
                "mic_level": round(self._mic_level, 3),
                "messages": list(self._messages),
                "actions": list(self._actions),
                "confirm": dict(self._confirm) if self._confirm else None,
            }
            phone_info: Dict[str, Any] = {
                "enabled": self._enable_phone_link,
                "lan_ip": self._lan_ip,
                "port": self.port,
            }
            if include_pin:
                phone_info["pin"] = self._pairing_pin
                phone_info["url"] = self.mobile_url
        meta = self._get_meta()
        base.update(meta)
        base["phone_link"] = phone_info
        base["system"] = self._telemetry.snapshot()
        return base

    # ── Server lifecycle ────────────────────────────────────────────────────
    def start(self) -> str:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _is_local(self) -> bool:
                ip = (self.client_address[0] if self.client_address else "")
                return ip in {"127.0.0.1", "::1", "localhost"}

            def _is_authorized(self) -> bool:
                if self._is_local():
                    return True
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                pin = (self.headers.get("X-Argon-Pin") or (qs.get("pin") or [""])[0]).strip()
                with parent._lock:
                    expected = parent._pairing_pin
                return bool(pin) and secrets.compare_digest(pin, expected)

            def _send_json(self, payload: Dict[str, Any], code: int = 200) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_html(self, filename: str) -> None:
                target = WEB_DIR / filename
                if not target.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "UI file not found")
                    return
                raw = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(min(length, 65536))
                try:
                    val = json.loads(raw.decode("utf-8"))
                    return val if isinstance(val, dict) else {}
                except Exception:
                    return {}

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                    return
                if path in {"/mobile", "/mobile.html"}:
                    self._send_html("mobile.html")
                    return
                if path == "/api/state":
                    if not self._is_authorized():
                        self._send_json({"ok": False, "error": "Pairing PIN required"}, 401)
                        return
                    self._send_json(parent.get_snapshot(include_pin=self._is_local()))
                    return
                if path == "/api/screen.jpg":
                    if not self._is_authorized():
                        self._send_json({"ok": False, "error": "Pairing PIN required"}, 401)
                        return
                    if parent._on_get_screen is None:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    shot = parent._on_get_screen()
                    if not shot or not shot.get("data"):
                        self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "Screen capture failed")
                        return
                    jpg = base64.b64decode(shot["data"])
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(jpg)))
                    self.end_headers()
                    self.wfile.write(jpg)
                    return
                if path in {"/", "/index.html"}:
                    if not self._is_local():
                        # Phone/LAN visitors go straight to the mobile remote app!
                        self._send_html("mobile.html")
                        return
                    self._send_html("index.html")
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                if not self._is_authorized():
                    self._send_json({"ok": False, "error": "Pairing PIN required"}, 401)
                    return
                body = self._read_json()

                if path == "/api/listen":
                    threading.Thread(target=parent._on_listen, daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/command":
                    text = str(body.get("text") or "").strip()
                    if not text:
                        self._send_json({"ok": False, "error": "Empty command"}, 400)
                        return
                    src = "Phone" if not self._is_local() else "UI"
                    parent.set_action(f"{src}: {text}")
                    threading.Thread(target=parent._on_command, args=(text,), daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/clipboard":
                    text = str(body.get("text") or "").strip()
                    open_url = bool(body.get("open_url"))
                    if not text:
                        self._send_json({"ok": False, "error": "Empty text"}, 400)
                        return
                    if parent._on_clipboard is not None:
                        res = parent._on_clipboard(text, open_url)
                        self._send_json(res, 200 if res.get("ok") else 400)
                    else:
                        self._send_json({"ok": False, "error": "Clipboard handler unavailable"}, 501)
                    return
                if path == "/api/confirm":
                    approved = bool(body.get("approved"))
                    threading.Thread(target=parent._on_confirm, args=(approved,), daemon=True).start()
                    self._send_json({"ok": True, "approved": approved})
                    return
                if path == "/api/toggle":
                    target = str(body.get("target") or "").strip()
                    threading.Thread(target=parent._on_toggle, args=(target,), daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/test_voice":
                    threading.Thread(target=parent._on_test_voice, daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/clear_chat":
                    parent.clear_chat()
                    self._send_json({"ok": True})
                    return
                if path == "/api/reset_context":
                    threading.Thread(target=parent._on_reset_context, daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/new_pin":
                    if not self._is_local():
                        self._send_json({"ok": False, "error": "Local only"}, 403)
                        return
                    pin = parent.rotate_pin()
                    self._send_json({"ok": True, "pin": pin, "url": parent.mobile_url})
                    return
                if path == "/api/rename":
                    if not self._is_local():
                        self._send_json({"ok": False, "error": "Local only"}, 403)
                        return
                    res = parent._on_rename(str(body.get("name") or ""))
                    self._send_json(res, 200 if res.get("ok") else 400)
                    return
                if path == "/api/settings":
                    if not self._is_local():
                        self._send_json({"ok": False, "error": "Local only"}, 403)
                        return
                    res = parent._on_update_settings(body)
                    self._send_json(res, 200 if res.get("ok") else 400)
                    return
                if path == "/api/ui_focus":
                    focused = bool(body.get("focused"))
                    if parent._on_ui_focus is not None:
                        threading.Thread(target=parent._on_ui_focus, args=(focused,), daemon=True).start()
                    self._send_json({"ok": True, "focused": focused})
                    return
                if path == "/api/popout":
                    if parent._on_ui_focus is not None:
                        threading.Thread(target=parent._on_ui_focus, args=(False,), daemon=True).start()
                    self._send_json({"ok": True})
                    return
                if path == "/api/quit":
                    if not self._is_local():
                        self._send_json({"ok": False, "error": "Local only"}, 403)
                        return
                    self._send_json({"ok": True})
                    threading.Thread(target=parent._on_quit, daemon=True).start()
                    return

                self.send_error(HTTPStatus.NOT_FOUND)

        bind_host = "0.0.0.0" if self._enable_phone_link else "127.0.0.1"
        self._server = ThreadingHTTPServer((bind_host, self.port), Handler)
        self.port = int(self._server.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self.mobile_url = f"http://{self._lan_ip}:{self.port}/mobile?pin={self._pairing_pin}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        logger.info("Argon JARVIS Command Center running at %s", self.url)
        if self._enable_phone_link:
            logger.info("Phone Link ready (same Wi-Fi): %s  (PIN: %s)", self.mobile_url, self._pairing_pin)
        return self.url

    def open_window(self) -> None:
        """Open the Command Center in a sleek frameless Edge/Chrome app window on Windows."""
        if not self.url:
            return
        if platform.system() == "Windows":
            candidates: List[str] = []
            for env_key in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
                base = os.environ.get(env_key, "")
                if not base:
                    continue
                candidates.append(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
                candidates.append(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
            for cmd in ("msedge", "chrome"):
                found = shutil.which(cmd)
                if found:
                    candidates.append(found)

            for exe in candidates:
                if exe and os.path.exists(exe):
                    try:
                        subprocess.Popen(
                            [exe, f"--app={self.url}", "--window-size=1380,820"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        return
                    except Exception as exc:
                        logger.debug("Could not launch %s app mode: %s", exe, exc)
        try:
            webbrowser.open(self.url, new=2)
        except Exception as exc:
            logger.warning("Could not open browser for HUD (%s). Visit %s manually.", exc, self.url)

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

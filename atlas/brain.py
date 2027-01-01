"""Gemini Interactions API brain with full laptop tool-calling & screen vision."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from .actions.apps import AppActions
from .actions.files_shell import FileAndShellActions
from .actions.input_ctrl import InputActions
from .actions.system_ctrl import SystemActions
from .config import AtlasConfig

logger = logging.getLogger("atlas.brain")

SYSTEM_INSTRUCTION = """You are Atlas, a fast, reliable voice-controlled desktop assistant running directly on the user's Windows 10/11 laptop.
You have FULL laptop access through your tools: launching/closing apps, managing windows, searching/browsing the web, controlling mouse & keyboard, adjusting volume/brightness/media/power, inspecting the screen visually, managing files, and running PowerShell/CMD commands.

Guidelines:
- Execute the user's request directly using the most appropriate tool(s). Chain multiple tools when needed.
- Keep spoken replies concise, natural, and crisp (1–2 short sentences unless the user asks for detail). Do not read raw JSON, long file paths, or markdown syntax aloud.
- For visual questions ("what's on my screen?", "where is the button?", "read that error"), call `look_at_screen` first.
- If you want to click a visible UI element, first call `look_at_screen` and `get_screen_info` to determine coordinates carefully, then click.
- Never claim an action succeeded if a tool returned `ok: false` or `cancelled: true` — briefly tell the user what happened.
- Dangerous actions (delete, shutdown, restart, sleep, risky shell commands) are automatically gated by Atlas's safety confirmation; simply call the tool and respect its result if cancelled.
"""


def build_tool_declarations() -> List[Dict[str, Any]]:
    """Return Interactions API function tool schemas for every laptop capability."""
    return [
        # ── Apps, Windows & Browser ──────────────────────────────────────────
        {
            "type": "function",
            "name": "open_app",
            "description": "Open a Windows application, alias, or Windows Settings URI (e.g. chrome, notepad, vs code, terminal, settings, spotify).",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "Name or executable of the app to open."}},
                "required": ["app_name"],
            },
        },
        {
            "type": "function",
            "name": "close_app",
            "description": "Close a running Windows application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Name of the app or process to close."},
                    "force": {"type": "boolean", "description": "Force kill the process if true."},
                },
                "required": ["app_name"],
            },
        },
        {
            "type": "function",
            "name": "list_windows",
            "description": "List titles of currently open visible desktop windows.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "control_window",
            "description": "Control a window: focus, minimize, maximize, restore, close, snap_left, snap_right, show_desktop, or switch_next.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "focus",
                            "minimize",
                            "maximize",
                            "restore",
                            "close",
                            "snap_left",
                            "snap_right",
                            "show_desktop",
                            "switch_next",
                        ],
                    },
                    "title_query": {"type": "string", "description": "Substring of the target window title. Omit for active window."},
                },
                "required": ["action"],
            },
        },
        {
            "type": "function",
            "name": "open_url",
            "description": "Open a specific website URL in the default browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
        {
            "type": "function",
            "name": "web_search",
            "description": "Search Google, YouTube, GitHub, Wikipedia, Bing, or Maps in the browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "engine": {"type": "string", "enum": ["google", "youtube", "github", "wikipedia", "bing", "maps"]},
                },
                "required": ["query"],
            },
        },
        # ── Mouse, Keyboard & Clipboard ──────────────────────────────────────
        {
            "type": "function",
            "name": "type_text",
            "description": "Type text at the active cursor position.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean", "description": "Press Enter after typing."},
                },
                "required": ["text"],
            },
        },
        {
            "type": "function",
            "name": "press_key",
            "description": "Press a single keyboard key (enter, escape, tab, backspace, up, down, left, right, f5, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "presses": {"type": "integer", "description": "How many times to press the key (1-20)."},
                },
                "required": ["key"],
            },
        },
        {
            "type": "function",
            "name": "press_hotkey",
            "description": "Press a keyboard shortcut combination (e.g. ['ctrl', 'c'], ['alt', 'f4'], ['win', 'e']).",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "array", "items": {"type": "string"}}},
                "required": ["keys"],
            },
        },
        {
            "type": "function",
            "name": "mouse_click",
            "description": "Click the mouse at (x, y) screen coordinates, or at the current position if omitted.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "clicks": {"type": "integer", "description": "1 for single click, 2 for double click."},
                },
            },
        },
        {
            "type": "function",
            "name": "mouse_move",
            "description": "Move the mouse cursor to (x, y).",
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                "required": ["x", "y"],
            },
        },
        {
            "type": "function",
            "name": "scroll",
            "description": "Scroll the active window up, down, left, or right.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                    "amount": {"type": "integer"},
                },
                "required": ["direction"],
            },
        },
        {
            "type": "function",
            "name": "get_screen_info",
            "description": "Get screen resolution and current mouse cursor coordinates.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "read_clipboard",
            "description": "Read the current text contents of the Windows clipboard.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "write_clipboard",
            "description": "Copy text to the Windows clipboard.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
        # ── System Controls & Screen Vision ──────────────────────────────────
        {
            "type": "function",
            "name": "set_volume",
            "description": "Set system audio volume to an exact percentage (0-100).",
            "parameters": {
                "type": "object",
                "properties": {"level": {"type": "integer"}},
                "required": ["level"],
            },
        },
        {
            "type": "function",
            "name": "change_volume",
            "description": "Adjust system audio volume relative to current level (positive to raise, negative to lower).",
            "parameters": {
                "type": "object",
                "properties": {"delta": {"type": "integer"}},
                "required": ["delta"],
            },
        },
        {
            "type": "function",
            "name": "set_mute",
            "description": "Mute or unmute system audio.",
            "parameters": {
                "type": "object",
                "properties": {"mute": {"type": "boolean"}},
                "required": ["mute"],
            },
        },
        {
            "type": "function",
            "name": "set_brightness",
            "description": "Set laptop screen brightness to an exact percentage (0-100).",
            "parameters": {
                "type": "object",
                "properties": {"level": {"type": "integer"}},
                "required": ["level"],
            },
        },
        {
            "type": "function",
            "name": "media_control",
            "description": "Control media playback: play_pause, next, previous, stop.",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}},
                "required": ["action"],
            },
        },
        {
            "type": "function",
            "name": "lock_screen",
            "description": "Lock the Windows laptop screen immediately.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "sleep_laptop",
            "description": "Put the laptop to sleep (requires confirmation).",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "shutdown_laptop",
            "description": "Shutdown or restart the laptop (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {"restart": {"type": "boolean", "description": "True to restart, false to shut down."}},
            },
        },
        {
            "type": "function",
            "name": "take_screenshot",
            "description": "Save a PNG screenshot into Pictures/AtlasScreenshots.",
            "parameters": {
                "type": "object",
                "properties": {"filename": {"type": "string"}},
            },
        },
        {
            "type": "function",
            "name": "look_at_screen",
            "description": "Capture the current screen as an image so you can see what is displayed and answer visual questions or locate UI elements.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "get_system_status",
            "description": "Get laptop battery percentage, charging status, CPU, RAM, and disk usage.",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "function",
            "name": "get_time_and_date",
            "description": "Get the current local time and date.",
            "parameters": {"type": "object", "properties": {}},
        },
        # ── Files & Shell ────────────────────────────────────────────────────
        {
            "type": "function",
            "name": "list_directory",
            "description": "List files and folders in a directory (supports aliases: desktop, downloads, documents, pictures, music, videos, home).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
                "required": ["path"],
            },
        },
        {
            "type": "function",
            "name": "search_files",
            "description": "Search for files or folders by name substring.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "folder": {"type": "string", "description": "Folder path or alias (default 'home')."},
                },
                "required": ["query"],
            },
        },
        {
            "type": "function",
            "name": "open_path",
            "description": "Open a file or folder with its default Windows application.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
        {
            "type": "function",
            "name": "read_text_file",
            "description": "Read contents of a text file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
        {
            "type": "function",
            "name": "write_text_file",
            "description": "Create, overwrite, or append to a text file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["path", "content"],
            },
        },
        {
            "type": "function",
            "name": "move_or_rename",
            "description": "Move or rename a file or folder.",
            "parameters": {
                "type": "object",
                "properties": {"src": {"type": "string"}, "dst": {"type": "string"}},
                "required": ["src", "dst"],
            },
        },
        {
            "type": "function",
            "name": "copy_path",
            "description": "Copy a file or folder to a destination.",
            "parameters": {
                "type": "object",
                "properties": {"src": {"type": "string"}, "dst": {"type": "string"}},
                "required": ["src", "dst"],
            },
        },
        {
            "type": "function",
            "name": "delete_path",
            "description": "Delete a file or folder (Recycle Bin by default; always confirmed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "permanent": {"type": "boolean"},
                },
                "required": ["path"],
            },
        },
        {
            "type": "function",
            "name": "run_shell_command",
            "description": "Execute a PowerShell or CMD command on Windows. Risky commands prompt the user for confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                },
                "required": ["command"],
            },
        },
        {
            "type": "function",
            "name": "set_assistant_name",
            "description": "Permanently rename the voice assistant and update its wake word immediately (saved to config.json).",
            "parameters": {
                "type": "object",
                "properties": {
                    "new_name": {"type": "string", "description": "New short assistant name, e.g. Argon, Jarvis, Friday, Nova."},
                },
                "required": ["new_name"],
            },
        },
    ]


class AtlasBrain:
    """Gemini Interactions API agent orchestrating laptop tools."""

    def __init__(
        self,
        config: AtlasConfig,
        apps: AppActions,
        inputs: InputActions,
        system: SystemActions,
        files_shell: FileAndShellActions,
        on_action: Optional[Callable[[str], None]] = None,
        on_rename: Optional[Callable[[str], Dict[str, Any]]] = None,
    ) -> None:
        self.config = config
        self.apps = apps
        self.inputs = inputs
        self.system = system
        self.files_shell = files_shell
        self.on_action = on_action
        self.on_rename = on_rename
        self.tools = build_tool_declarations()
        self._client = None
        self._previous_interaction_id: Optional[str] = None
        self._last_turn_ts: float = 0.0

        self._dispatch: Dict[str, Callable[..., Dict[str, Any]]] = {
            "open_app": self.apps.open_app,
            "close_app": self.apps.close_app,
            "list_windows": self.apps.list_windows,
            "control_window": self.apps.control_window,
            "open_url": self.apps.open_url,
            "web_search": self.apps.web_search,
            "type_text": self.inputs.type_text,
            "press_key": self.inputs.press_key,
            "press_hotkey": self.inputs.press_hotkey,
            "mouse_click": self.inputs.mouse_click,
            "mouse_move": self.inputs.mouse_move,
            "scroll": self.inputs.scroll,
            "get_screen_info": self.inputs.get_screen_and_mouse_info,
            "read_clipboard": self.inputs.read_clipboard,
            "write_clipboard": self.inputs.write_clipboard,
            "set_volume": self.system.set_volume,
            "change_volume": self.system.change_volume,
            "set_mute": self.system.set_mute,
            "set_brightness": self.system.set_brightness,
            "media_control": self.system.media_control,
            "lock_screen": self.system.lock_screen,
            "sleep_laptop": self.system.sleep_laptop,
            "shutdown_laptop": self.system.shutdown_laptop,
            "take_screenshot": self.system.take_screenshot,
            "get_system_status": self.system.get_system_status,
            "get_time_and_date": self.system.get_time_and_date,
            "list_directory": self.files_shell.list_directory,
            "search_files": self.files_shell.search_files,
            "open_path": self.files_shell.open_path,
            "read_text_file": self.files_shell.read_text_file,
            "write_text_file": self.files_shell.write_text_file,
            "move_or_rename": self.files_shell.move_or_rename,
            "copy_path": self.files_shell.copy_path,
            "delete_path": self.files_shell.delete_path,
            "run_shell_command": self.files_shell.run_shell_command,
            "set_assistant_name": self._set_assistant_name,
        }

    def _set_assistant_name(self, new_name: str) -> Dict[str, Any]:
        cleaned = (new_name or "").strip()
        if not cleaned:
            return {"ok": False, "error": "Empty name."}
        if self.on_rename is not None:
            return self.on_rename(cleaned)
        return {"ok": False, "error": "Rename callback not configured."}

    @property
    def is_available(self) -> bool:
        return bool(self.config.gemini_api_key)

    def _get_client(self):
        if self._client is None:
            from google import genai  # type: ignore

            self._client = genai.Client(
                api_key=self.config.gemini_api_key,
                http_options={"timeout": 10_000},
            )
        return self._client

    @staticmethod
    def _fast_gen_config(model_name: str, max_output_tokens: int = 400) -> Dict[str, Any]:
        """Pick the lowest-latency supported thinking_level per model family."""
        cfg: Dict[str, Any] = {"max_output_tokens": max_output_tokens}
        low_m = model_name.lower()
        if "flash-lite" in low_m or "3.6-flash" in low_m or "3-flash" in low_m:
            cfg["thinking_level"] = "minimal"
        elif "gemini-4" in low_m or "helium" in low_m:
            cfg["thinking_level"] = "low"
        return cfg

    def _create_with_fallback(self, client, kwargs: Dict[str, Any]):
        """Try fastest Gemini model first, falling back immediately on transient 503/429/timeout errors."""
        candidates = [self.config.gemini_model]
        for m in self.config.fallback_models:
            if m and m not in candidates:
                candidates.append(m)

        last_exc: Optional[Exception] = None
        for idx, model_name in enumerate(candidates):
            call_kwargs = dict(kwargs)
            call_kwargs["model"] = model_name
            max_tok = int((call_kwargs.get("generation_config") or {}).get("max_output_tokens", 400))
            call_kwargs["generation_config"] = self._fast_gen_config(model_name, max_tok)
            if idx > 0 and "previous_interaction_id" in call_kwargs:
                call_kwargs.pop("previous_interaction_id", None)
            try:
                t0 = time.monotonic()
                resp = client.interactions.create(**call_kwargs)
                logger.info("AI replied via %s in %.2fs", model_name, time.monotonic() - t0)
                return resp
            except Exception as exc:
                msg = str(exc).lower()
                is_transient = any(
                    tok in msg for tok in ("503", "unavailable", "overloaded", "429", "rate", "timeout", "timed out")
                )
                last_exc = exc
                if not is_transient or idx == len(candidates) - 1:
                    raise
                logger.warning("Model %s unavailable (%s); switching immediately to %s...", model_name, exc, candidates[idx + 1])
        raise last_exc  # type: ignore[misc]

    def reset_context(self) -> None:
        self._previous_interaction_id = None
        self._last_turn_ts = 0.0

    def read_whatsapp_screen(self, shot: Dict[str, str]) -> Dict[str, Any]:
        """Inspect a WhatsApp Desktop/Web screenshot and return sender, last_message, and input box coords."""
        if not self.is_available:
            return {
                "ok": False,
                "error": "Add your GEMINI_API_KEY in .env so I can read WhatsApp messages on screen.",
            }
        try:
            client = self._get_client()
        except Exception as exc:
            return {"ok": False, "error": f"Could not initialize Gemini SDK: {exc}"}

        orig_w = int(shot.get("orig_width", 1920))
        orig_h = int(shot.get("orig_height", 1080))
        prompt = (
            f"You are looking at a Windows screen ({orig_w}x{orig_h} pixels) showing WhatsApp Desktop or WhatsApp Web.\n"
            "Identify:\n"
            "1. sender: The name of the currently open chat contact/group at the top of the right pane.\n"
            "2. last_message: The exact text of the latest INCOMING message (left-aligned bubble; if none visible, the latest message).\n"
            "3. input_x and input_y: Approximate pixel coordinates (scaled to "
            f"{orig_w}x{orig_h}) of the center of the 'Type a message' input box at the bottom.\n"
            "4. whatsapp_visible: true if a WhatsApp chat pane is actually visible on screen, else false.\n"
            'Respond ONLY with raw JSON: {"whatsapp_visible": true, "sender": "...", "last_message": "...", "input_x": 1200, "input_y": 980}'
        )
        kwargs: Dict[str, Any] = {
            "model": self.config.gemini_model,
            "input": [
                {"type": "text", "text": prompt},
                {
                    "type": "image",
                    "mime_type": shot["mime_type"],
                    "data": shot["data"],
                },
            ],
            "generation_config": {"max_output_tokens": 300},
        }
        try:
            interaction = self._create_with_fallback(client, kwargs)
            raw_text = (getattr(interaction, "output_text", None) or "").strip()
            # Strip optional markdown code fences
            cleaned = raw_text
            if cleaned.startswith("```"):
                cleaned = cleaned.strip("`").strip()
                if cleaned.lower().startswith("json"):
                    cleaned = cleaned[4:].strip()
            data = json.loads(cleaned)
            return {
                "ok": True,
                "whatsapp_visible": bool(data.get("whatsapp_visible", True)),
                "sender": str(data.get("sender") or "").strip(),
                "last_message": str(data.get("last_message") or "").strip(),
                "input_x": data.get("input_x"),
                "input_y": data.get("input_y"),
            }
        except Exception as exc:
            logger.error("WhatsApp vision read failed: %s", exc)
            return {"ok": False, "error": f"Could not read WhatsApp screen: {exc}"}

    def process(self, user_text: str) -> str:
        """Send a natural-language command to Gemini and execute any requested tools."""
        if not self.is_available:
            return (
                "I only know quick offline commands right now. "
                "Add your GEMINI_API_KEY in the .env file to unlock smart natural commands."
            )

        now = time.monotonic()
        if now - self._last_turn_ts > self.config.context_reset_seconds:
            self._previous_interaction_id = None

        try:
            client = self._get_client()
        except Exception as exc:
            logger.error("Failed initializing Gemini client: %s", exc)
            return f"Could not initialize Gemini SDK: {exc}. Run pip install -U google-genai."

        turn_input: Any = user_text
        prev_id = self._previous_interaction_id
        interaction = None
        sys_prompt = (
            f"Your current name is {self.config.assistant_name}. "
            + SYSTEM_INSTRUCTION
        )

        try:
            for _ in range(self.config.max_agent_turns):
                kwargs: Dict[str, Any] = {
                    "model": self.config.gemini_model,
                    "input": turn_input,
                    "tools": self.tools,
                    "system_instruction": sys_prompt,
                    "generation_config": {"max_output_tokens": 600},
                }
                if prev_id:
                    kwargs["previous_interaction_id"] = prev_id

                interaction = self._create_with_fallback(client, kwargs)
                prev_id = interaction.id

                function_results: List[Dict[str, Any]] = []
                for step in getattr(interaction, "steps", []) or []:
                    if getattr(step, "type", None) != "function_call":
                        continue

                    fn_name = step.name
                    fn_args = dict(step.arguments or {})
                    logger.info("Tool call: %s(%s)", fn_name, fn_args)
                    if self.on_action:
                        self.on_action(f"{fn_name}({', '.join(f'{k}={v!r}' for k, v in fn_args.items())[:80]})")

                    if fn_name == "look_at_screen":
                        shot = self.system.capture_screen_base64()
                        if shot:
                            result_content: List[Dict[str, Any]] = [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            "ok": True,
                                            "original_width": int(shot["orig_width"]),
                                            "original_height": int(shot["orig_height"]),
                                            "note": "Screenshot attached. Scale any pixel coordinates to original_width x original_height before clicking.",
                                        }
                                    ),
                                },
                                {
                                    "type": "image",
                                    "mime_type": shot["mime_type"],
                                    "data": shot["data"],
                                },
                            ]
                        else:
                            result_content = [{"type": "text", "text": json.dumps({"ok": False, "error": "Screen capture failed."})}]
                    else:
                        result = self._execute_tool(fn_name, fn_args)
                        result_content = [{"type": "text", "text": json.dumps(result, default=str)}]

                    function_results.append(
                        {
                            "type": "function_result",
                            "name": fn_name,
                            "call_id": step.id,
                            "result": result_content,
                        }
                    )

                if not function_results:
                    break

                turn_input = function_results

            self._previous_interaction_id = prev_id
            self._last_turn_ts = time.monotonic()
            reply = (getattr(interaction, "output_text", None) or "").strip()
            return reply or "Done."

        except Exception as exc:
            logger.error("Gemini interaction error: %s", exc, exc_info=True)
            self._previous_interaction_id = None
            return f"Sorry, I hit an AI error: {exc}"

    def _execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        fn = self._dispatch.get(name)
        if fn is None:
            return {"ok": False, "error": f"Unknown tool '{name}'."}
        try:
            return fn(**args)
        except TypeError as exc:
            return {"ok": False, "error": f"Invalid arguments for {name}: {exc}"}
        except Exception as exc:
            logger.error("Tool %s crashed: %s", name, exc, exc_info=True)
            return {"ok": False, "error": f"{name} failed: {exc}"}

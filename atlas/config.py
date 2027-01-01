"""Configuration loader for Atlas Voice."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path.home() / ".atlas_voice"
CONFIG_PATH = ROOT_DIR / "config.json"


DEFAULT_APP_ALIASES: Dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "browser": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "code": "code",
    "terminal": "wt",
    "windows terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "command prompt": "cmd",
    "task manager": "taskmgr",
    "settings": "ms-settings:",
    "control panel": "control",
    "paint": "mspaint",
    "snipping tool": "snippingtool",
    "spotify": "spotify",
    "discord": "discord",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "outlook": "outlook",
    "teams": "ms-teams",
    "whatsapp": "whatsapp:",
    "mail": "outlookmail:",
    "calendar": "outlookcal:",
    "store": "ms-windows-store:",
    "camera": "microsoft.windows.camera:",
    "clock": "ms-clock:",
}


@dataclass
class AtlasConfig:
    assistant_name: str = "Argon"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    fallback_models: List[str] = field(default_factory=lambda: ["gemini-helium", "gemini-4-hydrogen"])
    wake_words: List[str] = field(default_factory=lambda: ["hey argon", "argon", "hey atlas", "atlas"])
    push_to_talk_hotkey: str = "f9"
    stt_engine: str = "google"  # "google" (best accent/wake accuracy) | "auto" (vosk wake) | "vosk"
    vosk_model_path: str = ""
    language: str = "en-IN"
    tts_enabled: bool = True
    tts_rate: int = 195
    tts_volume: float = 1.0
    sample_rate: int = 16000
    energy_threshold: float = 0.006  # auto-calibrated at startup
    silence_seconds: float = 0.85
    max_command_seconds: float = 12.0
    follow_up_seconds: float = 8.0
    confirm_shell_commands: bool = True
    confirm_file_deletes: bool = True
    confirm_power_actions: bool = True
    confirm_app_close: bool = False
    max_agent_turns: int = 8
    context_reset_seconds: float = 180.0
    screenshots_dir: str = ""
    app_aliases: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_APP_ALIASES))
    show_hud: bool = True
    ui_mode: str = "jarvis"  # "jarvis" (full holographic command center) | "pill" (compact Tk pill)
    top_widget_always_on: bool = True  # Keep sleek top-edge Argon widget always visible for quick access
    hud_opacity: float = 0.94
    log_file: str = ""

    def __post_init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not self.screenshots_dir:
            self.screenshots_dir = str(Path.home() / "Pictures" / "AtlasScreenshots")
        if not self.log_file:
            self.log_file = str(DATA_DIR / "atlas.log")
        if not self.vosk_model_path:
            default_vosk = DATA_DIR / "vosk-model-small-en-us-0.15"
            if default_vosk.exists():
                self.vosk_model_path = str(default_vosk)


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def load_config(config_path: Path | None = None) -> AtlasConfig:
    """Load config from .env, config.json, and environment variables."""
    env_file = ROOT_DIR / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)

    path = config_path or CONFIG_PATH
    file_data: dict = {}
    if path.exists():
        try:
            file_data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            file_data = {}

    aliases = dict(DEFAULT_APP_ALIASES)
    if isinstance(file_data.get("app_aliases"), dict):
        for k, v in file_data["app_aliases"].items():
            aliases[str(k).lower().strip()] = str(v).strip()

    wake_words = file_data.get("wake_words", ["hey argon", "argon", "hey atlas", "atlas"])
    env_wake = os.getenv("ATLAS_WAKE_WORD", "").strip()
    if env_wake:
        wake_words = [w.strip().lower() for w in env_wake.split(",") if w.strip()]
    else:
        wake_words = [str(w).strip().lower() for w in wake_words if str(w).strip()]

    raw_fallbacks = file_data.get("fallback_models", ["gemini-helium", "gemini-4-hydrogen"])
    fallback_models = [str(m).strip() for m in raw_fallbacks if str(m).strip()] if isinstance(raw_fallbacks, list) else ["gemini-helium", "gemini-4-hydrogen"]

    return AtlasConfig(
        assistant_name=str(file_data.get("assistant_name", "Argon")).strip() or "Argon",
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip(),
        gemini_model=os.getenv("ATLAS_MODEL", str(file_data.get("gemini_model", "gemini-3.5-flash-lite"))).strip(),
        fallback_models=fallback_models,
        wake_words=wake_words or ["hey argon", "argon", "hey atlas", "atlas"],
        push_to_talk_hotkey=os.getenv(
            "ATLAS_HOTKEY", str(file_data.get("push_to_talk_hotkey", "f9"))
        ).strip(),
        stt_engine=os.getenv("ATLAS_STT_ENGINE", str(file_data.get("stt_engine", "google"))).strip().lower(),
        vosk_model_path=os.getenv("VOSK_MODEL_PATH", str(file_data.get("vosk_model_path", ""))).strip(),
        language=os.getenv("ATLAS_LANGUAGE", str(file_data.get("language", "en-IN"))).strip(),
        tts_enabled=_env_bool("ATLAS_TTS_ENABLED", bool(file_data.get("tts_enabled", True))),
        tts_rate=int(os.getenv("ATLAS_TTS_RATE", str(file_data.get("tts_rate", 195)))),
        tts_volume=float(os.getenv("ATLAS_TTS_VOLUME", str(file_data.get("tts_volume", 1.0)))),
        sample_rate=int(file_data.get("sample_rate", 16000)),
        energy_threshold=float(file_data.get("energy_threshold", 0.006)),
        silence_seconds=float(file_data.get("silence_seconds", 0.85)),
        max_command_seconds=float(file_data.get("max_command_seconds", 12.0)),
        follow_up_seconds=float(file_data.get("follow_up_seconds", 8.0)),
        confirm_shell_commands=_env_bool(
            "ATLAS_CONFIRM_SHELL", bool(file_data.get("confirm_shell_commands", True))
        ),
        confirm_file_deletes=_env_bool(
            "ATLAS_CONFIRM_DELETES", bool(file_data.get("confirm_file_deletes", True))
        ),
        confirm_power_actions=_env_bool(
            "ATLAS_CONFIRM_POWER", bool(file_data.get("confirm_power_actions", True))
        ),
        confirm_app_close=bool(file_data.get("confirm_app_close", False)),
        max_agent_turns=int(file_data.get("max_agent_turns", 8)),
        context_reset_seconds=float(file_data.get("context_reset_seconds", 180.0)),
        screenshots_dir=str(file_data.get("screenshots_dir", "")).strip(),
        app_aliases=aliases,
        show_hud=_env_bool("ATLAS_SHOW_HUD", bool(file_data.get("show_hud", True))),
        ui_mode=os.getenv("ATLAS_UI_MODE", str(file_data.get("ui_mode", "jarvis"))).strip().lower() or "jarvis",
        top_widget_always_on=_env_bool(
            "ATLAS_TOP_WIDGET", bool(file_data.get("top_widget_always_on", True))
        ),
        hud_opacity=float(file_data.get("hud_opacity", 0.94)),
        log_file=str(file_data.get("log_file", "")).strip(),
    )


def save_config_updates(updates: dict, config_path: Path | None = None) -> None:
    """Persist specific config keys back into config.json."""
    path = config_path or CONFIG_PATH
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update(updates)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

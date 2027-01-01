"""Safety guardrails and confirmation gate for sensitive laptop actions."""

from __future__ import annotations

import logging
import re
from typing import Callable, Optional, Tuple

from .config import AtlasConfig

logger = logging.getLogger("atlas.safety")

# Hard-blocked catastrophic patterns that should never run even if confirmed.
BLOCKED_SHELL_PATTERNS = [
    r"\bformat\s+[a-z]:",
    r"\bdiskpart\b",
    r"\bremove-item\b.*(c:\\windows\\system32|c:\\windows\\?$)",
    r"\brd\s+/s\s+/q\s+c:\\($|\s|windows)",
    r"\brmdir\s+/s\s+/q\s+c:\\($|\s|windows)",
    r"\bdel\s+/[fqs].*c:\\windows\\system32",
    r"\brm\s+-rf\s+/(\s|$)",
    r"\bbcdedit\b.*/delete",
    r"\bcipher\s+/w:",
]

# Read-only commands allowed without nagging when shell confirmation is enabled.
SAFE_SHELL_PREFIXES = (
    "get-date",
    "get-process",
    "get-service",
    "get-childitem",
    "get-content",
    "get-location",
    "get-computerinfo",
    "get-netipaddress",
    "get-volume",
    "get-disk",
    "get-uptime",
    "get-itemproperty",
    "dir",
    "ls",
    "pwd",
    "whoami",
    "hostname",
    "ipconfig",
    "systeminfo",
    "tasklist",
    "ver",
    "echo",
    "date /t",
    "time /t",
    "where ",
    "which ",
    "nvidia-smi",
    "python --version",
    "node --version",
    "git status",
    "git log",
    "git branch",
    "git diff",
)

RISKY_SHELL_PATTERNS = [
    r"\b(remove-item|del|erase|rmdir|rd|rm)\b",
    r"\b(stop-computer|restart-computer|shutdown|logoff)\b",
    r"\b(stop-process|taskkill|stop-service|sc\s+stop|sc\s+delete|net\s+stop)\b",
    r"\b(reg\s+add|reg\s+delete|set-itemproperty|new-itemproperty|remove-itemproperty)\b",
    r"\b(set-executionpolicy|netsh|icacls|takeown|attrib)\b",
    r"\b(invoke-expression|iex|downloadstring|curl\s+.*\|\s*|wget\s+.*\|)\b",
    r"\b(winget\s+(install|uninstall)|choco\s+(install|uninstall)|pip\s+uninstall|npm\s+uninstall)\b",
    r"\b(git\s+(reset\s+--hard|clean\s+-fd|push\s+--force))\b",
    r"[>|]",  # redirection or piping in arbitrary commands warrants review
]


def classify_shell_command(command: str) -> Tuple[str, str]:
    """Return (level, reason) where level is 'safe', 'confirm', or 'blocked'."""
    cmd = (command or "").strip()
    if not cmd:
        return "blocked", "Empty command."

    low = cmd.lower()
    for pat in BLOCKED_SHELL_PATTERNS:
        if re.search(pat, low):
            return "blocked", "This command matches a blocked destructive system pattern."

    for pat in RISKY_SHELL_PATTERNS:
        if re.search(pat, low):
            return "confirm", f"Modifies system, files, or executes chained actions: {cmd}"

    # Allow strictly simple read-only prefixes without pipes/redirects/command chaining.
    if not any(ch in cmd for ch in (";", "&&", "||", "`", "$(")):
        if any(low == p.strip() or low.startswith(p if p.endswith(" ") else p + " ") for p in SAFE_SHELL_PREFIXES):
            return "safe", "Read-only inspection command."

    return "confirm", f"Arbitrary shell command: {cmd}"


ConfirmCallback = Callable[[str, str], bool]


class SafetyGuard:
    """Centralized safety policy & interactive confirmation gate."""

    def __init__(self, config: AtlasConfig, confirm_cb: Optional[ConfirmCallback] = None) -> None:
        self.config = config
        self._confirm_cb = confirm_cb

    def set_confirm_callback(self, cb: ConfirmCallback) -> None:
        self._confirm_cb = cb

    def request_confirmation(self, title: str, detail: str) -> bool:
        """Ask the user to approve a risky action via voice/HUD/console."""
        logger.warning("Confirmation requested: %s | %s", title, detail)
        if self._confirm_cb is not None:
            try:
                return bool(self._confirm_cb(title, detail))
            except Exception as exc:
                logger.error("Confirmation callback failed: %s", exc)
                return False
        # Safe default: deny when no interactive confirmation channel is attached.
        return False

    def check_shell(self, command: str) -> Tuple[bool, str]:
        level, reason = classify_shell_command(command)
        if level == "blocked":
            return False, f"Blocked for safety: {reason}"
        if level == "safe":
            return True, "allowed"
        if not self.config.confirm_shell_commands:
            return True, "allowed"
        approved = self.request_confirmation("Run Shell Command?", command)
        if approved:
            return True, "approved"
        return False, "Cancelled by user."

    def check_delete(self, path: str, permanent: bool = False) -> Tuple[bool, str]:
        if not self.config.confirm_file_deletes and not permanent:
            return True, "allowed"
        label = "Permanently Delete File?" if permanent else "Move File to Recycle Bin?"
        approved = self.request_confirmation(label, path)
        return (True, "approved") if approved else (False, "Deletion cancelled by user.")

    def check_power_action(self, action_name: str, detail: str) -> Tuple[bool, str]:
        if not self.config.confirm_power_actions:
            return True, "allowed"
        approved = self.request_confirmation(f"Confirm {action_name}?", detail)
        return (True, "approved") if approved else (False, f"{action_name} cancelled by user.")

    def check_close_app(self, app_name: str, force: bool = False) -> Tuple[bool, str]:
        if not self.config.confirm_app_close and not force:
            return True, "allowed"
        approved = self.request_confirmation(
            "Force Close App?" if force else "Close App?",
            f"Close {app_name}" + (" (unsaved work may be lost)" if force else ""),
        )
        return (True, "approved") if approved else (False, f"Closing {app_name} cancelled.")

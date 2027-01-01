"""File management and safe PowerShell/CMD execution for Windows."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List

from ..config import AtlasConfig
from ..safety import SafetyGuard

logger = logging.getLogger("atlas.actions.files_shell")

IS_WINDOWS = platform.system() == "Windows"

FOLDER_SHORTCUTS = {
    "desktop": "Desktop",
    "downloads": "Downloads",
    "documents": "Documents",
    "docs": "Documents",
    "pictures": "Pictures",
    "photos": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "home": "",
}


def resolve_path(raw_path: str) -> Path:
    """Resolve user-friendly folder names and ~ / env vars into a Path."""
    txt = (raw_path or "").strip()
    if not txt:
        return Path.home()
    low = txt.lower()
    if low in FOLDER_SHORTCUTS:
        sub = FOLDER_SHORTCUTS[low]
        return Path.home() / sub if sub else Path.home()
    expanded = os.path.expandvars(os.path.expanduser(txt))
    return Path(expanded)


class FileAndShellActions:
    def __init__(self, config: AtlasConfig, safety: SafetyGuard) -> None:
        self.config = config
        self.safety = safety

    def list_directory(self, path: str = "desktop", limit: int = 40) -> Dict:
        target = resolve_path(path)
        if not target.exists():
            return {"ok": False, "error": f"Path does not exist: {target}"}
        if not target.is_dir():
            return {"ok": False, "error": f"Not a folder: {target}"}
        try:
            entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            items = [
                {"name": e.name, "type": "folder" if e.is_dir() else "file", "path": str(e)}
                for e in entries[: max(1, min(limit, 100))]
            ]
            return {"ok": True, "directory": str(target), "count": len(entries), "items": items}
        except Exception as exc:
            return {"ok": False, "error": f"Could not list directory: {exc}"}

    def search_files(self, query: str, folder: str = "home", max_results: int = 20) -> Dict:
        """Search files by substring match across common user folders."""
        q = (query or "").strip().lower()
        if not q:
            return {"ok": False, "error": "Empty search query."}

        root = resolve_path(folder)
        search_roots: List[Path]
        if folder.strip().lower() in {"home", ""}:
            # Search practical user folders first to stay fast and avoid AppData/node_modules noise.
            candidates = [Path.home() / name for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")]
            search_roots = [p for p in candidates if p.exists()] or [Path.home()]
        else:
            search_roots = [root]

        skip_dirs = {"node_modules", ".git", "__pycache__", "appdata", ".venv", "venv", ".cache"}
        hits: List[str] = []
        max_results = max(1, min(int(max_results or 20), 50))

        for base in search_roots:
            if not base.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                # Limit recursion depth relative to base
                rel_depth = len(Path(dirpath).relative_to(base).parts)
                if rel_depth > 4:
                    dirnames[:] = []
                    continue
                dirnames[:] = [d for d in dirnames if d.lower() not in skip_dirs and not d.startswith(".")]
                for name in filenames + dirnames:
                    if q in name.lower():
                        hits.append(str(Path(dirpath) / name))
                        if len(hits) >= max_results:
                            return {"ok": True, "query": query, "results": hits, "count": len(hits)}

        return {"ok": True, "query": query, "results": hits, "count": len(hits)}

    def open_path(self, path: str) -> Dict:
        target = resolve_path(path)
        if not target.exists():
            return {"ok": False, "error": f"Path not found: {target}"}
        try:
            if IS_WINDOWS:
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True, "message": f"Opened {target.name}.", "path": str(target)}
        except Exception as exc:
            return {"ok": False, "error": f"Could not open path: {exc}"}

    def read_text_file(self, path: str, max_chars: int = 6000) -> Dict:
        target = resolve_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"File not found: {target}"}
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
            truncated = len(text) > max_chars
            return {
                "ok": True,
                "path": str(target),
                "content": text[:max_chars],
                "truncated": truncated,
            }
        except Exception as exc:
            return {"ok": False, "error": f"Could not read file: {exc}"}

    def write_text_file(self, path: str, content: str, append: bool = False) -> Dict:
        target = resolve_path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = "a" if append else "w"
            with target.open(mode, encoding="utf-8") as fh:
                fh.write(content)
            action = "Appended to" if append else "Saved"
            return {"ok": True, "path": str(target), "message": f"{action} {target.name}."}
        except Exception as exc:
            return {"ok": False, "error": f"Could not write file: {exc}"}

    def move_or_rename(self, src: str, dst: str) -> Dict:
        src_p = resolve_path(src)
        dst_p = resolve_path(dst)
        if not src_p.exists():
            return {"ok": False, "error": f"Source not found: {src_p}"}
        try:
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            result = shutil.move(str(src_p), str(dst_p))
            return {"ok": True, "destination": result, "message": f"Moved {src_p.name} to {result}."}
        except Exception as exc:
            return {"ok": False, "error": f"Move failed: {exc}"}

    def copy_path(self, src: str, dst: str) -> Dict:
        src_p = resolve_path(src)
        dst_p = resolve_path(dst)
        if not src_p.exists():
            return {"ok": False, "error": f"Source not found: {src_p}"}
        try:
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            if src_p.is_dir():
                target = dst_p / src_p.name if dst_p.is_dir() else dst_p
                shutil.copytree(src_p, target, dirs_exist_ok=True)
            else:
                shutil.copy2(src_p, dst_p)
            return {"ok": True, "message": f"Copied {src_p.name} to {dst_p}."}
        except Exception as exc:
            return {"ok": False, "error": f"Copy failed: {exc}"}

    def delete_path(self, path: str, permanent: bool = False) -> Dict:
        target = resolve_path(path)
        if not target.exists():
            return {"ok": False, "error": f"Path not found: {target}"}

        allowed, reason = self.safety.check_delete(str(target), permanent=permanent)
        if not allowed:
            return {"ok": False, "cancelled": True, "error": reason}

        try:
            if not permanent:
                try:
                    from send2trash import send2trash  # type: ignore

                    send2trash(str(target))
                    return {"ok": True, "message": f"Moved {target.name} to Recycle Bin."}
                except ImportError:
                    # Without send2trash, escalate to permanent confirmation
                    if not self.safety.request_confirmation(
                        "Permanent Delete Required (send2trash missing)", str(target)
                    ):
                        return {"ok": False, "cancelled": True, "error": "Deletion cancelled by user."}
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            return {"ok": True, "message": f"Deleted {target.name}."}
        except Exception as exc:
            return {"ok": False, "error": f"Delete failed: {exc}"}

    def run_shell_command(self, command: str, shell: str = "powershell", timeout_seconds: int = 20) -> Dict:
        """Run a PowerShell or CMD command gated by SafetyGuard."""
        allowed, reason = self.safety.check_shell(command)
        if not allowed:
            return {"ok": False, "cancelled": reason.startswith("Cancelled"), "error": reason}

        timeout_seconds = max(3, min(int(timeout_seconds or 20), 60))
        sh = (shell or "powershell").strip().lower()

        try:
            if IS_WINDOWS:
                if sh == "cmd":
                    args = ["cmd", "/c", command]
                else:
                    args = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
            else:
                args = ["bash", "-lc", command]

            proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout_seconds)
            stdout = (proc.stdout or "")[:4000]
            stderr = (proc.stderr or "")[:2000]
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": stdout.strip(),
                "stderr": stderr.strip(),
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Command timed out after {timeout_seconds}s."}
        except Exception as exc:
            return {"ok": False, "error": f"Command failed: {exc}"}

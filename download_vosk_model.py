"""Optional helper: download the small offline Vosk English model (~40 MB) for zero-latency wake word."""

from __future__ import annotations

import shutil
import urllib.request
import zipfile
from pathlib import Path

MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
DEST_DIR = Path.home() / ".atlas_voice"
MODEL_DIR = DEST_DIR / MODEL_NAME


def main() -> None:
    if MODEL_DIR.exists():
        print(f"Vosk model already installed at: {MODEL_DIR}")
        return

    DEST_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = DEST_DIR / f"{MODEL_NAME}.zip"
    print(f"Downloading {MODEL_NAME} (~40 MB) from {MODEL_URL} ...")

    def _progress(block_num: int, block_size: int, total_size: int) -> None:
        if total_size > 0:
            pct = min(100, block_num * block_size * 100 // total_size)
            print(f"\rProgress: {pct}%", end="", flush=True)

    urllib.request.urlretrieve(MODEL_URL, zip_path, reporthook=_progress)
    print("\nExtracting model...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(DEST_DIR)
    zip_path.unlink(missing_ok=True)

    if MODEL_DIR.exists():
        print(f"Success! Offline wake-word model installed at: {MODEL_DIR}")
        print("Atlas Voice will detect it automatically on startup.")
    else:
        print(f"Extraction finished in {DEST_DIR}, please verify folder name.")
        shutil.rmtree(zip_path, ignore_errors=True)


if __name__ == "__main__":
    main()

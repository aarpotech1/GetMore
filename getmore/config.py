"""Settings, paths and the persistent download queue for Get More."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "Get More"
DEFAULTS = {
    "download_dir": "",
    "segments": 4,
    "bandwidth_kbps": 0,
    "upload_url": "",
    "upload_token": "",
    "upload_method": "POST",
    "auto_upload": False,
    "auto_resume": True,
    "auto_update": True,
    "update_repo": "aarpotech1/GetMore",
    "shadow_zip_enabled": False,
}


def config_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "GetMore"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "getmore"


def default_download_dir() -> str:
    downloads = Path.home() / "Downloads" / "GetMore"
    return str(downloads)


class Config:
    def __init__(self, path: Path | None = None):
        self.path = path or (config_dir() / "settings.json")
        self.queue_path = self.path.parent / "queue.json"
        self.data = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2)
        os.replace(tmp, self.path)

    def get(self, key: str):
        value = self.data.get(key, DEFAULTS.get(key))
        if key == "download_dir" and not value:
            value = default_download_dir()
        return value

    def set(self, key: str, value) -> None:
        self.data[key] = value

    # -- persistent queue -------------------------------------------------- #

    def load_queue(self) -> list[dict]:
        try:
            with open(self.queue_path, "r", encoding="utf-8") as fh:
                items = json.load(fh)
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict) and i.get("url")]
        except (OSError, ValueError):
            pass
        return []

    def save_queue(self, items: list[dict]) -> None:
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.queue_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=2)
        os.replace(tmp, self.queue_path)

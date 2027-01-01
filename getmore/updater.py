"""Auto-update from GitHub releases."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

from .engine import USER_AGENT, VERSION


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def check_for_update(repo: str, current: str = VERSION, timeout: float = 15.0) -> dict | None:
    """Ask GitHub for the latest release. Returns None when up to date."""
    if not repo or "/" not in repo:
        return None
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            release = json.load(resp)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, TimeoutError):
        return None

    tag = release.get("tag_name") or ""
    if _version_tuple(tag) <= _version_tuple(current):
        return None

    asset_url = None
    for asset in release.get("assets", []):
        name = (asset.get("name") or "").lower()
        if sys.platform.startswith("win") and name.endswith((".exe", ".msi")):
            asset_url = asset.get("browser_download_url")
            break
        if not sys.platform.startswith("win") and ("linux" in name or name.endswith(".appimage")):
            asset_url = asset.get("browser_download_url")
            break
    if not asset_url:
        return None
    return {"version": tag.lstrip("vV"), "url": asset_url, "notes": release.get("body") or ""}


def download_update(url: str, on_progress=None) -> str:
    """Download the release asset to a temporary file and return its path."""
    suffix = os.path.splitext(url.split("?")[0])[1] or (".exe" if sys.platform.startswith("win") else "")
    fd, dest = tempfile.mkstemp(prefix="getmore-update-", suffix=suffix)
    os.close(fd)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        total = resp.headers.get("Content-Length")
        total = int(total) if total and total.isdigit() else 0
        done = 0
        while chunk := resp.read(256 * 1024):
            out.write(chunk)
            done += len(chunk)
            if on_progress:
                on_progress(done, total)
    return dest


def apply_update(new_file: str) -> bool:
    """Replace the running program with the downloaded build and restart it.

    On Windows the running .exe cannot overwrite itself, so a small detached
    script waits for this process to exit, swaps the binary and relaunches it.
    On Linux the executable is replaced in place and restarted.
    """
    if getattr(sys, "frozen", False):
        current = sys.executable
    else:
        # Running from source: there is no binary to swap.
        return False

    if sys.platform.startswith("win"):
        script = os.path.join(tempfile.gettempdir(), "getmore-update.cmd")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(
                "@echo off\r\n"
                "ping -n 3 127.0.0.1 >nul\r\n"
                f'copy /Y "{new_file}" "{current}" >nul\r\n'
                f'start "" "{current}"\r\n'
                f'del "{script}" >nul 2>&1\r\n'
            )
        try:
            subprocess.Popen(
                ["cmd", "/c", script],
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
                close_fds=True,
            )
        except OSError:
            return False
        return True

    try:
        os.chmod(new_file, 0o755)
        os.replace(new_file, current)
        subprocess.Popen([current], close_fds=True, start_new_session=True)
    except OSError:
        return False
    return True

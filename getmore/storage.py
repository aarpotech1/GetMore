"""Storage device detection for Get More by AArpotech1.

Finds the disks and partitions on this machine, where they are mounted
and how much room is left, so Get More can show where downloads and
Sub-Zero archives are going to land.

Detection only: Get More never mounts, unmounts or formats anything. It
reads. Standard library only, like the rest of Get More.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass


@dataclass
class StorageDevice:
    name: str
    mount: str = ""
    total_bytes: int | None = None
    free_bytes: int | None = None
    filesystem: str = ""
    model: str = ""
    removable: bool = False
    source: str = ""

    def describe(self) -> str:
        size = human_size(self.total_bytes)
        free = human_size(self.free_bytes)
        where = f" at {self.mount}" if self.mount else " (not mounted)"
        extra = f" · {human_size(self.free_bytes)} free" if self.free_bytes is not None else ""
        kind = "removable " if self.removable else ""
        return f"{self.name}: {kind}{self.filesystem or 'volume'} {size}{where}{extra}"


def human_size(value: int | None) -> str:
    if value is None:
        return "?"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1024 or unit == "PB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    """Run a read-only system command and hand back its text ('' on any failure)."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout or ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


# --------------------------------------------------------------------------- #
# Linux / general (lsblk, statvfs)
# --------------------------------------------------------------------------- #


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_lsblk(text: str) -> list[StorageDevice]:
    """Read `lsblk -J -b` output into a flat list of devices."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return []
    devices: list[StorageDevice] = []

    def visit(node: dict) -> None:
        mounts = node.get("mountpoints")
        mount = node.get("mountpoint") or (mounts[0] if isinstance(mounts, list) and mounts else "")
        if not mount and isinstance(mounts, list):
            mount = next((m for m in mounts if m), "") or ""
        kind = (node.get("type") or "").lower()
        if kind in ("disk", "part", "crypt", "lvm", "dm") and node.get("name"):
            devices.append(
                StorageDevice(
                    name=node.get("path") or f"/dev/{node.get('name')}",
                    mount=mount or "",
                    total_bytes=_int_or_none(node.get("size")),
                    free_bytes=None,
                    filesystem=(node.get("fstype") or "") or "",
                    model=(node.get("model") or "").strip(),
                    removable=bool(node.get("rm")),
                    source="lsblk",
                )
            )
        for child in node.get("children") or []:
            if isinstance(child, dict):
                visit(child)

    for top in data.get("blockdevices") or []:
        if isinstance(top, dict):
            visit(top)
    return devices


def usage_for(mount: str) -> tuple[int | None, int | None]:
    """(total_bytes, free_bytes) for a mounted path, or (None, None)."""
    try:
        usage = shutil.disk_usage(mount)
    except OSError:
        return None, None
    return usage.total, usage.free


def lsblk_devices() -> list[StorageDevice]:
    lsblk = shutil.which("lsblk")
    if not lsblk:
        return []
    devices = parse_lsblk(
        _run([lsblk, "-J", "-b", "-o", "NAME,PATH,TYPE,FSTYPE,MOUNTPOINT,MOUNTPOINTS,SIZE,MODEL,RM"])
    )
    for device in devices:
        if device.mount:
            total, free = usage_for(device.mount)
            if total is not None:
                device.total_bytes = total
            device.free_bytes = free
    return devices


def mounted_volumes() -> list[StorageDevice]:
    """Fallback: every mounted volume from `df` style usage, when lsblk is absent."""
    devices: list[StorageDevice] = []
    mounts: list[tuple[str, str, str]] = []
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 3 and parts[0].startswith("/dev/"):
                    mounts.append((parts[0], parts[1], parts[2]))
    except OSError:
        return devices
    for name, mount, fstype in mounts:
        total, free = usage_for(mount)
        devices.append(
            StorageDevice(
                name=name,
                mount=mount,
                total_bytes=total,
                free_bytes=free,
                filesystem=fstype,
                source="/proc/mounts",
            )
        )
    return devices


# --------------------------------------------------------------------------- #
# Windows (PowerShell CIM / logical disks)
# --------------------------------------------------------------------------- #


def parse_windows_volumes(text: str) -> list[StorageDevice]:
    """Read Get-CimInstance Win32_LogicalDisk JSON into devices."""
    try:
        data = json.loads(text or "[]")
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    devices: list[StorageDevice] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        letter = item.get("DeviceID") or ""
        if not letter:
            continue
        drive_type = _int_or_none(item.get("DriveType"))
        devices.append(
            StorageDevice(
                name=letter,
                mount=letter + "\\",
                total_bytes=_int_or_none(item.get("Size")),
                free_bytes=_int_or_none(item.get("FreeSpace")),
                filesystem=(item.get("FileSystem") or "") or "",
                model=(item.get("VolumeName") or "") or "",
                removable=drive_type == 2,
                source="powershell",
            )
        )
    return devices


def windows_volumes() -> list[StorageDevice]:
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell:
        text = _run(
            [
                powershell, "-NoProfile", "-Command",
                "Get-CimInstance Win32_LogicalDisk | "
                "Select-Object DeviceID,VolumeName,FileSystem,Size,FreeSpace,DriveType | "
                "ConvertTo-Json -Compress",
            ]
        )
        devices = parse_windows_volumes(text)
        if devices:
            return devices
    # Fallback: the drives Python can see, with disk_usage for each.
    devices = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        mount = f"{letter}:\\"
        try:
            usage = shutil.disk_usage(mount)
        except OSError:
            continue
        devices.append(
            StorageDevice(
                name=f"{letter}:",
                mount=mount,
                total_bytes=usage.total,
                free_bytes=usage.free,
                source="disk_usage",
            )
        )
    return devices


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


def storage_status() -> dict:
    """Every disk, partition and volume this machine will admit to."""
    if sys.platform.startswith("win"):
        devices = windows_volumes()
    else:
        devices = lsblk_devices()
        if not devices:
            devices = mounted_volumes()
    return {
        "present": bool(devices),
        "devices": [asdict(d) for d in devices],
        "note": "" if devices else "No storage devices answered on this machine.",
    }

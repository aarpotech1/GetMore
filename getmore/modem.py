"""Modem support for Get More by AArpotech1.

Finds the modems attached to the machine - USB/serial modems and
cellular modems managed by ModemManager - asks them who they are with
AT commands, reads the signal strength, and reports it in one place,
so Get More can show the connection it is downloading over.

Detection only: Get More never dials, sends messages or changes modem
settings. It reads. Standard library only, like the rest of Get More.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field


@dataclass
class ModemInfo:
    port: str
    manufacturer: str = ""
    model: str = ""
    signal_percent: int | None = None
    source: str = "AT"

    def describe(self) -> str:
        name = " ".join(p for p in (self.manufacturer, self.model) if p) or "Modem"
        sig = f" · signal {self.signal_percent}%" if self.signal_percent is not None else ""
        return f"{name} on {self.port}{sig}"


def find_modem_ports() -> list[str]:
    """Candidate modem ports on this machine (best first)."""
    if sys.platform.startswith("win"):
        ports: list[str] = []
        try:
            import winreg

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
            i = 0
            while True:
                try:
                    _, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                if isinstance(value, str) and value.upper().startswith("COM"):
                    ports.append(value)
                i += 1
        except OSError:
            pass
        return ports
    patterns = ["/dev/ttyACM*", "/dev/ttyUSB*", "/dev/ttyHS*",
                "/dev/tty.usbmodem*", "/dev/tty.usbserial*"]
    found: list[str] = []
    for pat in patterns:
        found.extend(sorted(glob.glob(pat)))
    return found


def parse_csq(text: str) -> int | None:
    """Signal percent from an AT+CSQ reply body ('+CSQ: 17,0')."""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("+CSQ:"):
            try:
                rssi = int(line.split(":", 1)[1].split(",", 1)[0].strip())
            except (ValueError, IndexError):
                return None
            if rssi == 99 or rssi < 0 or rssi > 31:
                return None
            return round(rssi * 100 / 31)
    return None


def _clean_reply(text: str) -> list[str]:
    """Useful lines from an AT reply: no echoes, no OK/ERROR."""
    lines = []
    for raw in text.replace("\r", "\n").splitlines():
        line = raw.strip()
        if not line or line in ("OK", "ERROR"):
            continue
        if line.startswith("AT") and len(line) < 12:
            continue
        lines.append(line)
    return lines


def _exchange(port: str, payload: bytes, timeout: float = 2.5) -> bytes:
    """Send bytes to a serial port and read what comes back.

    POSIX path uses termios at 9600 8N1. Everything is guarded: a port
    that will not open or answer gives back b'' - never an exception.
    """
    try:
        if os.name == "posix":
            import termios

            fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                attrs = termios.tcgetattr(fd)
                attrs[0] = 0                      # iflag
                attrs[1] = 0                      # oflag
                attrs[2] = termios.B9600 | termios.CS8 | termios.CREAD | termios.CLOCAL
                attrs[3] = 0                      # lflag
                attrs[6][termios.VMIN] = 0
                attrs[6][termios.VTIME] = 1
                termios.tcsetattr(fd, termios.TCSANOW, attrs)
                os.write(fd, payload)
                data = b""
                waited = 0.0
                import time

                while waited < timeout:
                    try:
                        chunk = os.read(fd, 1024)
                    except BlockingIOError:
                        chunk = b""
                    if chunk:
                        data += chunk
                        if b"OK" in data or b"ERROR" in data:
                            break
                    else:
                        time.sleep(0.1)
                        waited += 0.1
                return data
            finally:
                os.close(fd)
        else:  # Windows: plain file IO at the port's stored settings
            with open(port, "rb+", buffering=0) as fh:
                fh.write(payload)
                fh.flush()
                import time

                data = b""
                waited = 0.0
                while waited < timeout:
                    try:
                        chunk = fh.read(1024)
                    except OSError:
                        chunk = b""
                    if chunk:
                        data += chunk
                        if b"OK" in data or b"ERROR" in data:
                            break
                    else:
                        time.sleep(0.1)
                        waited += 0.1
                return data
    except (OSError, ValueError, ImportError):
        return b""


def query_modem(port: str) -> ModemInfo | None:
    """Ask one port if a modem lives there. None when it stays silent."""
    probe = _exchange(port, b"AT\r", timeout=1.5)
    if b"OK" not in probe:
        return None
    info = ModemInfo(port=port)
    gmi = _clean_reply(_exchange(port, b"AT+CGMI\r").decode("utf-8", "replace"))
    gmm = _clean_reply(_exchange(port, b"AT+CGMM\r").decode("utf-8", "replace"))
    ati = _clean_reply(_exchange(port, b"ATI\r").decode("utf-8", "replace"))
    if gmi:
        info.manufacturer = gmi[0]
    if gmm:
        info.model = gmm[0]
    if not info.model and ati:
        info.model = ati[0]
    csq = _exchange(port, b"AT+CSQ\r").decode("utf-8", "replace")
    info.signal_percent = parse_csq(csq)
    return info


def modemmanager_status() -> ModemInfo | None:
    """First modem known to ModemManager (Linux), or None."""
    mmcli = shutil.which("mmcli")
    if not mmcli:
        return None
    try:
        out = subprocess.run([mmcli, "-L", "-J"], capture_output=True, text=True, timeout=6)
        listing = json.loads(out.stdout or "{}")
        paths = listing.get("modem-list") or []
        if not paths:
            return None
        idx = paths[0].rstrip("/").split("/")[-1]
        out = subprocess.run([mmcli, "-m", idx, "-J"], capture_output=True, text=True, timeout=6)
        data = json.loads(out.stdout or "{}").get("modem", {})
        generic = data.get("generic", {})
        info = ModemInfo(
            port=generic.get("device", f"modem {idx}"),
            manufacturer=generic.get("manufacturer", ""),
            model=generic.get("model", ""),
            source="ModemManager",
        )
        quality = (data.get("state", {}) or {}).get("signal-quality", {})
        value = quality.get("value")
        if isinstance(value, (int, float)):
            info.signal_percent = int(value)
        return info
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def modem_status() -> dict:
    """Every modem this machine will admit to, in one report."""
    modems: list[ModemInfo] = []
    managed = modemmanager_status()
    if managed is not None:
        modems.append(managed)
    for port in find_modem_ports():
        found = query_modem(port)
        if found is not None:
            modems.append(found)
    return {
        "present": bool(modems),
        "modems": [asdict(m) for m in modems],
        "note": "" if modems else "No modem answered on this machine.",
    }

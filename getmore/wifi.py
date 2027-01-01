"""WiFi support for Get More by AArpotech1.

Finds the WiFi adapters on this machine - the wireless network it is
connected to and the networks around it - and reports them in one place,
so Get More can show the connection it is downloading over.

Detection only: Get More never joins, leaves or changes WiFi settings. It
reads. Standard library only, like the rest of Get More.
"""
from __future__ import annotations

import glob
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass


@dataclass
class WifiInfo:
    interface: str
    ssid: str = ""
    signal_percent: int | None = None
    security: str = ""
    state: str = ""
    source: str = ""

    def describe(self) -> str:
        sig = f" · signal {self.signal_percent}%" if self.signal_percent is not None else ""
        name = self.ssid or "not connected"
        return f"{self.interface}: {name}{sig}"


def _run(cmd: list[str], timeout: float = 6.0) -> str:
    """Run a read-only system command and hand back its text ('' on any failure)."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout or ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""


def parse_signal_percent(text: str) -> int | None:
    """Signal percent from text like '85%' or '85'."""
    cleaned = text.strip().rstrip("%").strip()
    if not cleaned.isdigit():
        return None
    value = int(cleaned)
    if value < 0 or value > 100:
        return None
    return value


def dbm_to_percent(dbm: int | None) -> int | None:
    """Wireless-tools dBm to percent: -100 dBm is 0%, -50 dBm is 100%."""
    if dbm is None:
        return None
    return max(0, min(100, 2 * (dbm + 100)))


# --------------------------------------------------------------------------- #
# Windows (netsh)
# --------------------------------------------------------------------------- #


def parse_netsh_interfaces(text: str) -> WifiInfo | None:
    """Read the connected network from `netsh wlan show interfaces`."""
    info: WifiInfo | None = None
    for raw in text.splitlines():
        if ":" not in raw:
            continue
        key, _, value = raw.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "name":
            info = WifiInfo(interface=value, source="netsh")
        elif key == "ssid" and value:
            if info is None:
                info = WifiInfo(interface="WiFi", source="netsh")
            info.ssid = value
        elif key == "state":
            if info is None:
                info = WifiInfo(interface="WiFi", source="netsh")
            info.state = value
        elif key == "signal":
            if info is None:
                info = WifiInfo(interface="WiFi", source="netsh")
            info.signal_percent = parse_signal_percent(value)
        elif key == "authentication":
            if info is None:
                info = WifiInfo(interface="WiFi", source="netsh")
            info.security = value
    return info


def parse_netsh_networks(text: str) -> list[WifiInfo]:
    """The SSIDs from `netsh wlan show networks`.

    netsh prints a network's authentication line after its SSID line, so the
    security is attached to the network that was just read.
    """
    networks: list[WifiInfo] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        lower = stripped.lower()
        if lower.startswith("ssid ") and ":" in stripped:
            ssid = stripped.partition(":")[2].strip()
            if ssid:
                networks.append(WifiInfo(interface="WiFi", ssid=ssid, source="netsh"))
        elif lower.startswith("authentication") and networks and ":" in stripped:
            security = stripped.partition(":")[2].strip()
            if security:
                networks[-1].security = security
    return networks


def netsh_connection() -> WifiInfo | None:
    netsh = shutil.which("netsh")
    if not netsh:
        return None
    info = parse_netsh_interfaces(_run([netsh, "wlan", "show", "interfaces"]))
    if info and not info.ssid:
        for net in parse_netsh_networks(_run([netsh, "wlan", "show", "networks", "mode=ssid"])):
            if net.ssid:
                info.ssid = net.ssid
                break
    return info


def netsh_networks() -> list[WifiInfo]:
    netsh = shutil.which("netsh")
    if not netsh:
        return []
    return parse_netsh_networks(_run([netsh, "wlan", "show", "networks", "mode=ssid"]))


# --------------------------------------------------------------------------- #
# Linux (nmcli, iw, /proc/net/wireless)
# --------------------------------------------------------------------------- #


def _split_nmcli(line: str) -> list[str]:
    """Split a -t line on unescaped colons, undoing nmcli's backslash escapes."""
    fields: list[str] = []
    current = ""
    escaped = False
    for ch in line:
        if escaped:
            current += ch
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append(current)
            current = ""
        else:
            current += ch
    fields.append(current)
    return fields


def parse_nmcli_wifi(text: str) -> tuple[WifiInfo | None, list[WifiInfo]]:
    """Read nmcli's -t wifi table: (active connection, every network)."""
    connected: WifiInfo | None = None
    networks: list[WifiInfo] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        fields = _split_nmcli(line)
        if len(fields) < 4:
            continue
        active, ssid, signal, security = fields[0], fields[1], fields[2], fields[3]
        info = WifiInfo(
            interface="wlan0",
            ssid=ssid,
            signal_percent=parse_signal_percent(signal),
            security="" if security in ("", "--") else security,
            state="connected" if active.strip().lower() in ("yes", "*", "true") else "",
            source="nmcli",
        )
        networks.append(info)
        if info.state == "connected" or connected is None:
            if info.state == "connected":
                connected = info
    return connected, networks


def nmcli_wifi() -> tuple[WifiInfo | None, list[WifiInfo]]:
    nmcli = shutil.which("nmcli")
    if not nmcli:
        return None, []
    text = _run([nmcli, "-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "device", "wifi"])
    return parse_nmcli_wifi(text)


def parse_iw_link(text: str) -> WifiInfo | None:
    """Read `iw dev <if> link` output."""
    ssid = ""
    signal: int | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.lower().startswith("ssid:"):
            ssid = line.partition(":")[2].strip()
        elif line.lower().startswith("signal:"):
            body = line.partition(":")[2].strip().split()[0]
            if body.lstrip("-").isdigit():
                signal = dbm_to_percent(int(body))
        elif line.lower().startswith("connected to"):
            ssid = ssid or ""
    if not ssid:
        return None
    return WifiInfo(interface="wlan0", ssid=ssid, signal_percent=signal, state="connected", source="iw")


def iw_connection() -> WifiInfo | None:
    iwgetid = shutil.which("iwgetid")
    if iwgetid:
        ssid = _run([iwgetid, "-r"]).strip()
        if ssid:
            info = WifiInfo(interface="wlan0", ssid=ssid, state="connected", source="iwgetid")
            iw = shutil.which("iw")
            if iw:
                link = parse_iw_link(_run([iw, "dev", "wlan0", "link"]))
                if link and link.signal_percent is not None:
                    info.signal_percent = link.signal_percent
            return info
    return None


def wireless_interfaces() -> list[str]:
    """Wireless interface names this machine knows about."""
    names: list[str] = []
    try:
        with open("/proc/net/wireless", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh.readlines()[2:]:
                name = line.split(":", 1)[0].strip()
                if name:
                    names.append(name)
    except OSError:
        pass
    if not names:
        names = [p.rsplit("/", 1)[-1] for p in sorted(glob.glob("/sys/class/net/*/wireless"))]
    return names


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


def wifi_status() -> dict:
    """Every WiFi adapter, connection and network, in one report."""
    connection: WifiInfo | None = None
    networks: list[WifiInfo] = []

    if sys.platform.startswith("win"):
        connection = netsh_connection()
        networks = netsh_networks()
    else:
        connection, networks = nmcli_wifi()
        if connection is None:
            connection = iw_connection()
        for name in wireless_interfaces():
            if connection is not None:
                connection.interface = name
            else:
                connection = WifiInfo(interface=name, state="disconnected", source="sysfs")
            break

    present = bool(connection or networks or (not sys.platform.startswith("win") and wireless_interfaces()))
    return {
        "present": present,
        "connection": asdict(connection) if connection else None,
        "networks": [asdict(n) for n in networks],
        "note": "" if present else "No WiFi adapter answered on this machine.",
    }

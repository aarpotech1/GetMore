"""Packet analyzer: live view of every request and connection Get More makes."""
from __future__ import annotations

import json
import threading
import time
from collections import deque


class PacketAnalyzer:
    """Records the HTTP exchanges and byte flows of the downloads.

    It is a passive inspector of Get More's own traffic: every connection is
    logged with its request line and headers, the response status and headers,
    and the number of bytes that flowed over it. The GUI shows this live, and
    the log can be exported as JSON or plain text.
    """

    def __init__(self, max_events: int = 1000):
        self._lock = threading.Lock()
        self._events: deque[dict] = deque(maxlen=max_events)
        self._connections: dict[int, dict] = {}
        self._next_id = 1
        self._bytes_in = 0
        self._bytes_out = 0
        self._history: deque[tuple[float, float]] = deque(maxlen=120)
        self._last_sample_time = time.monotonic()
        self._last_bytes_in = 0
        self._last_bytes_out = 0
        self._peak_bps = 0.0

    # -- recording --------------------------------------------------------- #

    def open_connection(self, url: str, method: str = "GET", headers: dict | None = None) -> int:
        with self._lock:
            cid = self._next_id
            self._next_id += 1
            conn = {
                "id": cid,
                "url": url,
                "method": method,
                "request_headers": dict(headers or {}),
                "status": None,
                "response_headers": {},
                "length": None,
                "bytes": 0,
                "opened": time.time(),
                "closed": None,
                "note": "",
            }
            self._connections[cid] = conn
            self._bytes_out += len(method) + len(url) + sum(
                len(k) + len(str(v)) for k, v in (headers or {}).items()
            )
            self._log("request", f"{method} {url}", conn)
        return cid

    def response(self, cid: int, status: int | None, headers: dict | None = None) -> None:
        with self._lock:
            conn = self._connections.get(cid)
            if not conn:
                return
            conn["status"] = status
            conn["response_headers"] = dict(headers or {})
            length = conn["response_headers"].get("Content-Length")
            if length and str(length).isdigit():
                conn["length"] = int(length)
            self._log("response", f"HTTP {status} {conn['url']}", conn)

    def add_bytes(self, cid: int, count: int) -> None:
        if count <= 0:
            return
        with self._lock:
            conn = self._connections.get(cid)
            if conn:
                conn["bytes"] += count
            self._bytes_in += count

    def close_connection(self, cid: int, note: str = "") -> None:
        with self._lock:
            conn = self._connections.get(cid)
            if conn and conn["closed"] is None:
                conn["closed"] = time.time()
                conn["note"] = note
                self._log("close", note or "closed", conn)

    def note(self, message: str) -> None:
        with self._lock:
            self._log("note", message, None)

    def _log(self, kind: str, message: str, conn: dict | None) -> None:
        self._events.append(
            {
                "time": time.strftime("%H:%M:%S", time.localtime()),
                "kind": kind,
                "message": message,
                "connection": conn["id"] if conn else None,
            }
        )

    # -- metering ---------------------------------------------------------- #

    def sample(self) -> tuple[float, float]:
        """Called regularly: returns (in_bps, out_bps) over the last interval."""
        with self._lock:
            now = time.monotonic()
            dt = max(now - self._last_sample_time, 1e-6)
            in_bps = (self._bytes_in - self._last_bytes_in) / dt
            out_bps = (self._bytes_out - self._last_bytes_out) / dt
            self._last_bytes_in = self._bytes_in
            self._last_bytes_out = self._bytes_out
            self._last_sample_time = now
            self._history.append((now, in_bps))
            self._peak_bps = max(self._peak_bps, in_bps)
            return in_bps, out_bps

    # -- reporting --------------------------------------------------------- #

    def connections(self) -> list[dict]:
        with self._lock:
            return [dict(c, request_headers=dict(c["request_headers"]), response_headers=dict(c["response_headers"]))
                    for c in list(self._connections.values())[-200:]]

    def events(self, limit: int = 200) -> list[dict]:
        with self._lock:
            return list(self._events)[-limit:]

    def stats(self) -> dict:
        with self._lock:
            active = sum(1 for c in self._connections.values() if c["closed"] is None)
            return {
                "bytes_in": self._bytes_in,
                "bytes_out": self._bytes_out,
                "connections": len(self._connections),
                "active": active,
                "peak_bps": self._peak_bps,
                "history": [bps for _, bps in self._history],
            }

    def export(self, path: str, fmt: str = "json") -> str:
        with self._lock:
            data = {
                "app": "Get More",
                "exported": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stats": {
                    "bytes_in": self._bytes_in,
                    "bytes_out": self._bytes_out,
                    "connections": len(self._connections),
                    "peak_bps": self._peak_bps,
                },
                "connections": list(self._connections.values()),
                "events": list(self._events),
            }
        if fmt == "json":
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f"Get More packet log — {data['exported']}\n")
                for ev in data["events"]:
                    conn = ev["connection"] if ev["connection"] is not None else "-"
                    fh.write(f"[{ev['time']}] #{conn} {ev['kind']}: {ev['message']}\n")
                fh.write("\nConnections:\n")
                for conn in data["connections"]:
                    fh.write(
                        f"#{conn['id']} {conn['method']} {conn['url']} -> {conn['status']} "
                        f"({conn['bytes']} bytes received)\n"
                    )
                fh.write("\nRequests and response headers:\n")
                for conn in data["connections"]:
                    fh.write(f"\n#{conn['id']} {conn['method']} {conn['url']}\n")
                    for key, value in conn["request_headers"].items():
                        fh.write(f"  > {key}: {value}\n")
                    if conn["status"] is not None:
                        fh.write(f"  < HTTP {conn['status']}\n")
                    for key, value in conn["response_headers"].items():
                        fh.write(f"  < {key}: {value}\n")
        return path

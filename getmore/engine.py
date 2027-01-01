"""Get More — a segmented, resumable download engine.

Part of Get More by AArpotech1.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

APP_NAME = "Get More"
AUTHOR = "AArpotech1"
VERSION = "1.1.0"
USER_AGENT = f"GetMore/{VERSION} (+{AUTHOR})"

CHUNK = 64 * 1024
MIN_SEGMENT_BYTES = 128 * 1024
STATE_SUFFIX = ".gmore.json"
RECEIPT_SUFFIX = ".receipt.json"
TIMEOUT = 60.0


class DownloadError(Exception):
    """Raised when a download cannot be completed."""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


# --------------------------------------------------------------------------- #
# Bandwidth limiting
# --------------------------------------------------------------------------- #


class BandwidthLimiter:
    """Shared token scheduler for all segments. Rate 0 means unlimited."""

    def __init__(self, rate_bps: float = 0.0):
        self._lock = threading.Lock()
        self._rate = max(0.0, float(rate_bps))
        self._next = 0.0

    @property
    def rate(self) -> float:
        with self._lock:
            return self._rate

    def set_rate(self, rate_bps: float) -> None:
        with self._lock:
            self._rate = max(0.0, float(rate_bps))
            self._next = 0.0

    def chunk_size(self) -> int:
        rate = self.rate
        if rate <= 0:
            return CHUNK
        # Keep bursts small enough that the cap feels smooth, not choppy.
        return int(min(CHUNK, max(4096, rate / 20)))

    def consume(self, n: int, stop: threading.Event | None = None) -> None:
        with self._lock:
            rate = self._rate
            if rate <= 0:
                return
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + n / rate
            delay = start - now
        if delay > 0:
            if stop is not None:
                stop.wait(delay)
            else:
                time.sleep(delay)


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #


def _request(url: str, headers: dict[str, str] | None = None, method: str | None = None):
    merged = {"User-Agent": USER_AGENT}
    if headers:
        merged.update(headers)
    return urllib.request.Request(url, headers=merged, method=method)


def default_filename(url: str) -> str:
    """Best-effort filename from a URL."""
    parsed = urllib.parse.urlsplit(url)
    name = urllib.parse.unquote(os.path.basename(parsed.path.rstrip("/")))
    if not name:
        name = f"{parsed.netloc or 'download'}.bin".replace(":", "_")
    # Strip characters that are illegal on Windows.
    return "".join(c if c not in '<>:"/\\|?*' and ord(c) >= 32 else "_" for c in name)


def probe(url: str, timeout: float = TIMEOUT) -> dict:
    """Find out the size, ETag and range support of a URL."""
    info: dict = {"total": None, "etag": None, "ranges": False}
    try:
        with urllib.request.urlopen(
            _request(url, {"Range": "bytes=0-0"}), timeout=timeout
        ) as resp:
            info["etag"] = resp.headers.get("ETag")
            if resp.status == 206:
                content_range = resp.headers.get("Content-Range", "")
                tail = content_range.rsplit("/", 1)[-1].strip()
                if tail.isdigit():
                    info["total"] = int(tail)
                info["ranges"] = True
            else:
                length = resp.headers.get("Content-Length")
                if length and length.isdigit():
                    info["total"] = int(length)
                info["ranges"] = False
    except urllib.error.HTTPError as exc:
        raise DownloadError(
            f"HTTP {exc.code} {exc.reason} for {url}", transient=exc.code >= 500
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise DownloadError(f"Cannot reach {url}: {reason}", transient=True) from exc
    return info


def sha256_file(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            hasher.update(chunk)
    return hasher.hexdigest()


# --------------------------------------------------------------------------- #
# Download
# --------------------------------------------------------------------------- #


@dataclass
class Segment:
    start: int
    next: int
    end: int  # inclusive; -1 when the total length is unknown

    @property
    def done(self) -> int:
        return max(0, self.next - self.start)

    @property
    def finished(self) -> bool:
        return self.end >= 0 and self.next > self.end


class Download:
    """One resumable, optionally multi-segment download to a local file.

    The file is written in place and its progress is checkpointed to
    ``<dest>.gmore.json`` every half second. Calling ``run()`` again — after a
    pause, a network drop, or an application restart — picks up where it
    stopped, so downloads auto-resume.
    """

    def __init__(
        self,
        url: str,
        dest: str,
        segments: int = 4,
        limiter: BandwidthLimiter | None = None,
        max_retries: int = 5,
        analyzer=None,
    ):
        self.url = url
        self.dest = dest
        self.max_segments = max(1, int(segments))
        self.limiter = limiter or BandwidthLimiter()
        self.max_retries = max(0, int(max_retries))
        self.analyzer = analyzer
        self.state_path = dest + STATE_SUFFIX
        self.receipt_path = dest + RECEIPT_SUFFIX

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._cancel = False
        self._restarted = False
        self._status = "queued"
        self._error: str | None = None
        self._total: int | None = None
        self._etag: str | None = None
        self._ranges = False
        self._segments: list[Segment] = []
        self._digest: str | None = None
        self._last_save = 0.0

    # -- public API -------------------------------------------------------- #

    def run(self) -> None:
        """Download until finished, paused or cancelled. Blocks the caller."""
        self._stop.clear()
        self._cancel = False
        try:
            self._prepare()
            if self._total == 0:
                self._finish()
                return
            self._status = "downloading"
            attempt = 0
            while True:
                self._abort.clear()
                self._run_workers()
                if self._stop.is_set() or self._done():
                    break
                self._error = self._error or "connection lost"
                if attempt >= self.max_retries:
                    self._status = "error"
                    self._save_state(force=True)
                    return
                attempt += 1
                self._status = "retrying"
                self._save_state(force=True)
                if self._stop.wait(min(30.0, 2.0 * attempt)):
                    self._save_state(force=True)
                    self._status = "paused"
                    return
                self._error = None
                self._status = "downloading"

            if self._stop.is_set():
                if self._cancel:
                    self._cleanup()
                    self._status = "cancelled"
                else:
                    self._save_state(force=True)
                    self._status = "paused"
                return
            self._finish()
        except DownloadError as exc:
            self._error = str(exc)
            self._status = "error"
            self._save_state(force=True)
        except Exception as exc:  # noqa: BLE001 - surfaced through snapshot()
            self._error = f"{type(exc).__name__}: {exc}"
            self._status = "error"
            self._save_state(force=True)

    def pause(self) -> None:
        self._stop.set()

    def cancel(self) -> None:
        self._cancel = True
        self._stop.set()

    def snapshot(self) -> dict:
        with self._lock:
            done = sum(seg.done for seg in self._segments)
            return {
                "url": self.url,
                "dest": self.dest,
                "name": os.path.basename(self.dest),
                "done": done,
                "total": self._total,
                "status": self._status,
                "error": self._error,
                "digest": self._digest,
                "receipt": self.receipt_path if self._digest else None,
                "segments": len(self._segments),
            }

    # -- internals --------------------------------------------------------- #

    def _done(self) -> bool:
        return all(seg.finished or seg.end < 0 for seg in self._segments)

    def _prepare(self) -> None:
        state = self._load_state()
        if state and state.get("url") == self.url and os.path.exists(self.dest):
            self._total = state["total"]
            self._etag = state.get("etag")
            self._ranges = bool(state.get("ranges"))
            self._segments = [Segment(s, n, e) for s, n, e in state["segments"]]
            self._fix_open_segments()
            return

        os.makedirs(os.path.dirname(os.path.abspath(self.dest)), exist_ok=True)
        info = probe(self.url)
        self._total = info["total"]
        self._etag = info["etag"]
        self._ranges = info["ranges"]

        if self._total is not None and self._ranges and self._total >= MIN_SEGMENT_BYTES * 2:
            count = min(self.max_segments, max(1, self._total // MIN_SEGMENT_BYTES))
            size = self._total // count
            segs = []
            for i in range(count):
                start = i * size
                end = self._total - 1 if i == count - 1 else (i + 1) * size - 1
                segs.append(Segment(start, start, end))
            self._segments = segs
        else:
            end = self._total - 1 if self._total is not None else -1
            self._segments = [Segment(0, 0, end)]

        with open(self.dest, "wb") as fh:
            if self._total:
                fh.truncate(self._total)
        self._save_state(force=True)

    def _fix_open_segments(self) -> None:
        truncated = False
        for seg in self._segments:
            if seg.end < 0 and seg.next > 0:
                # An unknown-length stream cannot be resumed mid-file: restart it.
                seg.next = 0
                truncated = True
            if seg.next < seg.start:
                seg.next = seg.start
            if seg.end >= 0 and seg.next > seg.end + 1:
                seg.next = seg.end + 1
        if truncated:
            with open(self.dest, "wb") as fh:
                if self._total:
                    fh.truncate(self._total)

    def _run_workers(self) -> None:
        restart = threading.Event()
        while True:
            threads = [
                threading.Thread(target=self._worker, args=(seg, restart), daemon=True)
                for seg in self._segments
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            if not restart.is_set():
                return
            if self._stop.is_set() or self._restarted:
                return
            # The server started ignoring Range requests: fall back to one stream.
            self._restarted = True
            self._ranges = False
            end = self._total - 1 if self._total is not None else -1
            self._segments = [Segment(0, 0, end)]
            with open(self.dest, "wb") as fh:
                if self._total:
                    fh.truncate(self._total)
            self._save_state(force=True)
            restart.clear()

    def _worker(self, seg: Segment, restart: threading.Event) -> None:
        if seg.finished:
            return
        headers: dict[str, str] = {}
        if self._ranges and seg.end >= 0:
            headers["Range"] = f"bytes={seg.next}-{seg.end}"
            if self._etag:
                headers["If-Range"] = self._etag

        pos = seg.next
        cid = None
        if self.analyzer is not None:
            cid = self.analyzer.open_connection(self.url, "GET", headers)
        try:
            resp = urllib.request.urlopen(_request(self.url, headers), timeout=TIMEOUT)
            with resp:
                status = getattr(resp, "status", None) or resp.getcode()
                if self.analyzer is not None and cid is not None:
                    self.analyzer.response(cid, status, dict(resp.headers.items()))
                if self._ranges and seg.end >= 0 and status == 200:
                    # Range ignored: the whole body came back.
                    restart.set()
                    return
                with open(self.dest, "r+b") as fh:
                    fh.seek(pos)
                    while not self._stop.is_set() and not self._abort.is_set():
                        want = self.limiter.chunk_size()
                        if seg.end >= 0:
                            remaining = seg.end - pos + 1
                            if remaining <= 0:
                                break
                            want = min(want, remaining)
                        chunk = resp.read(want)
                        if not chunk:
                            if seg.end >= 0 and pos <= seg.end:
                                raise DownloadError("connection closed mid-download", transient=True)
                            break
                        fh.write(chunk)
                        pos += len(chunk)
                        seg.next = pos
                        if self.analyzer is not None and cid is not None:
                            self.analyzer.add_bytes(cid, len(chunk))
                        self._save_state()
                        self.limiter.consume(len(chunk), self._stop)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and not self._stop.is_set():
                restart.set()
                return
            self._fail(f"HTTP {exc.code} {exc.reason}", transient=exc.code >= 500)
        except DownloadError as exc:
            self._fail(str(exc), transient=exc.transient)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if not self._stop.is_set():
                reason = getattr(exc, "reason", exc)
                self._fail(f"Network error: {reason}", transient=True)
        finally:
            if self.analyzer is not None and cid is not None:
                self.analyzer.close_connection(cid, "" if seg.finished else "interrupted")

    def _fail(self, message: str, transient: bool) -> None:
        if not transient:
            self.max_retries = 0
            self._error = message
        elif self._error is None:
            self._error = message
        self._save_state(force=True)
        self._abort.set()

    def _finish(self) -> None:
        self._status = "verifying"
        self._digest = sha256_file(self.dest)
        size = os.path.getsize(self.dest)
        receipt = {
            "app": APP_NAME,
            "author": AUTHOR,
            "version": VERSION,
            "url": self.url,
            "file": os.path.basename(self.dest),
            "path": os.path.abspath(self.dest),
            "size": size,
            "sha256": self._digest,
            "etag": self._etag,
            "segments": len(self._segments),
            "completed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with open(self.receipt_path, "w", encoding="utf-8") as fh:
            json.dump(receipt, fh, indent=2)
        try:
            os.remove(self.state_path)
        except FileNotFoundError:
            pass
        self._error = None
        self._status = "complete"

    def _cleanup(self) -> None:
        for path in (self.dest, self.state_path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def _save_state(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_save < 0.5:
            return
        self._last_save = now
        state = {
            "url": self.url,
            "total": self._total,
            "etag": self._etag,
            "ranges": self._ranges,
            "segments": [[s.start, s.next, s.end] for s in self._segments],
        }
        tmp = f"{self.state_path}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def _load_state(self) -> dict | None:
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(state, dict) or not state.get("segments"):
            return None
        try:
            state["total"] = None if state.get("total") is None else int(state["total"])
            state["segments"] = [tuple(int(v) for v in s) for s in state["segments"]]
        except (TypeError, ValueError):
            return None
        if any(len(s) != 3 for s in state["segments"]):
            return None
        return state

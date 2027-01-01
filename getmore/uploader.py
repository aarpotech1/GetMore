"""Upload finished files to the Arpotec server and record receipts."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .engine import APP_NAME, AUTHOR, USER_AGENT


class UploadError(Exception):
    pass


class _MultipartBody:
    """Streams a multipart/form-data body without loading the file into memory."""

    def __init__(self, path: str, field: str = "file"):
        self._path = path
        self._name = os.path.basename(path)
        boundary = f"----GetMore{int(time.time() * 1000)}"
        self._header = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field}"; filename="{self._name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        self._trailer = f"\r\n--{boundary}--\r\n".encode()
        self._offset = 0
        self._file: object | None = None
        self._size = os.path.getsize(path)
        self.content_length = len(self._header) + self._size + len(self._trailer)

    def __enter__(self):
        self._file = open(self._path, "rb")
        return self

    def __exit__(self, *exc):
        if self._file:
            self._file.close()

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.content_length - self._offset
        n = min(n, self.content_length - self._offset)
        if n <= 0:
            return b""
        out = bytearray()
        header_len = len(self._header)
        trailer_len = len(self._trailer)
        while len(out) < n:
            pos = self._offset + len(out)
            if pos < header_len:
                part = self._header[pos : pos + (n - len(out))]
            elif pos < header_len + self._size:
                self._file.seek(pos - header_len)
                part = self._file.read(min(n - len(out), header_len + self._size - pos))
            else:
                tpos = pos - header_len - self._size
                part = self._trailer[tpos : tpos + (n - len(out))]
            if not part:
                break
            out.extend(part)
        self._offset += len(out)
        return bytes(out)


def upload_file(
    path: str,
    server_url: str,
    token: str | None = None,
    method: str = "POST",
    timeout: float = 600.0,
    on_progress=None,
) -> dict:
    """Upload ``path`` to the Arpotec server.

    POST sends multipart/form-data to ``server_url`` as given.
    PUT streams the raw file to ``server_url/<encoded filename>``.

    Returns a dict with the server status and response body text.
    """
    if not server_url:
        raise UploadError("No Arpotec server address configured")
    method = method.upper()
    if method not in ("POST", "PUT"):
        raise UploadError(f"Unsupported upload method: {method}")

    headers = {"User-Agent": f"{USER_AGENT} uploader"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    size = os.path.getsize(path)
    if method == "PUT":
        target = f"{server_url.rstrip('/')}/{urllib.parse.quote(os.path.basename(path))}"
        headers["Content-Type"] = "application/octet-stream"
        headers["Content-Length"] = str(size)
        headers["Content-Disposition"] = (
            f"attachment; filename*=UTF-8''{urllib.parse.quote(os.path.basename(path))}"
        )
        body_factory = lambda: open(path, "rb")  # noqa: E731
    else:
        target = server_url
        headers["Content-Type"] = "multipart/form-data"
        body_factory = lambda: _MultipartBody(path)  # noqa: E731

    try:
        if method == "PUT":
            with open(path, "rb") as fh:
                req = urllib.request.Request(target, data=fh, headers=headers, method="PUT")
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return _read_response(resp, size, on_progress)
        with _MultipartBody(path) as body:
            headers["Content-Length"] = str(body.content_length)
            req = urllib.request.Request(target, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _read_response(resp, body.content_length, on_progress)
    except urllib.error.HTTPError as exc:
        detail = exc.read(500).decode("utf-8", errors="replace")
        raise UploadError(f"Server said HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise UploadError(f"Cannot reach Arpotec server: {exc.reason}") from exc


def _read_response(resp, total: int, on_progress) -> dict:
    started = time.monotonic()
    chunks = bytearray()
    read = 0
    while chunk := resp.read(64 * 1024):
        read += len(chunk)
        if len(chunks) < 8192:
            chunks.extend(chunk)
        if on_progress:
            elapsed = max(time.monotonic() - started, 1e-6)
            on_progress(read, total, read / elapsed)
    return {
        "status": resp.status,
        "url": resp.geturl(),
        "body": bytes(chunks).decode("utf-8", errors="replace"),
    }


def write_upload_receipt(receipt_path: str, upload: dict) -> str:
    """Fold the upload result into the file's receipt JSON."""
    try:
        with open(receipt_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {"app": APP_NAME, "author": AUTHOR}
    data["upload"] = {
        "server": upload.get("url"),
        "status": upload.get("status"),
        "body": upload.get("body", "")[:4000],
        "uploaded": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(receipt_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    return receipt_path

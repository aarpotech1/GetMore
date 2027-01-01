"""Tests for the Get More download engine, uploader, link browser and analyzer."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from getmore.analyzer import PacketAnalyzer  # noqa: E402
from getmore.clipwatch import ClipboardLinkCatcher, download_link_from_text  # noqa: E402
from getmore.engine import BandwidthLimiter, Download, default_filename, sha256_file  # noqa: E402
from getmore.linkscan import fetch_links, is_media_link  # noqa: E402
from getmore.uploader import upload_file  # noqa: E402

PAYLOAD = os.urandom(400 * 1024 + 1234)
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()
HTML_PAGE = (
    "<html><head><title>Deep Space Archive</title></head><body>"
    '<a href="/files/movie.mp4">movie</a>'
    '<a href="https://example.com/report.pdf">report</a>'
    '<a href="#top">top</a><a href="javascript:void(0)">x</a>'
    '<img src="/img/stars.png">'
    "</body></html>"
).encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    range_support = True
    uploads: list[dict] = []
    send_bytes: bytes = PAYLOAD

    def log_message(self, *args):  # silence test output
        pass

    def _range(self):
        header = self.headers.get("Range")
        if not self.range_support or not header or not header.startswith("bytes="):
            return None
        first, _, last = header[6:].partition("-")
        start = int(first) if first else 0
        end = int(last) if last else len(self.send_bytes) - 1
        return start, min(end, len(self.send_bytes) - 1)

    def do_GET(self):
        if self.path == "/page":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(HTML_PAGE)))
            self.end_headers()
            self.wfile.write(HTML_PAGE)
            return
        rng = self._range()
        if rng and rng[0] >= len(self.send_bytes):
            self.send_response(416)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if rng:
            start, end = rng
            body = self.send_bytes[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.send_bytes)}")
        else:
            body = self.send_bytes
            self.send_response(200)
        self.send_header("ETag", '"v1"')
        self.send_header("Accept-Ranges", "bytes" if self.range_support else "none")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        Handler.uploads.append({"headers": dict(self.headers), "body": body})
        reply = json.dumps({"ok": True, "size": len(body)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_PUT = do_POST


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        Handler.range_support = True
        Handler.uploads = []
        Handler.send_bytes = PAYLOAD

    def tearDown(self):
        self.tmp.cleanup()

    def url(self, path="/file.bin"):
        return f"http://127.0.0.1:{self.port}{path}"


class EngineTests(ServerTestCase):
    def test_segmented_download_and_receipt(self):
        dest = self.dir / "file.bin"
        dl = Download(self.url(), str(dest), segments=4)
        dl.run()
        snap = dl.snapshot()
        self.assertEqual(snap["status"], "complete", snap.get("error"))
        self.assertEqual(dest.read_bytes(), PAYLOAD)
        self.assertEqual(snap["digest"], PAYLOAD_SHA)
        self.assertGreaterEqual(snap["segments"], 2)
        receipt = json.loads(Path(snap["receipt"]).read_text())
        self.assertEqual(receipt["sha256"], PAYLOAD_SHA)
        self.assertEqual(receipt["size"], len(PAYLOAD))
        self.assertEqual(receipt["author"], "AArpotech1")
        self.assertFalse(os.path.exists(str(dest) + ".gmore.json"))

    def test_server_without_range_still_completes(self):
        Handler.range_support = False
        dest = self.dir / "plain.bin"
        dl = Download(self.url(), str(dest), segments=4)
        dl.run()
        snap = dl.snapshot()
        self.assertEqual(snap["status"], "complete", snap.get("error"))
        self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_pause_then_resume_auto(self):
        dest = self.dir / "slow.bin"
        limiter = BandwidthLimiter(120 * 1024)  # 120 KB/s keeps it alive mid-way
        dl = Download(self.url(), str(dest), segments=2, limiter=limiter)
        thread = threading.Thread(target=dl.run, daemon=True)
        thread.start()
        time.sleep(0.4)
        dl.pause()
        thread.join(timeout=10)
        snap = dl.snapshot()
        self.assertEqual(snap["status"], "paused")
        self.assertTrue(os.path.exists(str(dest) + ".gmore.json"))
        partial = snap["done"]
        self.assertGreater(partial, 0)
        self.assertLess(partial, len(PAYLOAD))

        limiter.set_rate(0)
        dl.run()  # picks up from the checkpoint
        snap = dl.snapshot()
        self.assertEqual(snap["status"], "complete", snap.get("error"))
        self.assertEqual(dest.read_bytes(), PAYLOAD)
        self.assertEqual(sha256_file(str(dest)), PAYLOAD_SHA)

    def test_bandwidth_cap_limits_speed(self):
        Handler.send_bytes = b"x" * (64 * 1024)
        dest = self.dir / "capped.bin"
        limiter = BandwidthLimiter(64 * 1024)
        dl = Download(self.url(), str(dest), segments=1, limiter=limiter)
        started = time.monotonic()
        dl.run()
        elapsed = time.monotonic() - started
        self.assertEqual(dl.snapshot()["status"], "complete")
        self.assertGreaterEqual(elapsed, 0.8)

    def test_analyzer_records_connections_and_bytes(self):
        analyzer = PacketAnalyzer()
        dest = self.dir / "seen.bin"
        dl = Download(self.url(), str(dest), segments=3, analyzer=analyzer)
        dl.run()
        stats = analyzer.stats()
        self.assertEqual(dl.snapshot()["status"], "complete")
        self.assertGreaterEqual(stats["connections"], 1)
        self.assertEqual(stats["bytes_in"], len(PAYLOAD))
        exported = analyzer.export(str(self.dir / "log.json"))
        data = json.loads(Path(exported).read_text())
        self.assertEqual(data["stats"]["bytes_in"], len(PAYLOAD))
        text_log = analyzer.export(str(self.dir / "log.txt"), "txt")
        self.assertIn("GET", Path(text_log).read_text())

    def test_default_filename_sanitizes(self):
        self.assertEqual(default_filename("https://x.test/a/b%20c.zip?x=1"), "b c.zip")
        self.assertNotIn(":", default_filename("https://x.test/"))


class LinkBrowserTests(ServerTestCase):
    def test_fetch_links_resolves_and_filters(self):
        title, links = fetch_links(self.url("/page"))
        self.assertEqual(title, "Deep Space Archive")
        self.assertIn(f"http://127.0.0.1:{self.port}/files/movie.mp4", links)
        self.assertIn("https://example.com/report.pdf", links)
        self.assertTrue(is_media_link("https://example.com/a.mkv"))
        self.assertFalse(is_media_link("https://example.com/a.html"))


class UploadTests(ServerTestCase):
    def test_multipart_post_reaches_server(self):
        path = self.dir / "upload.bin"
        path.write_bytes(b"hello arpotec")
        result = upload_file(str(path), self.url("/upload"), token="secret", method="POST")
        self.assertEqual(result["status"], 200)
        self.assertEqual(len(Handler.uploads), 1)
        sent = Handler.uploads[0]
        self.assertEqual(sent["headers"].get("Authorization"), "Bearer secret")
        self.assertIn(b"hello arpotec", sent["body"])
        self.assertIn(b'filename="upload.bin"', sent["body"])

    def test_put_streams_raw_body(self):
        path = self.dir / "put.bin"
        path.write_bytes(b"raw payload")
        result = upload_file(str(path), self.url("/upload"), method="PUT")
        self.assertEqual(result["status"], 200)
        self.assertEqual(Handler.uploads[0]["body"], b"raw payload")


class ClipboardCatcherTests(unittest.TestCase):
    def test_only_direct_download_links_are_recognized(self):
        self.assertEqual(
            download_link_from_text("  https://example.com/files/movie.mkv?x=1 \n"),
            "https://example.com/files/movie.mkv?x=1",
        )
        self.assertIsNone(download_link_from_text("https://example.com/news/article"))
        self.assertIsNone(download_link_from_text("https://example.com/a.zip and notes"))
        self.assertIsNone(download_link_from_text("ftp://example.com/a.zip"))
        self.assertIsNone(download_link_from_text("just some words"))
        self.assertIsNone(download_link_from_text(""))
        self.assertIsNone(download_link_from_text(None))

    def test_seeded_clipboard_is_not_offered(self):
        catcher = ClipboardLinkCatcher()
        catcher.note_seen("https://example.com/a.zip")
        self.assertIsNone(catcher.poll("https://example.com/a.zip", set()))

    def test_offer_once_then_ignore_duplicates(self):
        catcher = ClipboardLinkCatcher()
        url = "https://example.com/a.zip"
        self.assertEqual(catcher.poll(url, set()), ("offer", url))
        self.assertIsNone(catcher.poll(url, set()))
        self.assertIsNone(catcher.poll(url, {url}))

    def test_known_and_own_copies_are_ignored(self):
        catcher = ClipboardLinkCatcher()
        self.assertIsNone(catcher.poll("https://example.com/a.zip", {"https://example.com/a.zip"}))
        digest = "ab" * 32
        catcher.note_own_copy(digest)
        self.assertIsNone(catcher.poll(digest, set()))
        # A new link still gets offered after an ignored one.
        url = "https://example.com/b.mp4"
        self.assertEqual(catcher.poll(url, set()), ("offer", url))

    def test_remember_choice_applies_to_later_links(self):
        catcher = ClipboardLinkCatcher()
        catcher.remember_choice(True)
        self.assertEqual(
            catcher.poll("https://example.com/a.zip", set()), ("auto_add", "https://example.com/a.zip")
        )
        catcher.remember_choice(False)
        self.assertEqual(
            catcher.poll("https://example.com/b.zip", set()), ("auto_ignore", "https://example.com/b.zip")
        )


class ShadowZipVendorTests(unittest.TestCase):
    def test_vendored_subzero_is_importable(self):
        from getmore.shadow_zip import cli

        args = cli.parse_args(["--backend", "lvm", "--source", "vg0/root", "--output", "/tmp/x.7z"])
        self.assertFalse(args.execute)


if __name__ == "__main__":
    unittest.main()

"""Link browser: fetch a web page and pull out the links worth downloading."""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .engine import USER_AGENT

MEDIA_EXTENSIONS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".img", ".dmg",
    ".exe", ".msi", ".deb", ".rpm", ".apk", ".appimage", ".bin",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".mp3", ".flac", ".wav", ".ogg",
    ".pdf", ".epub", ".mobi", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".psd",
    ".json", ".csv", ".xml", ".sql", ".py", ".js", ".css", ".txt", ".md",
}

MAX_PAGE_BYTES = 2 * 1024 * 1024


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag in ("a", "area") and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag in ("img", "video", "audio", "source", "embed") and attrs.get("src"):
            self.links.append(attrs["src"])
        elif tag == "link" and attrs.get("href") and attrs.get("rel") == "enclosure":
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data.strip()


def is_media_link(url: str) -> bool:
    path = urllib.parse.urlsplit(url).path.lower()
    for ext in MEDIA_EXTENSIONS:
        if path.endswith(ext):
            return True
    return False


def fetch_links(page_url: str, timeout: float = 20.0) -> tuple[str, list[str]]:
    """Return (page title, absolute links found on the page), de-duplicated."""
    if not page_url.lower().startswith(("http://", "https://")):
        page_url = "https://" + page_url
    req = urllib.request.Request(page_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_PAGE_BYTES)
            charset = resp.headers.get_content_charset() or "utf-8"
            final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Cannot reach page: {exc.reason}") from exc

    parser = _LinkParser()
    try:
        parser.feed(raw.decode(charset, errors="replace"))
    except Exception:  # noqa: BLE001 - malformed HTML should not kill the scan
        pass

    seen: set[str] = set()
    links: list[str] = []
    for href in parser.links:
        href = href.strip()
        if not href or href.startswith(("javascript:", "mailto:", "data:", "#")):
            continue
        absolute = urllib.parse.urljoin(final_url, href)
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)
    return parser.title.strip() or final_url, links

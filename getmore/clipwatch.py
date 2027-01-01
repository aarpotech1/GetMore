"""Clipboard link catcher: offers to queue direct download links copied to the clipboard."""
from __future__ import annotations

import urllib.parse

from .linkscan import is_media_link

MAX_LENGTH = 2048


def download_link_from_text(text: str | None) -> str | None:
    """Return the URL if text is exactly one http(s) link to a file or media item."""
    if not text:
        return None
    candidate = text.strip()
    if not candidate or len(candidate) > MAX_LENGTH:
        return None
    if any(ch.isspace() for ch in candidate):
        return None
    if not candidate.lower().startswith(("http://", "https://")):
        return None
    if not urllib.parse.urlsplit(candidate).netloc:
        return None
    if not is_media_link(candidate):
        return None
    return candidate


class ClipboardLinkCatcher:
    """Decides when a clipboard copy is a new download link worth offering."""

    def __init__(self) -> None:
        self._last_text: str | None = None
        self._own_copies: set[str] = set()
        self._offered: set[str] = set()
        self.remember: bool | None = None  # session choice: True = always add, False = never

    def note_seen(self, text: str | None) -> None:
        """Record text already on the clipboard before watching began."""
        self._last_text = text

    def note_own_copy(self, text: str) -> None:
        """Remember that Get More itself put text on the clipboard, so it is ignored."""
        self._own_copies.add(text.strip())
        self._last_text = text

    def remember_choice(self, add: bool) -> None:
        """Apply the user's choice to every link copied for the rest of the session."""
        self.remember = add

    def poll(self, text: str | None, known_urls: set[str]) -> tuple[str, str] | None:
        """Classify new clipboard text.

        Returns None, or (action, url) where action is "offer", "auto_add" or "auto_ignore".
        """
        if text is None or text == self._last_text:
            return None
        self._last_text = text
        if text.strip() in self._own_copies:
            return None
        url = download_link_from_text(text)
        if url is None:
            return None
        if url in known_urls or url in self._offered:
            return None
        self._offered.add(url)
        if self.remember is True:
            return ("auto_add", url)
        if self.remember is False:
            return ("auto_ignore", url)
        return ("offer", url)

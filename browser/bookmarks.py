"""Persistent bookmark storage for dyweb.

Bookmarks live in a small JSON file under the user's data directory so they
survive restarts without needing a database or a browser-wide settings API.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

_BLOCKED_SCHEMES = {"about", "chrome", "data", "javascript", "qrc"}


@dataclass(frozen=True)
class Bookmark:
    """A single saved page."""

    id: str
    title: str
    url: str
    created_at: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "url": self.url,
            "created_at": self.created_at,
        }


def default_bookmarks_path() -> Path:
    """Return the default location of dyweb's bookmarks file."""

    data_root = Path(
        os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
    )
    return data_root / "dyweb" / "bookmarks.json"


def canonical_url(url: str) -> str:
    """Return a storable URL, or an empty string for internal/blank pages."""

    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if scheme in _BLOCKED_SCHEMES:
        return ""
    if scheme and (parts.netloc or parts.path):
        return urlunsplit(
            (scheme, parts.netloc.lower(), parts.path, parts.query, parts.fragment)
        )
    if not scheme and parts.netloc:
        return urlunsplit(("https", parts.netloc.lower(), parts.path, parts.query, parts.fragment))
    return ""


def _dedupe_key(url: str) -> str:
    """Compare URLs without being tripped up by host case or a trailing slash."""

    parts = urlsplit(canonical_url(url))
    path = parts.path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, parts.fragment))


def _display_host(url: str) -> str:
    parts = urlsplit(canonical_url(url))
    return parts.netloc or parts.path or "Bookmark"


class BookmarkStore:
    """Load, save, and mutate the bookmark collection."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path).expanduser() if path is not None else default_bookmarks_path()
        self._bookmarks: List[Bookmark] = []
        self.load()

    def all(self) -> List[Bookmark]:
        return list(self._bookmarks)

    def count(self) -> int:
        return len(self._bookmarks)

    def get(self, bookmark_id: str) -> Optional[Bookmark]:
        return next((item for item in self._bookmarks if item.id == bookmark_id), None)

    def find_by_url(self, url: str) -> Optional[Bookmark]:
        key = _dedupe_key(url)
        if not key:
            return None
        return next((item for item in self._bookmarks if _dedupe_key(item.url) == key), None)

    def add(self, url: str, title: str = "") -> Optional[Bookmark]:
        """Add a URL, or refresh the title if it is already bookmarked."""

        clean_url = canonical_url(url)
        if not clean_url:
            return None

        existing = self.find_by_url(clean_url)
        if existing is not None:
            clean_title = str(title or "").strip()
            if clean_title and clean_title != existing.title:
                self._bookmarks[self._bookmarks.index(existing)] = Bookmark(
                    existing.id, clean_title, existing.url, existing.created_at
                )
                self.save()
                return self.get(existing.id)
            return existing

        bookmark = Bookmark(
            id=uuid.uuid4().hex,
            title=str(title or "").strip() or _display_host(clean_url),
            url=clean_url,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        self._bookmarks.append(bookmark)
        self.save()
        return bookmark

    def update(
        self, bookmark_id: str, title: str, url: str
    ) -> Optional[Bookmark]:
        """Update a bookmark's title/URL, returning the result."""

        current = self.get(bookmark_id)
        if current is None:
            return None
        clean_url = canonical_url(url)
        if not clean_url:
            return None
        duplicate = self.find_by_url(clean_url)
        if duplicate is not None and duplicate.id != bookmark_id:
            return None

        updated = Bookmark(
            id=bookmark_id,
            title=str(title or "").strip() or _display_host(clean_url),
            url=clean_url,
            created_at=current.created_at,
        )
        self._bookmarks[self._bookmarks.index(current)] = updated
        self.save()
        return updated

    def remove(self, bookmark_id: str) -> bool:
        current = self.get(bookmark_id)
        if current is None:
            return False
        self._bookmarks.remove(current)
        self.save()
        return True

    def load(self) -> None:
        """Load the JSON store; a missing or corrupt file starts empty."""

        self._bookmarks = []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        records = raw.get("bookmarks", []) if isinstance(raw, dict) else raw
        if not isinstance(records, list):
            return
        for record in records:
            if not isinstance(record, dict):
                continue
            bookmark = self._parse_record(record)
            if bookmark is not None:
                self._bookmarks.append(bookmark)

    @staticmethod
    def _parse_record(record: Dict[str, Any]) -> Optional[Bookmark]:
        url = canonical_url(str(record.get("url", "")))
        if not url:
            return None
        bookmark_id = str(record.get("id", "")).strip() or uuid.uuid4().hex
        title = str(record.get("title", "")).strip() or _display_host(url)
        created_at = str(record.get("created_at", "")).strip()
        return Bookmark(bookmark_id, title, url, created_at)

    def save(self) -> None:
        """Atomically write the collection to disk."""

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "bookmarks": [bookmark.to_dict() for bookmark in self._bookmarks],
        }
        temp_name: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_name = handle.name
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temp_name, self.path)
        except OSError:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

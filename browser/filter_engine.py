"""Brave ``adblock`` engine wrapper with cached filter lists.

QtWebEngine has no usable Chrome extension support, so dyweb applies
EasyList-style filters directly at request time.  The compiled engine and the
raw filter lists are cached on disk: startup only deserialises the engine, and
lists are refreshed in the background once they are a few days old.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import adblock

from .paths import config_dir

CONFIG_DIR = config_dir()
DEFAULT_CACHE_DIR = CONFIG_DIR / "adblock"
MANIFEST_NAME = "lists.json"
ENGINE_NAME = "engine.bin"
MAX_LIST_BYTES = 12 * 1024 * 1024
COSMETIC_CACHE_SIZE = 128

# Balanced, widely used lists.  uBlock's own filters cover many cases that
# EasyList/EasyPrivacy miss; resources.txt is intentionally excluded because
# redirect/scriptlet resources are not applied by dyweb.
DEFAULT_FILTER_LISTS: Tuple[Tuple[str, str], ...] = (
    ("easylist", "https://easylist.to/easylist/easylist.txt"),
    ("easyprivacy", "https://easylist.to/easylist/easyprivacy.txt"),
    ("ublock-filters", "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/filters.txt"),
    ("ublock-privacy", "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/privacy.txt"),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_timestamp(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


class FilterEngine:
    """Load (and periodically refresh) a compiled adblock engine."""

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        filter_lists: Optional[Iterable[Tuple[str, str]]] = None,
        refresh_days: float = 3.0,
        timeout: float = 8.0,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
        self.filter_lists = list(filter_lists or DEFAULT_FILTER_LISTS)
        self.refresh_days = float(refresh_days)
        self.timeout = float(timeout)
        self.engine: Optional[adblock.Engine] = None
        self.error: str = ""
        self._lock = threading.Lock()
        self._cosmetic_cache: "OrderedDict[str, str]" = OrderedDict()

    # ------------------------------------------------------------------ load
    def load(self) -> bool:
        """Load a cached engine, refreshing lists when they grow stale."""

        manifest = self._read_manifest()
        cache_age = time.time() - _parse_timestamp(manifest.get("fetched_at", ""))
        need_refresh = (
            not manifest.get("engine")
            or manifest.get("list_urls") != [[name, url] for name, url in self.filter_lists]
            or not self._engine_file().is_file()
            or cache_age > self.refresh_days * 86400
        )

        if not need_refresh and self._load_cached_engine():
            return True

        texts, metadata = self._load_list_texts(manifest)
        if not texts:
            # A stale cached engine is still better than none when offline.
            return self._load_cached_engine()

        try:
            filter_set = adblock.FilterSet()
            for text in texts:
                filter_set.add_filter_list(text)
            engine = adblock.Engine(filter_set)
        except Exception as exc:  # pragma: no cover - native binding errors
            self.error = f"compile failed: {exc}"
            return self._load_cached_engine()

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            engine.serialize_to_file(str(self._engine_file()))
            self._write_manifest(
                {
                    "engine": ENGINE_NAME,
                    "engine_version": getattr(adblock, "__version__", ""),
                    "fetched_at": _utc_now(),
                    "list_urls": [[name, url] for name, url in self.filter_lists],
                    "lists": metadata,
                }
            )
        except OSError as exc:
            # A read-only cache dir should not disable an otherwise good engine.
            self.error = f"cache write failed: {exc}"

        with self._lock:
            self.engine = engine
        self._cosmetic_cache.clear()
        return True

    def reload(self) -> bool:
        """Force a list refresh and engine rebuild."""

        self._write_manifest({})
        return self.load()

    def _engine_file(self) -> Path:
        return self.cache_dir / ENGINE_NAME

    def _manifest_file(self) -> Path:
        return self.cache_dir / MANIFEST_NAME

    def _read_manifest(self) -> dict:
        try:
            data = json.loads(self._manifest_file().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_manifest(self, manifest: dict) -> None:
        target = self._manifest_file()
        temp = target.with_suffix(".json.tmp")
        temp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        temp.replace(target)

    def _load_cached_engine(self) -> bool:
        engine_file = self._engine_file()
        if not engine_file.is_file():
            return False
        try:
            engine = adblock.Engine(adblock.FilterSet())
            engine.deserialize_from_file(str(engine_file))
        except Exception as exc:  # pragma: no cover - corrupt cache
            self.error = f"cache load failed: {exc}"
            return False
        with self._lock:
            self.engine = engine
        return True

    def _list_path(self, name: str) -> Path:
        return self.cache_dir / f"{name}.txt"

    def _load_list_texts(self, manifest: dict) -> Tuple[List[str], List[dict]]:
        """Fetch changed lists; fall back to cached copies on any failure."""

        cached_meta = {
            str(item.get("name")): item
            for item in manifest.get("lists", [])
            if isinstance(item, dict)
        }
        tasks = [(name, url, cached_meta.get(name, {})) for name, url in self.filter_lists]

        with ThreadPoolExecutor(max_workers=max(1, len(tasks))) as pool:
            futures = {
                pool.submit(self._fetch_list, name, url, meta): name
                for name, url, meta in tasks
            }
            fetched: Dict[str, Tuple[str, dict]] = {}
            for future, name in futures.items():
                try:
                    result = future.result()
                    if result is not None:
                        fetched[name] = result
                except Exception as exc:
                    self.error = f"list {name}: {exc}"

        texts: List[str] = []
        metadata: List[dict] = []
        for name, url, old_meta in tasks:
            fresh = fetched.get(name)
            if fresh is not None:
                text, meta = fresh
            else:
                path = self._list_path(name)
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    meta = dict(old_meta) or {"name": name, "url": url}
                    meta.setdefault("etag", "")
                    meta.setdefault("last_modified", "")
                except OSError:
                    continue
            if not text.strip():
                continue
            texts.append(text)
            metadata.append(meta)
            # Cache the plain text so later refreshes can use 304 responses.
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._list_path(name).write_text(text, encoding="utf-8")
            except OSError:
                pass
        return texts, metadata

    def _fetch_list(self, name: str, url: str, meta: dict) -> Optional[Tuple[str, dict]]:
        headers = {"User-Agent": "dyweb/0.1 (adblock list cache)"}
        if meta.get("etag"):
            headers["If-None-Match"] = str(meta["etag"])
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = str(meta["last_modified"])

        request = urllib.request.Request(url, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            # urlopen raises for 304; use the cached copy when the list is unchanged.
            if exc.code == 304:
                cached = self._list_path(name)
                if not cached.is_file():
                    return None
                info = dict(meta)
                info["fetched_at"] = _utc_now()
                return cached.read_text(encoding="utf-8", errors="replace"), info
            raise
        with response:
            raw = response.read(MAX_LIST_BYTES + 1)
            if len(raw) > MAX_LIST_BYTES:
                raise ValueError("filter list too large")
            text = raw.decode("utf-8", errors="replace")
            info = {
                "name": name,
                "url": url,
                "etag": response.headers.get("ETag", ""),
                "last_modified": response.headers.get("Last-Modified", ""),
                "fetched_at": _utc_now(),
            }
            return text, info

    # ----------------------------------------------------------------- query
    @property
    def available(self) -> bool:
        return self.engine is not None

    def check(self, url: str, source_url: str, request_type: str):
        """Return a BlockerResult, or None when no engine is available."""

        with self._lock:
            if self.engine is None:
                return None
            return self.engine.check_network_urls(url, source_url or url, request_type)

    def cosmetic_css(self, url: str) -> str:
        """Build a stylesheet from the engine's element-hiding rules."""

        if not url or not self.available:
            return ""
        with self._lock:
            if url in self._cosmetic_cache:
                self._cosmetic_cache.move_to_end(url)
                return self._cosmetic_cache[url]
            if self.engine is None:
                return ""
            resources = self.engine.url_cosmetic_resources(url)
            exceptions = set(resources.exceptions or ())
            selectors = sorted(resources.hide_selectors or ())[:2000]
            css = "".join(
                f"{selector} {{ display: none !important; }}\n"
                for selector in selectors
                if selector not in exceptions
            )
            self._cosmetic_cache[url] = css
            if len(self._cosmetic_cache) > COSMETIC_CACHE_SIZE:
                self._cosmetic_cache.popitem(last=False)
            return css

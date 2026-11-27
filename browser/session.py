"""Persistent session state for dyweb.

Open tabs, sidebar state, window geometry and the settings changed from the
browser chrome are written to a small JSON file under XDG_DATA_HOME so the
browser comes back in the same shape after a restart.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, QTimer

SESSION_VERSION = 1

# Settings the browser chrome can change at runtime. Other theme.json values
# stay under the user's control and are never overwritten by the session file.
MANAGED_SETTINGS = ("sidebar_mode", "adblock_enabled")
_SIDEBAR_MODES = ("autohide", "always visible")
_MAX_TABS = 100
_MAX_URL_LENGTH = 8192


def default_session_path() -> Path:
    """Return the default location of dyweb's session file."""

    data_root = Path(
        os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
    )
    return data_root / "dyweb" / "session.json"


def session_path(config: Optional[Dict[str, Any]] = None) -> Path:
    """Return the configured session path, or the XDG default."""

    if config is not None:
        browser = config.get("browser") or {}
        configured = browser.get("session_file", "")
        if configured:
            return Path(str(configured)).expanduser()
    return default_session_path()


def _normalize_settings(value: Any) -> Dict[str, Any]:
    settings: Dict[str, Any] = {}
    if not isinstance(value, dict):
        return settings
    mode = value.get("sidebar_mode")
    if mode in _SIDEBAR_MODES:
        settings["sidebar_mode"] = mode
    if "adblock_enabled" in value:
        enabled = value["adblock_enabled"]
        if isinstance(enabled, bool):
            settings["adblock_enabled"] = enabled
        elif isinstance(enabled, int) and enabled in (0, 1):
            settings["adblock_enabled"] = bool(enabled)
    return settings


def _normalize_tabs(value: Any) -> List[Dict[str, str]]:
    tabs: List[Dict[str, str]] = []
    if not isinstance(value, list):
        return tabs
    for record in value[:_MAX_TABS]:
        if not isinstance(record, dict):
            continue
        url = str(record.get("url", "") or "").strip()
        if len(url) > _MAX_URL_LENGTH:
            continue
        # The new-tab page is setHtml() on about:blank; an empty URL restores
        # a fresh new tab with the current theme and bookmarks.
        if url == "about:blank":
            url = ""
        title = str(record.get("title", "") or "").strip()[:200]
        tabs.append({"url": url, "title": title})
    return tabs


def _normalize_geometry(value: Any) -> Optional[List[int]]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        geometry = [int(part) for part in value]
    except (TypeError, ValueError):
        return None
    if geometry[2] < 320 or geometry[3] < 240:
        return None
    if max(abs(part) for part in geometry) > 100000:
        return None
    return geometry


def _normalize_window(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    tabs = _normalize_tabs(value.get("tabs"))
    try:
        active = int(value.get("active_tab", 0))
    except (TypeError, ValueError):
        active = 0
    if not 0 <= active < max(1, len(tabs)):
        active = 0
    return {
        "tabs": tabs,
        "active_tab": active,
        "sidebar_open": bool(value.get("sidebar_open", True)),
        "geometry": _normalize_geometry(value.get("geometry")),
        "maximized": bool(value.get("maximized", False)),
    }


def _empty_session() -> Dict[str, Any]:
    return {"version": SESSION_VERSION, "settings": {}, "windows": []}


def load_session(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load the session file, tolerating a missing or corrupt file."""

    target = Path(path) if path is not None else default_session_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_session()
    if not isinstance(raw, dict) or raw.get("version", SESSION_VERSION) != SESSION_VERSION:
        return _empty_session()

    records = raw.get("windows", [])
    if not isinstance(records, list):
        records = []
    windows = []
    for record in records:
        window = _normalize_window(record)
        if window is not None:
            windows.append(window)
    return {
        "version": SESSION_VERSION,
        "settings": _normalize_settings(raw.get("settings")),
        "windows": windows,
    }


def save_session(path: Path, payload: Dict[str, Any]) -> bool:
    """Atomically write a session payload; never leave a partial file behind."""

    target = Path(path)
    temp_name: Optional[str] = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temp_name, target)
        return True
    except OSError:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        return False


def apply_session_settings(
    config: Dict[str, Any], session: Dict[str, Any]
) -> Dict[str, Any]:
    """Overlay persisted UI settings on a freshly loaded config."""

    saved = _normalize_settings(session.get("settings")) if session else {}
    if not saved:
        return config
    merged = dict(config)
    browser = dict(merged.get("browser") or {})
    browser.update(saved)
    merged["browser"] = browser
    return merged


class SessionManager(QObject):
    """Collect snapshots from live windows and save them with a debounce."""

    def __init__(
        self,
        path: Optional[Path] = None,
        initial: Optional[Dict[str, Any]] = None,
        delay_ms: int = 500,
    ) -> None:
        super().__init__()
        self.path = Path(path) if path is not None else default_session_path()
        self._settings = _normalize_settings(
            initial.get("settings") if initial is not None else None
        )
        self._windows: List[Any] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(max(0, int(delay_ms)))
        self._timer.timeout.connect(self.save_now)

    def register_window(self, window: Any) -> None:
        """Track a window for the next snapshot."""

        if window in self._windows:
            return
        self._windows.append(window)
        window.destroyed.connect(lambda *_: self.unregister_window(window))

    def unregister_window(self, window: Any) -> None:
        """Drop a destroyed window and persist the remaining ones."""

        if window in self._windows:
            self._windows.remove(window)
        self.queue_save()

    def window_closing(self, window: Any, explicit: bool) -> None:
        """Keep the last window in the snapshot; drop an explicitly closed one.

        During a real quit, closeEvent fires before aboutToQuit, so keeping the
        windows registered lets the final snapshot include every open window.
        Closing one window while others remain should not resurrect it later.
        """

        others_visible = False
        for other in self._windows:
            if other is window:
                continue
            try:
                if other.isVisible():
                    others_visible = True
                    break
            except RuntimeError:
                continue
        if explicit and others_visible:
            self.unregister_window(window)
        else:
            self.save_now()

    def set_setting(self, key: str, value: Any) -> None:
        """Remember a runtime setting changed from the browser chrome."""

        if key not in MANAGED_SETTINGS or self._settings.get(key) == value:
            return
        self._settings[key] = value
        self.queue_save()

    def queue_save(self) -> None:
        """Schedule a snapshot after the current burst of UI changes."""

        try:
            self._timer.start()
        except RuntimeError:
            # Objects can be torn down after the event loop has stopped.
            pass

    def save_now(self) -> None:
        """Write the current state of every live window."""

        try:
            self._timer.stop()
        except RuntimeError:
            pass
        windows = []
        for window in list(self._windows):
            try:
                windows.append(window.session_state())
            except (RuntimeError, AttributeError):
                continue
        save_session(
            self.path,
            {
                "version": SESSION_VERSION,
                "settings": dict(self._settings),
                "windows": windows,
            },
        )

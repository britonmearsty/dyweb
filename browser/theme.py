"""Theme loading and QSS generation for dyweb.

The stylesheet is built entirely from ``config/theme.json``. No Qt imports live
here, so the config can be read before QApplication (and before any Wayland /
Chromium environment flags) is initialised.
"""

from __future__ import annotations

import json
from pathlib import Path
from string import Template
from typing import Any, Dict, Optional, Union

from .paths import config_dir

CONFIG_PATH = config_dir() / "theme.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "colors": {
        "background": "#0a0712",
        "surface": "#140e24",
        "surface_alt": "#1c1433",
        "accent": "#7c5cff",
        "accent_faint": "#7c5cff26",
        "text": "#e4e0f0",
        "text_muted": "#9a90b8",
        "border": "#3a2f5c",
        "hover": "#231a3d",
        "selection": "#7c5cff55",
    },
    "fonts": {
        "ui": '"Inter", "Segoe UI", "Noto Sans", sans-serif',
        "size": 12,
    },
    "radii": {"tab": 0, "input": 0, "button": 0},
    "sizes": {
        "url_bar": 28,
        "border_width": 1,
        "tab_rail": 260,
        "sidebar_handle": 8,
    },
    "browser": {
        "home_page": "https://www.google.com/",
        "search_engine": "https://www.google.com/search?q={query}",
        "user_agent": "",
        # Host-scoped UA swaps make the HTTP header disagree with
        # navigator.userAgent / Sec-CH-UA and get rejected on Google sign-in.
        "user_agent_overrides": {},
        "persistent_cookies": True,
        "force_dark_mode": True,
        "sidebar_mode": "always visible",
        "adblock_enabled": False,
        # Empty uses XDG_DATA_HOME/dyweb/bookmarks.json.
        "bookmarks_file": "",
        # Empty uses XDG_DATA_HOME/dyweb/session.json.
        "session_file": "",
        "suppress_vulkan_warnings": True,
        "suppress_wayland_textinput_warnings": True,
        "playback_requires_user_gesture": False,
        "plugins_enabled": False,
        "chromium_flags": [
            "--enable-gpu",
            "--ignore-gpu-blocklist",
            "--enable-smooth-scrolling",
            "--disable-blink-features=AutomationControlled",
        ],
    },
}

_STYLESHEET = Template(
    """
QWidget {
    background-color: $background;
    color: $text;
    font-family: $ui_font;
    font-size: ${font_size}px;
}

QToolButton#nav_button {
    background-color: transparent;
    border: ${border_width}px solid transparent;
    border-radius: ${button_radius}px;
    color: $text_muted;
    padding: 3px;
}

QToolButton#nav_button:hover {
    background-color: $hover;
    color: $text;
}

QToolButton#adblock_button {
    background-color: transparent;
    border: none;
    border-radius: ${button_radius}px;
    color: $text_muted;
    padding: 0;
}

QToolButton#adblock_button:hover {
    background-color: $hover;
    color: $text;
}

QToolButton#adblock_button:checked {
    background-color: transparent;
    color: $accent;
}

QToolButton#bookmark_button {
    background-color: transparent;
    border: ${border_width}px solid transparent;
    border-radius: ${button_radius}px;
    color: $text_muted;
    padding: 3px;
}

QToolButton#bookmark_button:hover {
    background-color: $hover;
    color: $accent;
}

QWidget#tab_rail {
    background-color: $surface;
    border-right: ${border_width}px solid $border;
}

QWidget#sidebar_handle {
    background-color: transparent;
    border: none;
}

QFrame#rail_separator {
    background-color: $border;
    border: none;
    margin: 2px 0;
}

QListWidget#vertical_tabs {
    background-color: transparent;
    border: none;
    padding: 0;
}

QListWidget#vertical_tabs::item {
    background-color: transparent;
    border: none;
    padding: 0;
}

QWidget#tab_item {
    background-color: transparent;
    border-left: 3px solid transparent;
    margin: 1px 0;
}

QWidget#tab_item:hover {
    background-color: $hover;
}

QWidget#tab_item[selected="true"] {
    background-color: $surface_alt;
    border-left: 3px solid $accent;
}

QLabel#tab_favicon {
    background-color: transparent;
    border: none;
}

QLabel#tab_title {
    background-color: transparent;
    border: none;
    color: $text_muted;
    padding: 0 2px;
}

QWidget#tab_item[selected="true"] QLabel#tab_title {
    color: $text;
    font-weight: 600;
}

QToolButton#tab_close {
    background-color: transparent;
    border: none;
    border-radius: ${tab_radius}px;
    color: $text_muted;
    padding: 0 4px;
}

QToolButton#tab_close:hover {
    color: $accent;
    background-color: transparent;
}

QToolButton#add_tab_button {
    background-color: transparent;
    border: none;
    border-top: ${border_width}px solid $border;
    color: $text_muted;
    padding: 0 8px;
    text-align: left;
}

QToolButton#add_tab_button:hover {
    background-color: $hover;
    color: $accent;
}

QLineEdit#url_bar {
    background-color: $background;
    border: ${border_width}px solid $border;
    border-radius: ${input_radius}px;
    color: $text;
    padding: 0 8px;
    selection-background-color: $selection;
    selection-color: $text;
}

QLineEdit#url_bar:focus {
    border-color: $accent;
}

QLineEdit#find_bar {
    background-color: $surface;
    border: none;
    border-top: ${border_width}px solid $border;
    color: $text;
    padding: 4px 10px;
}

QLineEdit#find_bar:focus {
    border-top-color: $accent;
}

QStackedWidget#view_stack {
    background-color: $background;
}

QDialog#bookmark_manager {
    background-color: $surface;
}

QLineEdit#bookmark_search {
    background-color: $background;
    border: ${border_width}px solid $border;
    border-radius: ${input_radius}px;
    color: $text;
    padding: 0 8px;
    selection-background-color: $selection;
    selection-color: $text;
}

QLineEdit#bookmark_search:focus {
    border-color: $accent;
}

QListWidget#bookmark_list {
    background-color: $background;
    border: ${border_width}px solid $border;
    border-radius: ${input_radius}px;
    padding: 0;
}

QListWidget#bookmark_list::item {
    background-color: transparent;
    border: none;
    border-bottom: ${border_width}px solid $border;
    padding: 0;
}

QListWidget#bookmark_list::item:selected {
    background-color: $surface_alt;
    border-left: 3px solid $accent;
}

QWidget#bookmark_item {
    background-color: transparent;
}

QLabel#bookmark_icon {
    background-color: transparent;
    border: none;
}

QLabel#bookmark_title {
    background-color: transparent;
    color: $text;
    font-weight: 600;
}

QLabel#bookmark_url {
    background-color: transparent;
    color: $text_muted;
    font-size: 11px;
}

QLabel#bookmark_count {
    background-color: transparent;
    color: $text_muted;
}

QPushButton#bookmark_action,
QPushButton#bookmark_delete_button {
    background-color: $surface_alt;
    border: ${border_width}px solid $border;
    border-radius: ${button_radius}px;
    color: $text;
    padding: 0 10px;
}

QPushButton#bookmark_action:hover,
QPushButton#bookmark_delete_button:hover {
    background-color: $hover;
    border-color: $accent;
}

QPushButton#bookmark_open_button {
    background-color: $accent;
    border: ${border_width}px solid $accent;
    border-radius: ${button_radius}px;
    color: $background;
    font-weight: 700;
    padding: 0 14px;
}

QPushButton#bookmark_open_button:hover {
    background-color: $text;
    border-color: $text;
}

QMenu {
    background-color: $surface;
    border: ${border_width}px solid $border;
    color: $text;
    padding: 8px 6px;
}

QMenu#page_context_menu {
    min-width: 230px;
    padding: 8px 6px;
}

QMenu::item {
    padding: 5px 12px 5px 14px;
}

QMenu#page_context_menu::item {
    padding: 6px 14px 6px 16px;
}

QMenu::item:disabled {
    color: $text_muted;
}

QMenu::icon {
    padding-right: 2px;
}

QMenu#page_context_menu::icon {
    padding-right: 4px;
}

QMenu::item:selected {
    background-color: $accent;
    color: $background;
}

QMenu::separator {
    height: 1px;
    background-color: $border;
    margin: 4px 8px;
}

QToolTip {
    background-color: $surface;
    border: ${border_width}px solid $border;
    color: $text;
    padding: 3px 5px;
}
"""
)


def _deep_merge(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively merge *extra* over *base* without mutating either input."""

    result = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Load theme.json, falling back to sane defaults for missing/bad values.

    A partial config is supported: only the keys you provide are overridden.
    """

    config_path = Path(path) if path is not None else CONFIG_PATH
    data: Dict[str, Any] = {}
    try:
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        # Missing or invalid config must never prevent the browser from starting.
        data = {}
    return _deep_merge(DEFAULT_CONFIG, data)


def stylesheet(config: Optional[Dict[str, Any]] = None) -> str:
    """Return the QSS generated from the supplied (or default) config."""

    cfg = config if config is not None else load_config()
    colors = cfg["colors"]
    fonts = cfg["fonts"]
    radii = cfg["radii"]
    sizes = cfg["sizes"]

    values = {
        "background": colors["background"],
        "surface": colors["surface"],
        "surface_alt": colors["surface_alt"],
        "accent": colors["accent"],
        "accent_faint": colors["accent_faint"],
        "text": colors["text"],
        "text_muted": colors["text_muted"],
        "border": colors["border"],
        "hover": colors["hover"],
        "selection": colors["selection"],
        "ui_font": fonts["ui"],
        "font_size": fonts["size"],
        "tab_radius": radii["tab"],
        "input_radius": radii["input"],
        "button_radius": radii["button"],
        "border_width": sizes["border_width"],
    }
    return _STYLESHEET.substitute(values).strip()

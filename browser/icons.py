"""Icon helpers for dyweb."""

from __future__ import annotations

from typing import Any, Dict, Optional

import qtawesome as qta
from PySide6.QtGui import QColor, QIcon

# Material Design Icons via QtAwesome — one font-based set, tinted from theme.json.
_ICON_NAMES = {
    "back": "mdi6.arrow-left",
    "forward": "mdi6.arrow-right",
    "reload": "mdi6.reload",
    "plus": "mdi6.plus",
    "close": "mdi6.close",
    "favicon": "mdi6.web",
    "shield": "mdi6.shield",
    "shield_off": "mdi6.shield-off",
    "reopen": "mdi6.history",
    "stop": "mdi6.close",
    "copy": "mdi6.content-copy",
    "sidebar": "mdi6.dock-left",
    "maximize": "mdi6.window-maximize",
    "restore": "mdi6.window-restore",
    "activate": "mdi6.arrow-right",
    "duplicate": "mdi6.content-duplicate",
    "close_others": "mdi6.close-box-multiple",
    "bookmark": "mdi6.bookmark",
    "bookmark_off": "mdi6.bookmark-outline",
    "bookmark_add": "mdi6.bookmark-plus",
    "bookmark_remove": "mdi6.bookmark-remove",
    "bookmarks": "mdi6.bookmark-multiple",
    "cut": "mdi6.content-cut",
    "paste": "mdi6.content-paste",
    "select_all": "mdi6.select-all",
    "undo": "mdi6.undo",
    "redo": "mdi6.redo",
    "search": "mdi6.text-search",
    "link": "mdi6.link-variant",
    "open": "mdi6.open-in-new",
    "download": "mdi6.download",
    "image": "mdi6.image",
    "video": "mdi6.play",
    "audio": "mdi6.volume-high",
    "fullscreen": "mdi6.fullscreen",
    "print": "mdi6.printer",
    "save": "mdi6.content-save",
    "translate": "mdi6.translate",
    "spellcheck": "mdi6.format-bold",
}


def make_icon(kind: str, color: QColor, active_color: Optional[QColor] = None) -> QIcon:
    """Create a QtAwesome icon tinted with the current theme colors."""

    active = active_color if active_color is not None else color
    return qta.icon(
        _ICON_NAMES[kind],
        color=color.name(),
        color_active=active.name(),
    )


def page_icon(kind: str, config: Dict[str, Any], accent: bool = False) -> QIcon:
    colors = config.get("colors", {})
    key = "accent" if accent else "text"
    color = QColor(str(colors.get(key, "#e4e0f0" if not accent else "#7c5cff")))
    return make_icon(kind, color, color)


def page_action_icon(text: str, config: Dict[str, Any]) -> QIcon:
    label = str(text or "").replace("&", "").casefold()
    checks = (
        ("back", "back"),
        ("forward", "forward"),
        ("reload", "reload"),
        ("stop", "stop"),
        ("cut", "cut"),
        ("copy link", "link"),
        ("link address", "link"),
        ("copy", "copy"),
        ("paste and match", "paste"),
        ("paste", "paste"),
        ("select all", "select_all"),
        ("undo", "undo"),
        ("redo", "redo"),
        ("search", "search"),
        ("find", "search"),
        ("translate", "translate"),
        ("spell", "spellcheck"),
        ("open link", "open"),
        ("open in new", "open"),
        ("download", "download"),
        ("save link", "download"),
        ("save image", "download"),
        ("save page", "save"),
        ("view image", "image"),
        ("image", "image"),
        ("video", "video"),
        ("audio", "audio"),
        ("media", "audio"),
        ("full screen", "fullscreen"),
        ("fullscreen", "fullscreen"),
        ("print", "print"),
        ("inspect", "search"),
    )
    for needle, kind in checks:
        if needle in label:
            return page_icon(kind, config)
    return page_icon("favicon", config)

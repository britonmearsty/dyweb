"""Web view and input filter helpers."""

from __future__ import annotations

import re
from html import unescape as html_unescape
from typing import Any, Dict, Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMenu, QWidget
from shiboken6 import getCppPointer, wrapInstance

from .bookmarks import canonical_url
from .icons import page_action_icon, page_icon


def plain_text(text: str) -> str:
    plain = re.sub(r"<[^>]*>", " ", str(text or ""))
    return " ".join(html_unescape(plain).split())


def shorten(text: str, limit: int = 34) -> str:
    value = plain_text(text)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def url_host(url: Any) -> str:
    try:
        if url is None or url.isEmpty():
            return ""
        return str(url.host() or url.toString())
    except Exception:
        return ""


def request_link(request: Any) -> tuple[str, str]:
    if request is None:
        return "", ""
    try:
        url = request.linkUrl()
        if url is None or url.isEmpty():
            return "", ""
        host = url_host(url)
        text = str(request.linkText() or "").strip()
        return url.toString(), text or host
    except Exception:
        return "", ""


def request_summary(request: Any) -> tuple[str, str]:
    if request is None:
        return "Page", "favicon"
    link_url, link_text = request_link(request)
    if link_url:
        return f"Link · {shorten(link_text)}", "link"
    try:
        selected = str(request.selectedText() or "").strip()
    except Exception:
        selected = ""
    if selected:
        return f"Selection · {shorten(selected)}", "copy"
    try:
        if request.isContentEditable():
            return "Editable text", "spellcheck"
    except Exception:
        pass
    try:
        media = request.mediaUrl()
        if media is not None and not media.isEmpty():
            return f"Media · {shorten(url_host(media))}", "image"
    except Exception:
        pass
    return "Page", "favicon"


class BrowserWebView(QWebEngineView):
    """Web view with a themed, icon-rich in-page context menu."""

    def __init__(self, window: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._window = window

    def contextMenuEvent(self, event: Any) -> None:
        menu = self._as_menu(self.createStandardContextMenu())
        if menu is None:
            return
        request = None
        try:
            request = self.lastContextMenuRequest()
        except Exception:
            pass
        self._decorate_context_menu(menu, request)
        menu.exec(event.globalPos())

    def _as_menu(self, value: Any) -> Optional[QMenu]:
        if value is None or isinstance(value, QMenu):
            return value
        try:
            class_name = str(value.metaObject().className())
            if "QMenu" in class_name:
                pointer = getCppPointer(value)
                address = pointer[0] if isinstance(pointer, tuple) else pointer
                menu = wrapInstance(address, QMenu)
                if hasattr(menu, "insertSeparator"):
                    return menu
        except Exception:
            pass

        fallback = QMenu(self)
        for action in value.actions():
            if action.isSeparator():
                fallback.addSeparator()
            else:
                fallback.addAction(action)
        return fallback

    def _decorate_context_menu(self, menu: QMenu, request: Any) -> None:
        window = self._window
        config = getattr(window, "config", {})
        menu.setObjectName("page_context_menu")
        link_url, link_text = request_link(request)

        for action in menu.actions():
            if not action.isSeparator():
                action.setIcon(page_action_icon(action.text(), config))

        bookmark_url = link_url
        if not bookmark_url:
            try:
                view = window.current_view()
                bookmark_url = view.url().toString() if view is not None else ""
            except Exception:
                bookmark_url = ""
        bookmarked = (
            window.bookmarks.find_by_url(bookmark_url) is not None
            if bookmark_url
            else False
        )
        bookmark_kind = "bookmark_remove" if bookmarked else "bookmark_add"
        bookmark_icon = page_icon(bookmark_kind, config, True)
        if link_url:
            bookmark_label = "Bookmark link"
            bookmark_slot = lambda url=link_url, title=link_text: (
                window.toggle_bookmark_link(url, title)
            )
        else:
            bookmark_label = "Bookmark this page"
            bookmark_slot = window.toggle_bookmark_current
        bookmark_action = window._menu_action(
            menu,
            bookmark_label,
            bookmark_slot,
            bookmark_icon,
            checked=bookmarked,
        )
        if not canonical_url(bookmark_url):
            bookmark_action.setEnabled(False)

        header_text, header_kind = request_summary(request)
        header_icon = page_icon(header_kind, config, True)
        header = QAction(header_icon, header_text, menu)
        header.setEnabled(False)
        font = header.font()
        font.setBold(True)
        header.setFont(font)

        first = menu.actions()[0] if menu.actions() else None
        if first is None:
            menu.addAction(header)
            menu.addSeparator()
            menu.addAction(bookmark_action)
            return

        menu.insertAction(first, header)
        menu.insertSeparator(first)
        menu.insertAction(first, bookmark_action)
        menu.insertSeparator(first)


class StandardKeyFilter(QObject):
    """Handle Escape for browser chrome without intercepting page input."""

    def __init__(self, window: Any, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.window = window
        self._views: Dict[int, QWidget] = {}
        self._widgets: Dict[int, QWidget] = {}

    def attach_ui(self) -> None:
        for widget in (self.window.url_bar, self.window.find_bar):
            widget.installEventFilter(self)

    def attach(self, view: QWidget) -> None:
        self._track(view, view)
        for child in view.findChildren(QWidget):
            self._track(view, child)
        self.attach_proxy(view)

    def attach_proxy(self, view: QWidget, proxy: Optional[QWidget] = None) -> None:
        if proxy is None:
            proxy = view.focusProxy()
        self._track(view, proxy)

    def detach(self, view: QWidget) -> None:
        for key, mapped in list(self._views.items()):
            if mapped is view:
                self._views.pop(key, None)
                self._widgets.pop(key, None)

    def _track(self, view: QWidget, widget: Optional[QWidget]) -> None:
        if widget is None or id(widget) in self._views:
            return
        self._views[id(widget)] = view
        self._widgets[id(widget)] = widget
        widget.installEventFilter(self)

    def _view_for(self, obj: QObject) -> Optional[QWidget]:
        view = self._views.get(id(obj))
        if view is not None:
            return view
        parent = obj.parent() if hasattr(obj, "parent") else None
        while parent is not None:
            view = self._views.get(id(parent))
            if view is not None:
                return view
            parent = parent.parent() if hasattr(parent, "parent") else None
        return None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ChildAdded:
            child = event.child()
            view = self._views.get(id(obj))
            if view is not None and isinstance(child, QWidget):
                self._track(view, child)
            return False

        if event.type() == QEvent.Type.ChildRemoved:
            key = id(event.child())
            self._views.pop(key, None)
            self._widgets.pop(key, None)
            return False

        if not isinstance(event, QKeyEvent) or event.type() != QEvent.Type.KeyPress:
            return False
        if event.key() != Qt.Key.Key_Escape:
            return False

        if obj in (self.window.url_bar, self.window.find_bar):
            self.window.escape()
            return True

        view = self._view_for(obj)
        if view is not None and view in self.window._loading_views:
            view.stop()
        return False

"""Bookmark manager dialog for dyweb."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

import qtawesome as qta
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QFontMetrics, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .bookmarks import Bookmark, BookmarkStore, canonical_url


class BookmarkRow(QWidget):
    """Compact title/URL row used inside the manager list."""

    def __init__(
        self, bookmark: Bookmark, icon: QIcon, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("bookmark_item")
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(8)

        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("bookmark_icon")
        self.icon_label.setPixmap(icon.pixmap(QSize(16, 16)))
        self.icon_label.setFixedWidth(16)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        self._title = bookmark.title or "Untitled"
        self._url = bookmark.url
        self.title_label = QLabel(self._title, self)
        self.title_label.setObjectName("bookmark_title")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.url_label = QLabel(self._url, self)
        self.url_label.setObjectName("bookmark_url")
        self.url_label.setTextFormat(Qt.TextFormat.PlainText)
        self.url_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.url_label.setToolTip(self._url)

        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.url_label)
        root.addWidget(self.icon_label)
        root.addLayout(text_layout, 1)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        # Elide to the row's real width so long titles/URLs never wrap or clip.
        available = max(60, self.width() - 48)
        title_metrics = QFontMetrics(self.title_label.font())
        url_metrics = QFontMetrics(self.url_label.font())
        self.title_label.setText(
            title_metrics.elidedText(self._title, Qt.TextElideMode.ElideRight, available)
        )
        self.url_label.setText(
            url_metrics.elidedText(self._url, Qt.TextElideMode.ElideMiddle, available)
        )


class BookmarkManager(QDialog):
    """Searchable manager for adding, editing, opening, and removing bookmarks."""

    openRequested = Signal(str)
    bookmarksChanged = Signal()

    def __init__(
        self,
        store: BookmarkStore,
        config: Dict[str, Any],
        current_page: Optional[Callable[[], Dict[str, str]]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.config = config
        self._current_page_fn = current_page or (lambda: {"title": "", "url": ""})
        self._selected_id: Optional[str] = None

        self.setObjectName("bookmark_manager")
        self.setWindowTitle("Bookmarks")
        self.setMinimumSize(520, 420)
        self.resize(660, 520)

        colors = config.get("colors", {})
        accent = colors.get("accent", "#7c5cff")
        text = colors.get("text", "#e4e0f0")
        self._icons = {
            "search": qta.icon("mdi6.magnify", color=text),
            "add": qta.icon("mdi6.bookmark-plus", color=accent),
            "item": qta.icon("mdi6.bookmark", color=accent),
            "edit": qta.icon("mdi6.pencil", color=text),
            "open": qta.icon("mdi6.open-in-new", color=text),
            "remove": qta.icon("mdi6.delete", color=text),
            "close": qta.icon("mdi6.close", color=text),
        }
        self.setWindowIcon(self._icons["item"])

        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------ setup
    def _build_ui(self) -> None:
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self.search = QLineEdit(self)
        self.search.setObjectName("bookmark_search")
        self.search.setPlaceholderText("Search bookmarks")
        self.search.setClearButtonEnabled(True)
        search_action = QAction(self._icons["search"], "", self.search)
        self.search.addAction(search_action)
        self.search.textChanged.connect(lambda _text: self.refresh())
        top_row.addWidget(self.search, 1)

        self.add_button = self._action_button(
            "Add current page", self._icons["add"], "bookmark_action"
        )
        self.add_button.clicked.connect(self.add_current_page)
        top_row.addWidget(self.add_button)

        self.list = QListWidget(self)
        self.list.setObjectName("bookmark_list")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setSpacing(1)
        self.list.itemSelectionChanged.connect(self._on_selection_changed)
        self.list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        enter = QShortcut(QKeySequence("Return"), self.list)
        enter.setContext(Qt.ShortcutContext.WidgetShortcut)
        enter.activated.connect(self.open_selected)
        remove = QShortcut(QKeySequence("Delete"), self.list)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove.activated.connect(self.remove_selected)

        bottom_row = QHBoxLayout()
        bottom_row.setContentsMargins(0, 0, 0, 0)
        bottom_row.setSpacing(8)
        self.count_label = QLabel("0 bookmarks", self)
        self.count_label.setObjectName("bookmark_count")
        bottom_row.addWidget(self.count_label, 1)

        self.edit_button = self._action_button("Edit", self._icons["edit"], "bookmark_action")
        self.edit_button.clicked.connect(self.edit_selected)
        bottom_row.addWidget(self.edit_button)

        self.open_button = self._action_button("Open", self._icons["open"], "bookmark_open_button")
        self.open_button.clicked.connect(self.open_selected)
        bottom_row.addWidget(self.open_button)

        self.remove_button = self._action_button(
            "Remove", self._icons["remove"], "bookmark_delete_button"
        )
        self.remove_button.clicked.connect(self.remove_selected)
        bottom_row.addWidget(self.remove_button)

        self.close_button = self._action_button("Close", self._icons["close"], "bookmark_action")
        self.close_button.clicked.connect(self.reject)
        bottom_row.addWidget(self.close_button)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)
        root.addLayout(top_row)
        root.addWidget(self.list, 1)
        root.addLayout(bottom_row)

    def _action_button(self, text: str, icon: QIcon, object_name: str) -> QPushButton:
        button = QPushButton(icon, text, self)
        button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedHeight(30)
        return button

    # ---------------------------------------------------------------- actions
    def refresh(self, select_id: Optional[str] = None) -> None:
        """Rebuild the list, optionally preserving a selected bookmark."""

        desired_id = select_id or self._selected_id
        query = self.search.text().strip().casefold()
        bookmarks = [
            bookmark
            for bookmark in self.store.all()
            if not query
            or query in bookmark.title.casefold()
            or query in bookmark.url.casefold()
        ]

        self.list.clear()
        for bookmark in bookmarks:
            # Keep the item blank: QListWidget draws the item's own text/icon
            # underneath setItemWidget(), which makes custom rows look mangled.
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, bookmark.id)
            item.setSizeHint(QSize(0, 52))
            self.list.addItem(item)
            self.list.setItemWidget(
                item, BookmarkRow(bookmark, self._icons["item"], self.list)
            )

        total = self.store.count()
        self.count_label.setText(
            f"{total} bookmark{'s' if total != 1 else ''}"
            if not query
            else f"{len(bookmarks)} of {total} bookmarks"
        )

        target_id = desired_id if any(b.id == desired_id for b in bookmarks) else None
        if target_id is None and bookmarks:
            target_id = bookmarks[0].id
        self._selected_id = target_id
        if target_id is not None:
            for index in range(self.list.count()):
                if self.list.item(index).data(Qt.ItemDataRole.UserRole) == target_id:
                    self.list.setCurrentRow(index)
                    break
        self._on_selection_changed()

    def _selected_bookmark(self) -> Optional[Bookmark]:
        if self._selected_id is None:
            return None
        return self.store.get(self._selected_id)

    def _on_selection_changed(self) -> None:
        item = self.list.currentItem()
        self._selected_id = (
            str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None
        )
        selected = self._selected_bookmark() is not None
        for button in (self.edit_button, self.open_button, self.remove_button):
            button.setEnabled(selected)

    def _page_info(self) -> Dict[str, str]:
        try:
            data = self._current_page_fn()
        except Exception:
            return {"title": "", "url": ""}
        if isinstance(data, dict):
            return {"title": str(data.get("title", "")), "url": str(data.get("url", ""))}
        return {"title": "", "url": ""}

    def add_current_page(self) -> None:
        page = self._page_info()
        url = canonical_url(page["url"])
        if not url:
            QMessageBox.information(
                self, "Bookmarks", "The current page cannot be bookmarked."
            )
            return
        existing = self.store.find_by_url(url)
        default_title = page["title"].strip() or url
        title, accepted = QInputDialog.getText(
            self, "Add bookmark", "Name:", QLineEdit.EchoMode.Normal, default_title
        )
        if not accepted:
            return
        bookmark = self.store.add(url, title or default_title)
        if bookmark is None:
            QMessageBox.warning(self, "Bookmarks", "Could not save that bookmark.")
            return
        if existing is not None:
            self.search.clear()
        self.refresh(bookmark.id)
        self.bookmarksChanged.emit()

    def edit_selected(self) -> None:
        bookmark = self._selected_bookmark()
        if bookmark is None:
            return
        title, accepted = QInputDialog.getText(
            self, "Edit bookmark", "Name:", QLineEdit.EchoMode.Normal, bookmark.title
        )
        if not accepted:
            return
        url, accepted = QInputDialog.getText(
            self, "Edit bookmark", "URL:", QLineEdit.EchoMode.Normal, bookmark.url
        )
        if not accepted:
            return
        updated = self.store.update(bookmark.id, title, url)
        if updated is None:
            QMessageBox.warning(
                self, "Bookmarks", "That URL is invalid or already bookmarked."
            )
            return
        self.refresh(updated.id)
        self.bookmarksChanged.emit()

    def open_selected(self) -> None:
        bookmark = self._selected_bookmark()
        if bookmark is None:
            return
        self.openRequested.emit(bookmark.url)
        self.accept()

    def remove_selected(self) -> None:
        bookmark = self._selected_bookmark()
        if bookmark is None:
            return
        self.store.remove(bookmark.id)
        self.refresh()
        self.bookmarksChanged.emit()

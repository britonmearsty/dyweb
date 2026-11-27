"""Sidebar, tab widgets, and related chrome controls."""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


class Sidebar(QWidget):
    """Left chrome rail; empty space drags / double-clicks the frameless window."""

    hoverEntered = Signal()
    hoverLeft = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._drag_origin: Optional[QPoint] = None

    def _on_empty_space(self, event: Any) -> bool:
        child = self.childAt(event.position().toPoint())
        return child is None or child is self

    def _begin_move(self, event: Any) -> None:
        handle = self.window().windowHandle()
        if handle is not None:
            handle.startSystemMove()
            return
        self._drag_origin = event.globalPosition().toPoint() - self.window().pos()

    def enterEvent(self, event: Any) -> None:
        self.hoverEntered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        self.hoverLeft.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._on_empty_space(event):
            self._begin_move(event)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: Any) -> None:
        if (
            self._drag_origin is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.window().move(event.globalPosition().toPoint() - self._drag_origin)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: Any) -> None:
        self._drag_origin = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._on_empty_space(event):
            window = self.window()
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()
            return
        super().mouseDoubleClickEvent(event)


class SidebarHandle(QWidget):
    """Thin edge strip that reveals the auto-hidden sidebar."""

    activate = Signal()

    def __init__(self, width: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar_handle")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(max(4, width))

    def enterEvent(self, event: Any) -> None:
        self.activate.emit()
        super().enterEvent(event)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.activate.emit()
        super().mousePressEvent(event)


class TabSpinner(QWidget):
    """Small rotating arc used in place of a tab's favicon while loading."""

    def __init__(self, accent: QColor, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("tab_spinner")
        self.setFixedSize(16, 16)
        self._accent = QColor(accent)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(2, 2, -2, -2)

        track = QPen(self._accent)
        track.setWidth(2)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        track.setColor(QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 45))
        painter.setPen(track)
        painter.drawArc(rect, 0, 360 * 16)

        arc = QPen(self._accent)
        arc.setWidth(2)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc)
        painter.drawArc(rect, -self._angle * 16, 280 * 16)


class TabItemWidget(QWidget):
    """One tab row: favicon / loading spinner, elided title, close button."""

    clicked = Signal()
    closeRequested = Signal()

    def __init__(
        self,
        text: str,
        close_icon: QIcon,
        favicon_icon: QIcon,
        accent: QColor,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tab_item")
        self.setFixedHeight(34)
        self._full_text = text or "New tab"
        self._default_icon = favicon_icon
        self._icon = favicon_icon
        self._loading = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(6)

        self._favicon = QLabel(self)
        self._favicon.setObjectName("tab_favicon")
        self._favicon.setFixedSize(16, 16)
        self._favicon.setScaledContents(True)
        self._favicon.setPixmap(favicon_icon.pixmap(16, 16))

        self._spinner = TabSpinner(accent, self)
        self._spinner.hide()

        self._title = QLabel(self)
        self._title.setObjectName("tab_title")
        self._title.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        from PySide6.QtWidgets import QSizePolicy
        self._title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._close = QToolButton(self)
        self._close.setObjectName("tab_close")
        self._close.setIcon(close_icon)
        self._close.setIconSize(QSize(12, 12))
        self._close.setToolTip("Close tab")
        self._close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close.clicked.connect(self.closeRequested.emit)

        layout.addWidget(self._favicon)
        layout.addWidget(self._spinner)
        layout.addWidget(self._title, 1)
        layout.addWidget(self._close)
        self.setTabText(text)

    def setTabText(self, text: str) -> None:
        self._full_text = text or "New tab"
        self._elide()

    def setTabUrl(self, url: str) -> None:
        self.setToolTip(url or self._full_text)

    def setTabIcon(self, icon: QIcon) -> None:
        self._icon = icon if not icon.isNull() else self._default_icon
        if not self._loading:
            self._favicon.setPixmap(self._icon.pixmap(16, 16))

    def setLoading(self, loading: bool) -> None:
        if loading == self._loading:
            return
        self._loading = loading
        self._favicon.setVisible(not loading)
        self._spinner.setVisible(loading)
        if loading:
            self._spinner.start()
        else:
            self._spinner.stop()
            self._favicon.setPixmap(self._icon.pixmap(16, 16))

    def _elide(self) -> None:
        metrics = QFontMetrics(self._title.font())
        width = max(10, self._title.width())
        self._title.setText(
            metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, width)
        )

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._elide()

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class VerticalTabBar(QListWidget):
    """QListWidget with the small QTabBar-compatible API the window uses."""

    tabCloseRequested = Signal(int)
    tabCurrentChanged = Signal(int)

    def __init__(
        self,
        close_icon: QIcon,
        add_widget: QWidget,
        favicon_icon: QIcon,
        accent: QColor,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._close_icon = close_icon
        self._favicon_icon = favicon_icon
        self._accent = QColor(accent)
        self._add_widget = add_widget
        self.setObjectName("vertical_tabs")
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.currentItemChanged.connect(self._on_current_item_changed)
        self._append_add_tab_item()

    def _append_add_tab_item(self) -> None:
        item = QListWidgetItem()
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setSizeHint(QSize(0, 34))
        self.addItem(item)
        self.setItemWidget(item, self._add_widget)

    def count(self) -> int:
        return max(0, super().count() - 1)

    def insertTab(self, index: int, text: str) -> int:
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 34))
        widget = TabItemWidget(
            text, self._close_icon, self._favicon_icon, self._accent, self
        )
        self.insertItem(index, item)
        self.setItemWidget(item, widget)
        widget.clicked.connect(lambda item=item: self.setCurrentRow(self.row(item)))
        widget.closeRequested.connect(lambda item=item: self._request_close(item))
        self._refresh_selection()
        return index

    def removeTab(self, index: int) -> None:
        item = self.item(index)
        if item is None:
            return
        widget = self.itemWidget(item)
        self.takeItem(index)
        if widget is not None:
            widget.deleteLater()
        self._refresh_selection()

    def setTabText(self, index: int, text: str) -> None:
        item = self.item(index)
        if item is None:
            return
        widget = self.itemWidget(item)
        if widget is not None:
            widget.setTabText(text)
        else:
            item.setText(text)

    def setTabIcon(self, index: int, icon: QIcon) -> None:
        item = self.item(index)
        if item is None:
            return
        widget = self.itemWidget(item)
        if widget is not None:
            widget.setTabIcon(icon)

    def setTabLoading(self, index: int, loading: bool) -> None:
        item = self.item(index)
        if item is None:
            return
        widget = self.itemWidget(item)
        if widget is not None:
            widget.setLoading(loading)

    def setTabUrl(self, index: int, url: str) -> None:
        item = self.item(index)
        if item is None:
            return
        widget = self.itemWidget(item)
        if widget is not None:
            widget.setTabUrl(url)

    def currentIndex(self) -> int:
        return self.currentRow()

    def setCurrentIndex(self, index: int) -> None:
        self.setCurrentRow(index)

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            item = self.itemAt(event.position().toPoint())
            if item is not None:
                row = self.row(item)
                if 0 <= row < self.count():
                    self.tabCloseRequested.emit(row)
                    return
        super().mouseReleaseEvent(event)

    def _request_close(self, item: QListWidgetItem) -> None:
        row = self.row(item)
        if 0 <= row < self.count():
            self.tabCloseRequested.emit(row)

    def _on_current_item_changed(self, current: Any, previous: Any) -> None:
        self._refresh_selection()
        self.tabCurrentChanged.emit(self.currentRow())

    @staticmethod
    def _set_widget_selected(widget: QWidget, selected: bool) -> None:
        value = "true" if selected else "false"
        for target in (widget, widget._title):
            if target.property("selected") == value:
                continue
            target.setProperty("selected", value)
            target.style().polish(target)
            target.update()

    def _refresh_selection(self) -> None:
        current = self.currentItem()
        for index in range(self.count()):
            item = self.item(index)
            widget = self.itemWidget(item)
            if widget is None:
                continue
            self._set_widget_selected(widget, item is current)

"""Frameless, compact main window for dyweb."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWebEngineCore import QWebEngineNewWindowRequest, QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .adblock import AdBlocker
from .bookmarks import BookmarkStore, canonical_url
from .filter_engine import FilterEngine
from .bookmarks_dialog import BookmarkManager
from .icons import make_icon, page_icon
from .paths import config_dir
from .pages import (
    MEDIA_DIAGNOSTICS_URL,
    NEW_TAB_URL,
    is_media_diagnostics_url,
    media_diagnostics_html,
    new_tab_html,
    resolve_location,
)
from .session import SessionManager, session_path
from .sidebar import Sidebar, SidebarHandle, VerticalTabBar
from .webview import BrowserWebView, StandardKeyFilter, plain_text

CONFIG_DIR = config_dir()
NEW_TAB_POOL_SIZE = 1


class BrowserWindow(QWidget):
    """Single-window browser with all chrome packed into the vertical sidebar."""

    def __init__(
        self,
        config: Dict[str, Any],
        profile: Optional[QWebEngineProfile] = None,
        parent: Optional[QWidget] = None,
        session: Optional[SessionManager] = None,
        restore: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.browser_config = config.get("browser", {})
        self.profile = profile if profile is not None else QWebEngineProfile.defaultProfile()
        self.session = session if session is not None else SessionManager(
            session_path(config)
        )
        self._restoring = True
        self.views: List[QWebEngineView] = []
        self._loading_views: set[QWebEngineView] = set()
        self._last_closed: List[str] = []
        self._find_query = ""
        self._new_tab_pool: List[QWebEngineView] = []
        self._prewarm_pending = False
        self._prewarm_timer = QTimer(self)
        self._prewarm_timer.setSingleShot(True)
        self._prewarm_timer.timeout.connect(self._prewarm_new_tab)

        bookmark_path = self.browser_config.get("bookmarks_file")
        self.bookmarks = BookmarkStore(
            Path(str(bookmark_path)).expanduser() if bookmark_path else None
        )
        self.bookmark_manager: Optional[BookmarkManager] = None
        self._child_windows: List["BrowserWindow"] = []

        configured_mode = self.browser_config.get("sidebar_mode")
        if configured_mode not in ("autohide", "always visible"):
            configured_mode = (
                "autohide"
                if self.browser_config.get("autohide_sidebar", True)
                else "always visible"
            )
        self.sidebar_mode = str(configured_mode)
        self.browser_config["sidebar_mode"] = self.sidebar_mode
        self._sidebar_open = True
        self._sidebar_animation: Optional[QPropertyAnimation] = None
        self._sidebar_hide_timer = QTimer(self)
        self._sidebar_hide_timer.setSingleShot(True)
        self._sidebar_hide_timer.setInterval(220)
        self._sidebar_hide_timer.timeout.connect(self._hide_sidebar)

        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle("dyweb")
        self.setMinimumSize(640, 420)
        self.resize(1200, 780)
        self._restore_maximized = bool(restore and restore.get("maximized"))
        geometry = restore.get("geometry") if restore else None
        if isinstance(geometry, list) and len(geometry) == 4:
            self.setGeometry(*geometry)
        self._restore_sidebar_open = (
            bool(restore.get("sidebar_open", True)) if restore else True
        )

        self._init_engine()
        self._build_ui()
        self._key_filter = StandardKeyFilter(self, self)
        self._key_filter.attach_ui()
        self._install_shortcuts()

        records = restore.get("tabs", []) if restore else []
        if isinstance(records, list) and records:
            for record in records:
                if not isinstance(record, dict):
                    continue
                url = str(record.get("url", "") or "").strip()
                view = self.new_tab(url if url else None)
                title = str(record.get("title", "") or "").strip()
                if title:
                    index = self.views.index(view)
                    self.tabs.setTabText(index, title[:48])
            try:
                active = int(restore.get("active_tab", 0) or 0)
            except (TypeError, ValueError):
                active = 0
            if 0 <= active < self.tabs.count():
                self.tabs.setCurrentIndex(active)
        else:
            self.new_tab()

        if self.sidebar_mode == "autohide" and not self._restore_sidebar_open:
            self._set_sidebar_open(False, animated=False)
        self._restoring = False
        self.session.register_window(self)

    # ------------------------------------------------------------------ setup
    def _init_engine(self) -> None:
        profile = self.profile
        overrides = self.browser_config.get("user_agent_overrides", {})
        adblock_enabled = bool(self.browser_config.get("adblock_enabled", True))

        dns_lists = self.browser_config.get("adblock_dns_lists", ["dns-blocklist.txt"])
        if isinstance(dns_lists, str):
            dns_lists = [dns_lists]
        extra_lists = [
            Path(name) if Path(name).is_absolute() else CONFIG_DIR / name
            for name in dns_lists
            if str(name).strip()
        ]
        allowed = self.browser_config.get("adblock_allowlist", [])
        if isinstance(allowed, str):
            allowed = [allowed]

        filter_engine = None
        if bool(self.browser_config.get("adblock_engine_enabled", True)):
            configured = self.browser_config.get("adblock_filter_lists")
            filter_lists = None
            if configured == []:
                filter_lists = []
            elif isinstance(configured, list):
                parsed = []
                for item in configured:
                    if isinstance(item, (list, tuple)) and len(item) == 2:
                        parsed.append((str(item[0]), str(item[1])))
                    elif isinstance(item, dict) and item.get("name") and item.get("url"):
                        parsed.append((str(item["name"]), str(item["url"])))
                    elif isinstance(item, str) and item.strip():
                        url = item.strip()
                        parsed.append((url.rsplit("/", 1)[-1] or "list", url))
                filter_lists = parsed or None
            filter_engine = FilterEngine(
                cache_dir=CONFIG_DIR / "adblock",
                filter_lists=filter_lists,
                refresh_days=float(self.browser_config.get("adblock_refresh_days", 3)),
            )
            if adblock_enabled:
                filter_engine.load()

        self.adblocker = AdBlocker(
            CONFIG_DIR / "blocklist.txt",
            enabled=adblock_enabled,
            user_agent_overrides=overrides if isinstance(overrides, dict) else {},
            additional_blocklist_paths=extra_lists,
            allowlist=allowed if isinstance(allowed, list) else [],
            filter_engine=filter_engine,
            cosmetic_engine=bool(self.browser_config.get("adblock_cosmetic_engine", True)),
        )
        self.adblocker.install(profile)
        self.adblocker.install_scripts(profile, CONFIG_DIR / "userscripts")

    def _build_ui(self) -> None:
        sizes = self.config["sizes"]
        colors = self.config["colors"]
        rail_width = int(sizes.get("tab_rail", 260))
        muted = QColor(colors["text_muted"])
        accent = QColor(colors["accent"])
        self._adblock_icons = {
            True: make_icon("shield", accent, accent),
            False: make_icon("shield_off", muted, muted),
        }
        tab_close_icon = make_icon("close", muted, accent)
        self._default_favicon = make_icon("favicon", muted, muted)
        self._reload_icon = make_icon("reload", muted, accent)
        self._stop_icon = make_icon("close", accent, accent)
        self._bookmark_icons = {
            False: make_icon("bookmark_off", muted, accent),
            True: make_icon("bookmark", accent, accent),
        }

        menu_color = QColor(colors["text"])
        self._menu_icons = {
            name: make_icon(name, menu_color)
            for name in (
                "plus", "reopen", "reload", "stop", "copy", "sidebar",
                "shield", "shield_off", "maximize", "restore",
                "activate", "duplicate", "close", "close_others",
                "bookmark", "bookmark_off", "bookmark_add", "bookmark_remove",
                "bookmarks", "search",
            )
        }

        # Everything lives in the left rail: nav, address, tabs, new tab.
        self.tab_rail = Sidebar(self)
        self.tab_rail.setObjectName("tab_rail")
        self.tab_rail.setFixedWidth(rail_width)

        self.sidebar_handle = SidebarHandle(
            int(sizes.get("sidebar_handle", 8)), self
        )
        self.sidebar_handle.setVisible(False)

        rail_layout = QVBoxLayout(self.tab_rail)
        rail_layout.setContentsMargins(8, 8, 8, 8)
        rail_layout.setSpacing(8)

        nav_layout = QHBoxLayout()
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(4)

        self.back_button = self._make_button(
            make_icon("back", muted, accent),
            "Back (Alt+Left)",
            self.go_back,
            parent=self.tab_rail,
        )
        self.forward_button = self._make_button(
            make_icon("forward", muted, accent),
            "Forward (Alt+Right)",
            self.go_forward,
            parent=self.tab_rail,
        )
        self.reload_button = self._make_button(
            self._reload_icon,
            "Reload (Ctrl+R)",
            self.reload,
            parent=self.tab_rail,
        )
        for button in (self.back_button, self.forward_button, self.reload_button):
            nav_layout.addWidget(button)

        nav_layout.addStretch(1)

        self.bookmark_button = self._make_button(
            self._bookmark_icons[False],
            "Bookmark this page (Ctrl+D)",
            self.toggle_bookmark_current,
            parent=self.tab_rail,
            object_name="bookmark_button",
        )
        nav_layout.addWidget(self.bookmark_button)

        adblock_enabled = bool(self.browser_config.get("adblock_enabled", True))
        self.adblock_button = self._make_button(
            self._adblock_icons[adblock_enabled],
            "Ad blocking (Alt+B)",
            self._toggle_adblock,
            parent=self.tab_rail,
            object_name="adblock_button",
        )
        self.adblock_button.setCheckable(True)
        self.adblock_button.setChecked(adblock_enabled)
        self._adblock_button_tooltip(adblock_enabled)
        self.adblock_button.toggled.connect(self._on_adblock_toggled)
        nav_layout.addWidget(self.adblock_button)
        rail_layout.addLayout(nav_layout)

        self._nav_separator = QFrame(self.tab_rail)
        self._nav_separator.setObjectName("rail_separator")
        self._nav_separator.setFixedHeight(1)
        rail_layout.addWidget(self._nav_separator)

        self.url_bar = QLineEdit(self.tab_rail)
        self.url_bar.setObjectName("url_bar")
        self.url_bar.setPlaceholderText("Search or type a URL")
        self.url_bar.setFixedHeight(int(sizes.get("url_bar", 28)))
        self.url_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.url_bar.setClearButtonEnabled(True)
        self.url_bar.returnPressed.connect(self.navigate_from_bar)
        self._url_icon_action = QAction(self.url_bar)
        self._url_icon_action.setIcon(self._default_favicon)
        self.url_bar.addAction(
            self._url_icon_action, QLineEdit.ActionPosition.LeadingPosition
        )
        rail_layout.addWidget(self.url_bar)

        self._address_separator = QFrame(self.tab_rail)
        self._address_separator.setObjectName("rail_separator")
        self._address_separator.setFixedHeight(1)
        rail_layout.addWidget(self._address_separator)

        self.add_tab_button = self._make_button(
            make_icon("plus", muted, accent),
            "New tab (Ctrl+T)",
            self.new_tab,
            parent=self.tab_rail,
            object_name="add_tab_button",
            fixed=False,
        )
        self.add_tab_button.setFixedHeight(34)
        self.add_tab_button.setIconSize(QSize(14, 14))
        self.add_tab_button.setText("New tab")
        self.add_tab_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.add_tab_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        # The plus button is the final, non-selectable row of the tab list.
        self.tabs = VerticalTabBar(
            tab_close_icon,
            self.add_tab_button,
            self._default_favicon,
            accent,
            self.tab_rail,
        )
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.tabCurrentChanged.connect(self._on_tab_changed)
        rail_layout.addWidget(self.tabs, 1)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("view_stack")

        self.find_bar = QLineEdit(self)
        self.find_bar.setObjectName("find_bar")
        self.find_bar.setPlaceholderText("Find in page")
        self.find_bar.hide()
        self.find_bar.textChanged.connect(self._on_find_text)
        self.find_bar.returnPressed.connect(self.find_next)

        self.view_container = QWidget(self)
        self.view_container.setObjectName("view_container")
        view_layout = QVBoxLayout(self.view_container)
        view_layout.setContentsMargins(0, 0, 0, 0)
        view_layout.setSpacing(0)
        view_layout.addWidget(self.stack, 1)
        view_layout.addWidget(self.find_bar)

        self.main_row = QHBoxLayout()
        self.main_row.setContentsMargins(0, 0, 0, 0)
        self.main_row.setSpacing(0)
        self.main_row.addWidget(self.view_container, 1)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addLayout(self.main_row, 1)

        # Animate position only: the sidebar has a fixed width, so resizing its
        # geometry every frame would relayout and repaint every tab row.
        self._sidebar_animation = QPropertyAnimation(self.tab_rail, b"pos", self)
        self._sidebar_animation.setDuration(140)
        self._sidebar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.tab_rail.hoverEntered.connect(self._sidebar_hide_timer.stop)
        self.tab_rail.hoverLeft.connect(self._schedule_sidebar_hide)
        self.sidebar_handle.activate.connect(self._open_sidebar)
        self._sync_sidebar_layout()
        self._install_sidebar_context_filter()

    # --------------------------------------------------------------- sidebar
    def _sidebar_rect(self, open_state: bool) -> QRect:
        height = max(1, self.height())
        x = 0 if open_state else -self.tab_rail.width()
        return QRect(x, 0, self.tab_rail.width(), height)

    def _sidebar_handle_rect(self) -> QRect:
        height = max(1, self.height())
        return QRect(0, 0, self.sidebar_handle.width(), height)

    @property
    def _sidebar_docked(self) -> bool:
        return self.sidebar_mode == "always visible"

    def _sync_sidebar_layout(self) -> None:
        """Dock the sidebar in the layout, or detach it as an overlay."""

        self._sidebar_hide_timer.stop()
        if self._sidebar_animation is not None:
            self._sidebar_animation.stop()

        # Reparenting a widget that holds the whole tab rail can briefly expose
        # the window behind it. Freeze updates for the swap so it lands in one
        # paint instead of flashing through intermediate states.
        self.setUpdatesEnabled(False)
        try:
            if self._sidebar_docked:
                self._sidebar_open = True
                if self.main_row.indexOf(self.tab_rail) < 0:
                    self.main_row.insertWidget(0, self.tab_rail)
                self.sidebar_handle.hide()
                self.tab_rail.show()
                self.tab_rail.raise_()
                return

            if self.main_row.indexOf(self.tab_rail) >= 0:
                self.main_row.removeWidget(self.tab_rail)
            self.tab_rail.setParent(self)
            self.tab_rail.show()
            self._sidebar_open = True
            self._apply_sidebar_geometry(animated=False)
        finally:
            self.setUpdatesEnabled(True)

    def _apply_sidebar_geometry(self, animated: bool = True) -> None:
        self._sidebar_hide_timer.stop()
        if self._sidebar_docked:
            self.sidebar_handle.hide()
            return

        end_geometry = self._sidebar_rect(self._sidebar_open)

        if animated and self._sidebar_animation is not None:
            self._sidebar_animation.stop()
            self._sidebar_animation.setStartValue(self.tab_rail.pos())
            self._sidebar_animation.setEndValue(end_geometry.topLeft())
            self._sidebar_animation.start()
        else:
            if self._sidebar_animation is not None:
                self._sidebar_animation.stop()
            self.tab_rail.setGeometry(end_geometry)

        self.sidebar_handle.setGeometry(self._sidebar_handle_rect())
        self.sidebar_handle.setVisible(not self._sidebar_open)
        if self._sidebar_open:
            self.tab_rail.raise_()
        else:
            self.sidebar_handle.raise_()

    def _set_sidebar_open(self, open_state: bool, animated: bool = True) -> None:
        if self._sidebar_docked:
            self._sidebar_open = True
            return
        open_state = bool(open_state)
        changed = open_state != self._sidebar_open
        self._sidebar_open = open_state
        self._apply_sidebar_geometry(animated=animated)
        if changed:
            self._queue_session_save()

    def _open_sidebar(self) -> None:
        self._set_sidebar_open(True)

    def toggle_sidebar(self) -> None:
        if self._sidebar_docked:
            return
        self._set_sidebar_open(not self._sidebar_open)

    def toggle_sidebar_autohide(self) -> None:
        self.sidebar_mode = (
            "always visible"
            if self.sidebar_mode == "autohide"
            else "autohide"
        )
        self.browser_config["sidebar_mode"] = self.sidebar_mode
        self.session.set_setting("sidebar_mode", self.sidebar_mode)
        self._sync_sidebar_layout()
        self._queue_session_save()

    def _schedule_sidebar_hide(self) -> None:
        if self.sidebar_mode == "autohide" and self._sidebar_open:
            self._sidebar_hide_timer.start()

    def _hide_sidebar(self) -> None:
        if self.sidebar_mode != "autohide" or not self._sidebar_open:
            return
        focused = QApplication.focusWidget()
        if self.tab_rail.underMouse() or (
            focused is not None and self.tab_rail.isAncestorOf(focused)
        ):
            self._schedule_sidebar_hide()
            return
        self._set_sidebar_open(False)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_sidebar_animation"):
            self._apply_sidebar_geometry(animated=False)
        self._queue_session_save()

    def moveEvent(self, event: Any) -> None:
        super().moveEvent(event)
        self._queue_session_save()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if self._restore_maximized:
            self._restore_maximized = False
            self.showMaximized()
        self._apply_sidebar_geometry(animated=False)
        # Let the first paint land, then warm a spare new-tab view so the first
        # Ctrl+T does not pay for WebEngine renderer/GPU setup.
        if not self._new_tab_pool and not self._prewarm_pending:
            self._schedule_new_tab_prewarm(delay_ms=0)

    def closeEvent(self, event: Any) -> None:
        try:
            explicit = bool(event.spontaneous())
        except AttributeError:
            explicit = False
        self.session.window_closing(self, explicit)
        self._prewarm_timer.stop()
        for view in self._new_tab_pool:
            view.setParent(None)
            view.deleteLater()
        self._new_tab_pool.clear()
        # Flush deferred deletion now, before the profile is torn down at exit.
        QApplication.processEvents()
        super().closeEvent(event)

    # ----------------------------------------------------------- context menu
    def _install_sidebar_context_filter(self) -> None:
        widgets = [self.tab_rail, self.sidebar_handle]
        widgets.extend(self.tab_rail.findChildren(QWidget))
        for widget in widgets:
            # Keep the line edit's native cut/copy/paste menu.
            if isinstance(widget, QLineEdit):
                continue
            widget.installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and getattr(event, "button", None) is not None
            and event.button() == Qt.MouseButton.RightButton
            and isinstance(obj, QWidget)
            and self._is_sidebar_widget(obj)
        ):
            position = event.globalPos()
            row = self._tab_row_at(position)
            if row is None:
                self._show_sidebar_context_menu(position)
            else:
                self._show_tab_context_menu(row, position)
            return True
        return super().eventFilter(obj, event)

    def _is_sidebar_widget(self, widget: QWidget) -> bool:
        return (
            widget is self.tab_rail
            or widget is self.sidebar_handle
            or self.tab_rail.isAncestorOf(widget)
        )

    def _tab_row_at(self, position: QPoint) -> Optional[int]:
        local = self.tabs.viewport().mapFromGlobal(position)
        index = self.tabs.indexAt(local)
        if not index.isValid():
            return None
        row = index.row()
        return row if 0 <= row < self.tabs.count() else None

    def _menu_action(
        self,
        menu: QMenu,
        text: str,
        slot: Any = None,
        icon: Optional[QIcon] = None,
        checked: Optional[bool] = None,
    ) -> QAction:
        label = f"{text}\t✓" if checked else text
        if icon is not None:
            if slot is None:
                return menu.addAction(icon, label)
            return menu.addAction(icon, label, slot)
        if slot is None:
            return menu.addAction(label)
        return menu.addAction(label, slot)

    def _show_sidebar_context_menu(self, position: QPoint) -> None:
        icons = self._menu_icons
        menu = QMenu(self)
        menu.setObjectName("sidebar_context_menu")
        # Blur is applied just before showing so the popup size is known.
        self._menu_action(menu, "New tab\tCtrl+T", self.new_tab, icons["plus"])
        self._menu_action(
            menu,
            "Reopen closed tab\tCtrl+Shift+T",
            self.reopen_last_tab,
            icons["reopen"],
        )
        self._menu_action(menu, "Reload\tCtrl+R", self.reload, icons["reload"])
        self._menu_action(
            menu, "Stop loading\tEsc", self._stop_current, icons["stop"]
        )
        menu.addSeparator()
        self._menu_action(
            menu, "Copy current URL", self._copy_current_url, icons["copy"]
        )
        current = self.current_view()
        current_url = current.url().toString() if current is not None else ""
        bookmarked = self.bookmarks.find_by_url(current_url) is not None
        self._menu_action(
            menu,
            "Bookmark this page\tCtrl+D",
            self.toggle_bookmark_current,
            icons["bookmark_remove" if bookmarked else "bookmark_add"],
            checked=bookmarked,
        )
        self._menu_action(
            menu,
            "Manage bookmarks\tCtrl+Shift+B",
            self.open_bookmark_manager,
            icons["bookmarks"],
        )
        self._menu_action(
            menu,
            "Media diagnostics",
            self.open_media_diagnostics,
            icons["search"],
        )

        if self._sidebar_docked:
            sidebar_action = self._menu_action(
                menu, "Sidebar docked", None, icons["sidebar"]
            )
            sidebar_action.setEnabled(False)
        else:
            label = "Hide sidebar" if self._sidebar_open else "Show sidebar"
            self._menu_action(menu, label, self.toggle_sidebar, icons["sidebar"])

        self._menu_action(
            menu,
            "Always-visible sidebar",
            self.toggle_sidebar_autohide,
            icons["sidebar"],
            checked=self._sidebar_docked,
        )
        adblock_on = self.adblock_button.isChecked()
        self._menu_action(
            menu,
            "Ad blocking",
            self._toggle_adblock,
            icons["shield" if adblock_on else "shield_off"],
            checked=adblock_on,
        )
        menu.addSeparator()
        maximized = self.isMaximized()
        self._menu_action(
            menu,
            "Restore" if maximized else "Maximize",
            self._toggle_maximized,
            icons["restore" if maximized else "maximize"],
        )
        menu.exec(position)

    def _show_tab_context_menu(self, row: int, position: QPoint) -> None:
        if not 0 <= row < len(self.views):
            return
        icons = self._menu_icons
        menu = QMenu(self)
        menu.setObjectName("tab_context_menu")
        self._menu_action(
            menu, "Activate tab", lambda: self._activate_tab(row), icons["activate"]
        )
        self._menu_action(
            menu, "Reload tab", lambda: self._reload_tab(row), icons["reload"]
        )
        self._menu_action(
            menu, "Duplicate tab", lambda: self._duplicate_tab(row), icons["duplicate"]
        )
        self._menu_action(
            menu, "Copy URL", lambda: self._copy_tab_url(row), icons["copy"]
        )
        tab_url = self.views[row].url().toString()
        tab_bookmarked = self.bookmarks.find_by_url(tab_url) is not None
        self._menu_action(
            menu,
            "Bookmark tab",
            lambda: self._toggle_bookmark_tab(row),
            icons["bookmark_remove" if tab_bookmarked else "bookmark_add"],
            checked=tab_bookmarked,
        )
        menu.addSeparator()
        close_action = self._menu_action(
            menu, "Close tab\tCtrl+W", lambda: self.close_tab(row), icons["close"]
        )
        close_action.setEnabled(len(self.views) > 1)

        others_action = self._menu_action(
            menu,
            "Close other tabs",
            lambda: self._close_other_tabs(row),
            icons["close_others"],
        )
        others_action.setEnabled(len(self.views) > 1)

        right_action = self._menu_action(
            menu,
            "Close tabs to the right",
            lambda: self._close_tabs_right(row),
            icons["activate"],
        )
        right_action.setEnabled(row < len(self.views) - 1)

        menu.addSeparator()
        self._menu_action(
            menu, "Reopen closed tab", self.reopen_last_tab, icons["reopen"]
        )
        menu.exec(position)

    def _activate_tab(self, row: int) -> None:
        if 0 <= row < self.tabs.count():
            self.tabs.setCurrentIndex(row)

    def _reload_tab(self, row: int) -> None:
        self._activate_tab(row)
        self.reload()

    def _duplicate_tab(self, row: int) -> None:
        if 0 <= row < len(self.views):
            self.new_tab(self.views[row].url().toString())

    def _copy_tab_url(self, row: int) -> None:
        if 0 <= row < len(self.views):
            QApplication.clipboard().setText(self.views[row].url().toString())

    def _copy_current_url(self) -> None:
        view = self.current_view()
        if view is not None:
            QApplication.clipboard().setText(view.url().toString())

    def _stop_current(self) -> None:
        view = self.current_view()
        if view is not None:
            view.stop()

    # ------------------------------------------------------------- bookmarks
    def _current_page_info(self) -> Dict[str, str]:
        view = self.current_view()
        if view is None:
            return {"title": "", "url": ""}
        return {"title": view.title().strip(), "url": view.url().toString()}

    def _sync_bookmark_state(self) -> None:
        page = self._current_page_info()
        bookmarked = self.bookmarks.find_by_url(page["url"]) is not None
        self.bookmark_button.setIcon(self._bookmark_icons[bookmarked])
        verb = "Remove bookmark" if bookmarked else "Bookmark this page"
        self.bookmark_button.setToolTip(f"{verb} (Ctrl+D)")

    def toggle_bookmark_current(self) -> None:
        view = self.current_view()
        if view is None:
            return
        url = canonical_url(view.url().toString())
        if not url:
            return

        existing = self.bookmarks.find_by_url(url)
        if existing is not None:
            self.bookmarks.remove(existing.id)
        else:
            title = view.title().strip() or url
            self.bookmarks.add(url, title)
        self._sync_bookmark_state()

    def toggle_bookmark_link(self, url: str, title: str = "") -> None:
        """Add or remove a bookmark for a link from the page context menu."""

        clean_url = canonical_url(url)
        if not clean_url:
            return

        existing = self.bookmarks.find_by_url(clean_url)
        if existing is not None:
            self.bookmarks.remove(existing.id)
        else:
            self.bookmarks.add(clean_url, plain_text(title))
        self._sync_bookmark_state()

    def _toggle_bookmark_tab(self, row: int) -> None:
        self._activate_tab(row)
        self.toggle_bookmark_current()

    def open_bookmark_manager(self) -> None:
        if self.bookmark_manager is None:
            self.bookmark_manager = BookmarkManager(
                self.bookmarks, self.config, self._current_page_info, self
            )
            self.bookmark_manager.openRequested.connect(self.open_location)
            self.bookmark_manager.bookmarksChanged.connect(self._on_bookmarks_changed)
        else:
            self.bookmark_manager.refresh()
        self.bookmark_manager.show()
        self.bookmark_manager.raise_()
        self.bookmark_manager.activateWindow()

    def open_media_diagnostics(self) -> None:
        self.new_tab("dyweb:media")

    def _on_bookmarks_changed(self) -> None:
        self._sync_bookmark_state()

    def _close_other_tabs(self, row: int) -> None:
        if not 0 <= row < len(self.views):
            return
        keep = self.views[row]
        for index in reversed(range(len(self.views))):
            if self.views[index] is not keep:
                self.close_tab(index)

    def _close_tabs_right(self, row: int) -> None:
        for view in list(self.views[row + 1 :]):
            self.close_tab(self.views.index(view))

    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _make_button(
        self,
        icon: QIcon,
        tooltip: str,
        slot: Any,
        parent: Optional[QWidget] = None,
        object_name: str = "nav_button",
        fixed: bool = True,
    ) -> QToolButton:
        button = QToolButton(parent if parent is not None else self)
        button.setObjectName(object_name)
        button.setIcon(icon)
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tooltip)
        if fixed:
            button.setFixedSize(30, 26)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda *_args: slot())
        return button

    def _install_shortcuts(self) -> None:
        bindings = (
            ("Ctrl+T", self.new_tab),
            ("Ctrl+W", self.close_current_tab),
            ("Ctrl+L", self.focus_url_bar),
            ("Alt+D", self.focus_url_bar),
            ("Ctrl+Tab", self.next_tab),
            ("Ctrl+Shift+Tab", self.previous_tab),
            ("Ctrl+R", self.reload),
            ("F5", self.reload),
            ("Alt+Left", self.go_back),
            ("Alt+Right", self.go_forward),
            ("Alt+B", self._toggle_adblock),
            ("Ctrl+F", self.show_find_bar),
            ("F3", self.find_next),
            ("Shift+F3", self.find_previous),
            ("Ctrl+D", self.toggle_bookmark_current),
            ("Ctrl+Shift+B", self.open_bookmark_manager),
            ("Ctrl+Shift+T", self.reopen_last_tab),
        )
        for sequence, slot in bindings:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(slot)

    # ---------------------------------------------------------------- session
    def _queue_session_save(self) -> None:
        if not self._restoring:
            self.session.queue_save()

    def session_state(self) -> Dict[str, Any]:
        """Return a serialisable snapshot of this window."""

        tabs = []
        for view in self.views:
            url = view.url().toString()
            tabs.append(
                {
                    "url": "" if url in ("", "about:blank") else url,
                    "title": view.title().strip(),
                }
            )
        active = self.tabs.currentIndex()
        return {
            "tabs": tabs,
            "active_tab": active if active >= 0 else 0,
            "sidebar_open": bool(self._sidebar_open),
            "geometry": [self.x(), self.y(), self.width(), self.height()],
            "maximized": self.isMaximized(),
        }

    def attach_child_window(self, child: "BrowserWindow") -> None:
        """Track a second window (including restored ones) for this session."""

        if child in self._child_windows:
            return
        self._child_windows.append(child)
        child.destroyed.connect(lambda *_: self._forget_child_window(child))

    def _forget_child_window(self, child: "BrowserWindow") -> None:
        if child in self._child_windows:
            self._child_windows.remove(child)

    # ------------------------------------------------------------------- tabs
    def current_view(self) -> Optional[QWebEngineView]:
        if not self.views:
            return None
        index = self.tabs.currentIndex()
        if 0 <= index < len(self.views):
            return self.views[index]
        return None

    def _on_new_window_requested(self, request: QWebEngineNewWindowRequest) -> None:
        """Open WebEngine new-tab/new-window requests in dyweb chrome."""

        try:
            url = str(request.requestedUrl().toString() or "")
            destination = request.destination()
        except Exception:
            return
        url = url or None
        destinations = QWebEngineNewWindowRequest.DestinationType

        if destination in (
            destinations.InNewTab,
            destinations.InNewBackgroundTab,
        ):
            previous = self.tabs.currentIndex()
            view = self.new_tab(url)
            if destination == destinations.InNewBackgroundTab:
                self.tabs.setCurrentIndex(previous)
            request.openIn(view.page())
            return

        if destination in (destinations.InNewWindow, destinations.InNewDialog):
            child = BrowserWindow(self.config, self.profile, session=self.session)
            child.show()
            self.attach_child_window(child)
            if url:
                child.open_location(url)
            target = child.current_view()
            if target is not None:
                request.openIn(target.page())
            return


    def _bookmark_signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(
            (bookmark.id, bookmark.title, bookmark.url)
            for bookmark in self.bookmarks.all()
        )

    def _new_tab_markup(self) -> str:
        bookmarks = [bookmark.to_dict() for bookmark in self.bookmarks.all()]
        return new_tab_html(self.config, bookmarks)

    def _create_view(self, load_new_tab: bool = True) -> QWebEngineView:
        view = BrowserWebView(self, self.stack)
        page = QWebEnginePage(self.profile, view)
        background = QColor(str(self.config["colors"]["background"]))
        # Set the page colour before handing the page to the view so Chromium
        # never paints its default white frame during initialisation.
        page.setBackgroundColor(background)
        view.setPage(page)

        # Give the native widget a matching opaque backing store as well.
        view.setAutoFillBackground(True)
        palette = view.palette()
        palette.setColor(QPalette.ColorRole.Window, background)
        view.setPalette(palette)

        page.fullScreenRequested.connect(self._on_fullscreen_requested)
        page.newWindowRequested.connect(self._on_new_window_requested)
        self._key_filter.attach(view)
        page.iconChanged.connect(lambda icon, v=view: self._on_icon_changed(v, icon))

        view.urlChanged.connect(lambda url, v=view: self._on_url_changed(v, url))
        view.titleChanged.connect(
            lambda title, v=view: self._on_title_changed(v, title)
        )
        view.loadStarted.connect(lambda v=view: self._on_load_started(v))
        view.loadFinished.connect(
            lambda ok, v=view: self._on_load_finished(v, ok)
        )

        if load_new_tab:
            view._dyweb_bookmark_signature = self._bookmark_signature()
            view.setHtml(self._new_tab_markup(), NEW_TAB_URL)
        return view

    def _register_view(self, view: QWebEngineView) -> None:
        index = self.stack.addWidget(view)
        self.views.append(view)
        self.tabs.insertTab(index, "New tab")
        self.tabs.setCurrentIndex(index)
        self.tabs.setTabUrl(index, view.url().toString())

    def _schedule_new_tab_prewarm(self, delay_ms: int = 500) -> None:
        if self._prewarm_pending or len(self._new_tab_pool) >= NEW_TAB_POOL_SIZE:
            return
        self._prewarm_pending = True
        self._prewarm_timer.start(delay_ms)

    def _prewarm_new_tab(self) -> None:
        self._prewarm_pending = False
        if len(self._new_tab_pool) >= NEW_TAB_POOL_SIZE:
            return
        view = self._create_view(load_new_tab=True)
        view.hide()
        self._new_tab_pool.append(view)

    def new_tab(self, url: Optional[str] = None) -> QWebEngineView:
        self._set_sidebar_open(True, animated=bool(self.views))
        if url is None and self._new_tab_pool:
            view = self._new_tab_pool.pop(0)
            signature = self._bookmark_signature()
            if getattr(view, "_dyweb_bookmark_signature", None) != signature:
                view.setHtml(self._new_tab_markup(), NEW_TAB_URL)
                view._dyweb_bookmark_signature = signature
            self._schedule_new_tab_prewarm()
        else:
            view = self._create_view(load_new_tab=url is None)

        self._register_view(view)

        if url:
            target = resolve_location(str(url), self.config)
            if not self._load_internal_page(view, target):
                self.adblocker.prepare_navigation(target)
                view.setUrl(target)

        self._sync_bookmark_state()
        self.focus_web_view()
        self._queue_session_save()
        return view

    def close_tab(self, index: int) -> None:
        if index < 0 or index >= len(self.views):
            return

        view = self.views.pop(index)
        url = view.url().toString()
        if url:
            self._last_closed.append(url)
        self._key_filter.detach(view)
        self._loading_views.discard(view)
        self.stack.removeWidget(view)
        view.deleteLater()
        self.tabs.removeTab(index)

        if not self.views:
            # Last tab: close the window; the app quits on last-window-closed.
            self.session.save_now()
            QApplication.instance().closeAllWindows()
            return

        self.stack.setCurrentIndex(max(0, self.tabs.currentIndex()))
        self._sync_url_bar()
        self._sync_url_icon()
        self._update_nav_state()
        self._sync_bookmark_state()
        self.focus_web_view()
        self._queue_session_save()

    def close_current_tab(self) -> None:
        self.close_tab(self.tabs.currentIndex())

    def next_tab(self) -> None:
        count = self.tabs.count()
        if count > 1:
            self._open_sidebar()
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + 1) % count)

    def previous_tab(self) -> None:
        count = self.tabs.count()
        if count > 1:
            self._open_sidebar()
            self.tabs.setCurrentIndex((self.tabs.currentIndex() - 1) % count)

    def _on_tab_changed(self, index: int) -> None:
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
        self._sync_url_bar()
        self._sync_url_icon()
        self._update_nav_state()
        self._sync_bookmark_state()
        self.focus_web_view()
        self._queue_session_save()

    def _on_title_changed(self, view: QWebEngineView, title: str) -> None:
        try:
            index = self.views.index(view)
        except ValueError:
            return
        self.tabs.setTabText(index, (title or "New tab")[:48])

    def _on_url_changed(self, view: QWebEngineView, url: QUrl) -> None:
        try:
            index = self.views.index(view)
        except ValueError:
            return
        if is_media_diagnostics_url(url):
            self.tabs.setTabUrl(index, "dyweb:media")
        else:
            self.tabs.setTabUrl(index, url.toString())
        if view is self.current_view():
            self._sync_url_bar()
            self._sync_bookmark_state()
        self._queue_session_save()

    def _on_icon_changed(self, view: QWebEngineView, icon: QIcon) -> None:
        try:
            index = self.views.index(view)
        except ValueError:
            return
        self.tabs.setTabIcon(index, icon)
        if view is self.current_view():
            self._sync_url_icon()

    def _on_load_started(self, view: QWebEngineView) -> None:
        try:
            index = self.views.index(view)
        except ValueError:
            return
        self._loading_views.add(view)
        self.tabs.setTabLoading(index, True)
        if view is self.current_view():
            self._update_nav_state()

    def _on_load_finished(self, view: QWebEngineView, _ok: bool) -> None:
        try:
            index = self.views.index(view)
        except ValueError:
            return
        self._loading_views.discard(view)
        self.tabs.setTabLoading(index, False)
        if view is self.current_view():
            self._update_nav_state()
            self._sync_url_icon()

    def _sync_url_icon(self) -> None:
        view = self.current_view()
        icon = view.icon() if view is not None else QIcon()
        if icon.isNull():
            icon = self._default_favicon
        self._url_icon_action.setIcon(icon)

    def _update_nav_state(self) -> None:
        view = self.current_view()
        loading = view is not None and view in self._loading_views
        self.reload_button.setIcon(self._stop_icon if loading else self._reload_icon)
        self.reload_button.setToolTip(
            "Stop (Esc)" if loading else "Reload (Ctrl+R)"
        )

    def _on_fullscreen_requested(self, request: Any) -> None:
        request.accept()
        if request.toggleOn():
            self.showFullScreen()
        else:
            self.showNormal()

    # -------------------------------------------------------------- navigation
    def _load_internal_page(self, view: QWebEngineView, url: QUrl) -> bool:
        if is_media_diagnostics_url(url):
            view.setHtml(media_diagnostics_html(self.config), MEDIA_DIAGNOSTICS_URL)
            return True
        return False

    def navigate_from_bar(self) -> None:
        text = self.url_bar.text().strip()
        view = self.current_view()
        if view is None:
            view = self.new_tab()
        if text:
            target = resolve_location(text, self.config)
            if not self._load_internal_page(view, target):
                view.setUrl(target)
        self.focus_web_view()

    def focus_url_bar(self, text: Optional[str] = None) -> None:
        self._open_sidebar()
        if text is not None:
            self.url_bar.setText(text)
        self.url_bar.setFocus()
        if text is None:
            self.url_bar.selectAll()
        else:
            self.url_bar.setCursorPosition(len(text))

    def open_location(self, text: str) -> None:
        view = self.current_view()
        if view is None:
            view = self.new_tab()
        target = resolve_location(text, self.config)
        if not self._load_internal_page(view, target):
            self.adblocker.prepare_navigation(target)
            view.setUrl(target)

    def reopen_last_tab(self) -> None:
        if not self._last_closed:
            return
        url = self._last_closed.pop()
        self.new_tab(None if url in ("about:blank",) else url)

    def focus_web_view(self) -> None:
        view = self.current_view()
        if view is None:
            return
        self._key_filter.attach_proxy(view)
        proxy = view.focusProxy()
        (proxy if proxy is not None else view).setFocus()

    def escape(self) -> None:
        if self.find_bar.isVisible():
            self.hide_find_bar()
            self.focus_web_view()
            return
        if self.url_bar.hasFocus():
            self.url_bar.clearFocus()
            self.focus_web_view()
            return
        view = self.current_view()
        if view is not None:
            view.stop()

    def reload(self) -> None:
        view = self.current_view()
        if view is None:
            return
        if view in self._loading_views:
            view.stop()
        else:
            self.adblocker.prepare_navigation(view.url().toString())
            view.reload()

    def go_back(self) -> None:
        view = self.current_view()
        if view is not None:
            view.back()

    def go_forward(self) -> None:
        view = self.current_view()
        if view is not None:
            view.forward()

    def _toggle_adblock(self) -> None:
        self.adblock_button.setChecked(not self.adblock_button.isChecked())

    def _on_adblock_toggled(self, enabled: bool) -> None:
        if enabled:
            self.adblocker.ensure_filter_engine()
        self.adblocker.set_enabled(enabled)
        self.adblocker.install_scripts(self.profile, CONFIG_DIR / "userscripts")
        self.adblock_button.setIcon(self._adblock_icons[enabled])
        self._adblock_button_tooltip(enabled)
        if not self._restoring:
            self.browser_config["adblock_enabled"] = bool(enabled)
            self.session.set_setting("adblock_enabled", bool(enabled))

    def _adblock_button_tooltip(self, enabled: bool) -> None:
        state = "on" if enabled else "off"
        self.adblock_button.setToolTip(f"Ad blocking: {state} (Alt+B)")

    # ------------------------------------------------------------------- find
    def show_find_bar(self) -> None:
        self.find_bar.show()
        self.find_bar.setFocus()
        self.find_bar.selectAll()

    def hide_find_bar(self) -> None:
        self.find_bar.hide()
        self.find_bar.clear()
        view = self.current_view()
        if view is not None:
            view.page().findText("", QWebEnginePage.FindFlag(0))

    def _on_find_text(self, text: str) -> None:
        view = self.current_view()
        if view is None:
            return
        self._find_query = text
        flags = QWebEnginePage.FindFlag(0)
        view.page().findText(text, flags)

    def find_next(self, backwards: bool = False) -> None:
        text = self._find_query or self.find_bar.text()
        if not text:
            self.show_find_bar()
            return
        flags = (
            QWebEnginePage.FindFlag.FindBackward
            if backwards
            else QWebEnginePage.FindFlag(0)
        )
        view = self.current_view()
        if view is not None:
            view.page().findText(text, flags)

    def find_previous(self) -> None:
        self.find_next(backwards=True)

    def _sync_url_bar(self) -> None:
        if self.url_bar.hasFocus():
            return
        view = self.current_view()
        if view is None:
            self.url_bar.clear()
            return
        url = view.url()
        if url.isEmpty() or url.scheme() in ("about", "chrome"):
            self.url_bar.clear()
        elif is_media_diagnostics_url(url):
            self.url_bar.setText("dyweb:media")
        else:
            self.url_bar.setText(url.toString())

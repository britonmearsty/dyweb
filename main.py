"""dyweb entry point: Wayland/Chromium environment, Qt app and web engine setup."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# Config and session settings are read before any QApplication exists.
from browser.session import (  # noqa: E402
    SessionManager,
    apply_session_settings,
    load_session,
    session_path,
)
from browser.theme import load_config, stylesheet  # noqa: E402


def configure_environment(config: Dict[str, Any]) -> None:
    """Set Wayland-friendly defaults before QApplication / QtWebEngine start."""

    if not os.environ.get("QT_QPA_PLATFORM"):
        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        if os.environ.get("WAYLAND_DISPLAY") or session_type == "wayland":
            os.environ["QT_QPA_PLATFORM"] = "wayland"
        # Otherwise leave it unset: Qt falls back to xcb / the available plugin.

    flags = config.get("browser", {}).get("chromium_flags", [])
    if isinstance(flags, str):
        flags = flags.split()
    flag_list: List[str] = [str(flag) for flag in flags if str(flag).strip()]
    automation_flag = "--disable-blink-features=AutomationControlled"
    if automation_flag not in flag_list:
        flag_list.append(automation_flag)
    if flag_list and not os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS"):
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flag_list)


def install_message_filters(config: Dict[str, Any]) -> None:
    """Hide known harmless Qt warnings.

    Qt WebEngine probes Vulkan even when both Qt and Chromium are using the
    OpenGL/ANGLE backend. Systems with the Vulkan loader but no ICD (common on
    minimal Hyprland setups) emit harmless qWarnings during this probe.
    Wayland text-input focus churn can also emit harmless disableSurface warnings.
    """

    browser = config.get("browser", {})
    suppress_vulkan = bool(browser.get("suppress_vulkan_warnings", True))
    suppress_wayland = bool(browser.get("suppress_wayland_textinput_warnings", True))
    if not suppress_vulkan and not suppress_wayland:
        return

    from PySide6.QtCore import qInstallMessageHandler

    vulkan_prefixes = (
        "failed to create vulkan instance:",
        "failed to create platform vulkan instance",
        "qvulkaninstance: failed to initialize vulkan",
        "this plugin does not support createplatformvulkaninstance",
    )

    def handler(_mode: Any, _context: Any, message: str) -> None:
        normalized = message.strip().lower()
        if suppress_vulkan and any(
            normalized.startswith(prefix) for prefix in vulkan_prefixes
        ):
            return
        if (
            suppress_wayland
            and "qwaylandtextinputv3::disablesurface" in normalized
            and "trying to disable" in normalized
        ):
            return
        sys.stderr.write(f"{message}\n")
        sys.stderr.flush()

    qInstallMessageHandler(handler)


def configure_web_engine(config: Dict[str, Any]) -> Any:
    """Create and configure the browser's WebEngine profile from theme.json.

    A named profile is used instead of Qt's off-the-record default profile so
    cookies can persist across launches. The profile is returned and must be
    passed to every tab's QWebEnginePage.
    """

    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings

    profile = QWebEngineProfile("dyweb")
    browser = config.get("browser", {})

    # Keep Qt WebEngine's native UA by default. A UA laundered into stock-Chrome
    # shape is currently rejected by Google sign-in, while the native token
    # (with its extra product token) is accepted. Only an explicit config value
    # overrides it, and it must then be kept consistent for the whole profile.
    user_agent = str(browser.get("user_agent", "")).strip()
    if user_agent:
        profile.setHttpUserAgent(user_agent)

    # A named profile with forced-persistent storage keeps cookies, localStorage,
    # and TLS session state across launches instead of resetting to a fresh
    # off-the-record identity on every start.
    if bool(browser.get("persistent_cookies", True)):
        data_root = Path(
            os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
        )
        storage = data_root / "dyweb"
        cache = storage / "cache"
        try:
            storage.mkdir(parents=True, exist_ok=True)
            cache.mkdir(parents=True, exist_ok=True)
            profile.setPersistentStoragePath(str(storage))
            profile.setCachePath(str(cache))
            policy_holder = getattr(
                QWebEngineProfile, "PersistentCookiesPolicy", QWebEngineProfile
            )
            policy = getattr(policy_holder, "ForcePersistentCookies", None)
            if policy is not None:
                profile.setPersistentCookiesPolicy(policy)
        except OSError:
            pass

    settings = profile.settings()
    attributes = {
        "JavascriptEnabled": True,
        "JavascriptCanOpenWindows": True,
        "LocalStorageEnabled": True,
        "ScrollAnimatorEnabled": True,
        "PlaybackRequiresUserGesture": bool(
            browser.get("playback_requires_user_gesture", False)
        ),
        "FullScreenSupportEnabled": True,
        "Accelerated2dCanvasEnabled": True,
        "WebGLEnabled": True,
        "PluginsEnabled": bool(browser.get("plugins_enabled", False)),
        "ForceDarkMode": bool(browser.get("force_dark_mode", True)),
    }

    # Scoped enum on modern PySide6; fallback covers older enum exposure.
    enum_holder = getattr(QWebEngineSettings, "WebAttribute", QWebEngineSettings)
    for name, value in attributes.items():
        attribute = getattr(enum_holder, name, None)
        if attribute is not None:
            settings.setAttribute(attribute, value)

    return profile


def main(argv: Optional[List[str]] = None) -> int:
    config = load_config()
    storage_path = session_path(config)
    saved_session = load_session(storage_path)
    # Runtime toggles (sidebar mode, ad blocking) live in the session file so
    # user edits to theme.json are never overwritten by the browser.
    config = apply_session_settings(config, saved_session)
    configure_environment(config)

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from browser.window import BrowserWindow

    install_message_filters(config)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(list(sys.argv if argv is None else argv))
    app.setApplicationName("dyweb")
    app.setOrganizationName("dyweb")
    app.setQuitOnLastWindowClosed(True)
    app.setStyleSheet(stylesheet(config))

    profile = configure_web_engine(config)

    session = SessionManager(storage_path, initial=saved_session)
    # closeEvent runs before aboutToQuit, so windows are still registered here.
    app.aboutToQuit.connect(session.save_now)

    records = saved_session.get("windows", [])
    window = BrowserWindow(
        config, profile, session=session, restore=records[0] if records else None
    )
    window.show()
    for record in records[1:]:
        child = BrowserWindow(config, profile, session=session, restore=record)
        child.show()
        window.attach_child_window(child)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

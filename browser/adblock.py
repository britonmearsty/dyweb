"""Request-time domain blocking plus cosmetic/script injection for dyweb."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from PySide6.QtCore import QByteArray, QObject
from PySide6.QtWebEngineCore import (
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)

from .filter_engine import FilterEngine
from .paths import config_dir

CONFIG_DIR = config_dir()
DEFAULT_BLOCKLIST = CONFIG_DIR / "blocklist.txt"
DEFAULT_DNS_BLOCKLIST = CONFIG_DIR / "dns-blocklist.txt"
COSMETIC_SCRIPT_NAME = "__dyweb_cosmetic_css"
USER_AGENT_SCRIPT_NAME = "__dyweb_user_agent_spoof"
USER_AGENT_READY_SCRIPT_NAME = "__dyweb_user_agent_spoof_ready"
USERSCRIPT_PREFIX = "dyweb_user_"

# Google sign-in loads bot-guard telemetry from these hosts. Blocking or
# decorating those requests is a reliable way to trigger an instant CAPTCHA
# loop, so ad blocking and cosmetic/script injection are skipped for them.
INJECT_EXCLUDED_HOSTS = ("accounts.google.com", "gstatic.com")

# Hosts that must stay reachable even when a DNS list says otherwise. Google's
# consent endpoint is here because blocking it can cause repeated consent
# prompts rather than fewer ads.
DEFAULT_ALLOWLIST = ("fundingchoicesmessages.google.com",)

# Conservative URL patterns for ad endpoints served from otherwise allowed
# hosts. Never applied to top-level navigations, so a page whose URL merely
# contains one of these strings still loads normally.
URL_BLOCK_PATTERNS = (
    "/pagead/",
    "/adsbygoogle",
    "/show_ads",
    "/adiframe",
    "/ads/ga-audiences",
    "/googleadservices.com/",
    "/analytics.js",
    "/ga.js",
    "/gtm.js",
)

# Qt request types mapped to Brave engine request types. Workers and prefetch
# requests are deliberately "other": treating them as scripts caused false
# positives on ordinary application traffic.
RT = QWebEngineUrlRequestInfo.ResourceType
RESOURCE_TYPE_MAP = {
    RT.ResourceTypeSubFrame: "sub_frame",
    RT.ResourceTypeStylesheet: "stylesheet",
    RT.ResourceTypeScript: "script",
    RT.ResourceTypeImage: "image",
    RT.ResourceTypeFontResource: "font",
    RT.ResourceTypeMedia: "media",
    RT.ResourceTypeXhr: "xmlhttprequest",
    RT.ResourceTypeJson: "xmlhttprequest",
    RT.ResourceTypePing: "ping",
    RT.ResourceTypeObject: "object",
    RT.ResourceTypeCspReport: "csp_report",
    RT.ResourceTypeWebSocket: "websocket",
}

# Conservative selectors: broad tokens like [class*="ad"] would hide "header".
COSMETIC_CSS = """
ins.adsbygoogle,
iframe[src*="doubleclick"],
iframe[src*="googleadservices"],
[id*="google_ads"],
[id*="ad-banner"],
[id*="ad-container"],
[class~="adsbygoogle"],
[class~="advertisement"],
[class~="ad-banner"],
[class~="ad-container"],
[class~="sponsored"],
[class*="advertisement-"],
[class*="ad-slot"],
[class*="adunit-"],
[id*="adunit-"],
[data-ad-slot],
[data-ad-client],
[data-ad-format],
iframe[title="Advertisement"],
iframe[src*="googlesyndication"],
ins[data-ad-client] {
    display: none !important;
}
"""


def _parse_entry(line: str) -> Optional[Tuple[str, bool]]:
    """Parse one filter line into ``(hostname, is_exception)``.

    Accepts plain domains, ``||domain^``, hosts-file rows, leading dots and
    ``@@`` exceptions. Rules with regexes, paths or other ABP options are
    skipped; a request interceptor can only act on the hostname.
    """

    entry = line.strip()
    if not entry or entry.startswith(("#", "!", "[")):
        return None

    exception = entry.startswith("@@")
    if exception:
        entry = entry[2:].strip()

    if entry.startswith("/") and entry.endswith("/"):
        return None
    if "$" in entry:
        entry = entry.split("$", 1)[0]

    if entry.startswith("||"):
        entry = entry[2:]
    elif entry.startswith("|"):
        entry = entry[1:]

    parts = entry.split()
    if len(parts) > 1:
        # e.g. "0.0.0.0 ads.example.com" -> take the hostname, not the IP.
        non_numeric = [
            part
            for part in parts
            if not part.replace(".", "").isdigit() and ":" not in part
        ]
        entry = non_numeric[-1] if non_numeric else parts[-1]

    entry = (
        entry.split("/", 1)[0]
        .rstrip("^")
        .lower()
        .rstrip(".")
        .strip("|")
    )
    if entry.startswith("*."):
        entry = entry[2:]
    entry = entry.lstrip("*.").strip()

    if not entry or any(ch.isspace() for ch in entry):
        return None
    if "." not in entry and entry != "localhost":
        return None
    if any(not (ch.isalnum() or ch in "-._") for ch in entry):
        return None
    return entry, exception


def _normalise_domain(line: str) -> Optional[str]:
    """Return the hostname from one blocklist line, or None to skip it."""

    parsed = _parse_entry(line)
    return parsed[0] if parsed is not None else None


def load_filter_rules(
    paths: Iterable[Union[str, Path]],
) -> Tuple[Set[str], Set[str]]:
    """Read several lists into ``(blocked_domains, allowed_domains)``."""

    blocked: Set[str] = set()
    allowed: Set[str] = set()
    for path in paths:
        try:
            lines: Iterable[str] = Path(path).read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError:
            continue
        for line in lines:
            # Fast path for normalised plain-domain lists (the bundled DNS
            # list): most lines are just "example.com".
            if line and line[0] not in "#![|@/" and "^" not in line and "$" not in line:
                domain = line.strip().lower()
                if domain and " " not in domain and "." in domain:
                    blocked.add(domain)
                    continue
            parsed = _parse_entry(line)
            if parsed is None:
                continue
            domain, exception = parsed
            (allowed if exception else blocked).add(domain)

    # An explicit exception always wins over a blocked entry in any list.
    blocked.difference_update(allowed)
    return blocked, allowed


def load_blocklist(path: Optional[Union[str, Path]] = None) -> Set[str]:
    """Read a single blocklist file into a set of normalised domains."""

    blocklist_path = Path(path) if path is not None else DEFAULT_BLOCKLIST
    blocked, _ = load_filter_rules([blocklist_path])
    return blocked


def _host_in_set(host: str, domains: Set[str]) -> bool:
    if not host or not domains:
        return False
    host = host.lower().rstrip(".")
    if host in domains:
        return True
    labels = host.split(".")
    return any(".".join(labels[index:]) in domains for index in range(1, len(labels)))


def domain_matches(host: str, domains: Set[str], allowed: Optional[Set[str]] = None) -> bool:
    """True when *host* equals a blocked domain or is its subdomain."""

    if allowed and _host_in_set(host, allowed):
        return False
    return _host_in_set(host, domains)


def is_injection_excluded(host: str) -> bool:
    """True for Google sign-in hosts that must receive untouched traffic."""

    return _host_in_set(host, set(INJECT_EXCLUDED_HOSTS))


def is_block_excluded(host: str, allowed: Set[str]) -> bool:
    """True when a host is protected by a built-in or user allowlist entry."""

    return is_injection_excluded(host) or _host_in_set(host, allowed)


def script_guard(excluded_hosts: Iterable[str] = ()) -> str:
    """JS prefix that makes an injected script no-op on excluded hosts."""

    domains = json.dumps(
        sorted(set(INJECT_EXCLUDED_HOSTS) | {str(host).lower() for host in excluded_hosts})
    )
    return (
        "var __dywebHost = location.hostname.toLowerCase();"
        "if (" + domains + ".some(function (d) {"
        "return __dywebHost === d || __dywebHost.slice(-(d.length + 1)) === '.' + d;"
        "})) return;"
    )


def _new_script(
    name: str,
    source: str,
    injection_point: QWebEngineScript.InjectionPoint,
    world_id: QWebEngineScript.ScriptWorldId,
) -> QWebEngineScript:
    script = QWebEngineScript()
    script.setName(name)
    script.setSourceCode(source)
    script.setInjectionPoint(injection_point)
    script.setWorldId(world_id)
    script.setRunsOnSubFrames(True)
    return script


def create_cosmetic_script(
    excluded_hosts: Iterable[str] = (), css: Optional[str] = None
) -> QWebEngineScript:
    """Build the CSS-injection script (runs once the DOM is ready)."""

    source = (
        "(function () {"
        + script_guard(excluded_hosts)
        + "var style = document.createElement('style');"
        "style.type = 'text/css';"
        "style.textContent = " + json.dumps(css if css is not None else COSMETIC_CSS) + ";"
        "(document.head || document.documentElement).appendChild(style);"
        "})();"
    )
    return _new_script(
        COSMETIC_SCRIPT_NAME,
        source,
        QWebEngineScript.InjectionPoint.DocumentReady,
        QWebEngineScript.ScriptWorldId.ApplicationWorld,
    )


def create_user_agent_scripts(
    overrides: Dict[str, str],
) -> List[QWebEngineScript]:
    """Make JS see the same UA as the interceptor's HTTP header on a host.

    The request interceptor only rewrites the ``User-Agent`` header; without
    this, ``navigator.userAgent`` still reports the profile's UA and a site can
    spot the mismatch. Two injection points are used: DocumentCreation beats
    page scripts, DocumentReady re-applies it if Chromium resets the accessor.

    Prefer leaving ``user_agent_overrides`` empty. Host-scoped UA changes also
    disagree with ``navigator.userAgentData``/``Sec-CH-UA`` and currently get
    rejected on Google sign-in; this exists only for sites where that is safe.
    """

    if not overrides:
        return []

    mapping = json.dumps(overrides)
    source = (
        "(function () {"
        "var ua = " + mapping + ";"
        "var host = location.hostname.toLowerCase();"
        "for (var domain in ua) {"
        "if (host === domain || host.slice(-(domain.length + 1)) === '.' + domain) {"
        "Object.defineProperty(Navigator.prototype, 'userAgent', {"
        "get: function () { return ua[domain]; }, configurable: true"
        "});"
        "break;"
        "}"
        "}"
        "})();"
    )
    return [
        _new_script(
            USER_AGENT_SCRIPT_NAME,
            source,
            QWebEngineScript.InjectionPoint.DocumentCreation,
            QWebEngineScript.ScriptWorldId.MainWorld,
        ),
        _new_script(
            USER_AGENT_READY_SCRIPT_NAME,
            source,
            QWebEngineScript.InjectionPoint.DocumentReady,
            QWebEngineScript.ScriptWorldId.MainWorld,
        ),
    ]


def load_userscripts(
    directory: Optional[Union[str, Path]] = None,
    injection_point: QWebEngineScript.InjectionPoint = QWebEngineScript.InjectionPoint.DocumentCreation,
    excluded_hosts: Iterable[str] = (),
) -> List[QWebEngineScript]:
    """Load every ``*.js`` file in *directory* as a QWebEngineScript.

    Missing directories simply yield no scripts, so custom userscripts are
    entirely optional. Use ``QWebEngineScript.InjectionPoint.DocumentReady``
    for scripts that need to query the DOM on load.
    """

    if directory is None:
        return []
    script_dir = Path(directory)
    if not script_dir.is_dir():
        return []

    scripts: List[QWebEngineScript] = []
    for path in sorted(script_dir.glob("*.js")):
        try:
            source = path.read_text(encoding="utf-8")
        except OSError:
            continue
        wrapped = "(function () {" + script_guard(excluded_hosts) + source + "})();"
        scripts.append(
            _new_script(
                f"{USERSCRIPT_PREFIX}{path.stem}",
                wrapped,
                injection_point,
                QWebEngineScript.ScriptWorldId.UserWorld,
            )
        )
    return scripts


class AdBlocker(QWebEngineUrlRequestInterceptor):
    """Fast suffix-matching request blocker with install helpers."""

    def __init__(
        self,
        blocklist_path: Optional[Union[str, Path]] = None,
        enabled: bool = True,
        user_agent_overrides: Optional[Dict[str, str]] = None,
        parent: Optional[QObject] = None,
        additional_blocklist_paths: Optional[Iterable[Union[str, Path]]] = None,
        allowlist: Optional[Iterable[str]] = None,
        filter_engine: Optional[FilterEngine] = None,
        cosmetic_engine: bool = True,
    ) -> None:
        super().__init__(parent)
        self.enabled = bool(enabled)
        self.blocklist_path = Path(blocklist_path) if blocklist_path else DEFAULT_BLOCKLIST
        extra_paths = [Path(path) for path in (additional_blocklist_paths or ())]
        self.blocklist_paths = [self.blocklist_path] + extra_paths
        self.blocked_domains, list_allowed = load_filter_rules(self.blocklist_paths)

        user_allowed = {
            str(host).lower().strip().lstrip(".")
            for host in (allowlist or ())
            if str(host).strip()
        }
        self.allowed_domains = (
            list_allowed | user_allowed | set(DEFAULT_ALLOWLIST)
        )
        self.excluded_hosts = self.allowed_domains
        self.user_agent_overrides = {
            str(host).lower().lstrip("."): str(ua)
            for host, ua in (user_agent_overrides or {}).items()
        }
        self.filter_engine = filter_engine
        self.cosmetic_engine = bool(cosmetic_engine)
        self._profile: Optional[QWebEngineProfile] = None
        self._userscripts_dir: Optional[Union[str, Path]] = None
        self._current_url = ""
        self._scripts: List[QWebEngineScript] = []

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def toggle(self) -> bool:
        self.enabled = not self.enabled
        return self.enabled

    def reload_blocklist(self) -> int:
        self.blocked_domains, list_allowed = load_filter_rules(self.blocklist_paths)
        # Keep user exceptions even when a downloaded list changes.
        self.allowed_domains |= list_allowed
        self.excluded_hosts = self.allowed_domains
        return len(self.blocked_domains)

    def ensure_filter_engine(self) -> bool:
        """Load the compiled filter engine lazily if it was not loaded at start."""

        if self.filter_engine is None:
            return False
        if self.filter_engine.available:
            return True
        loaded = self.filter_engine.load()
        if loaded and self._profile is not None:
            self.prepare_navigation(self._current_url or "")
        return loaded

    def prepare_navigation(self, url: str) -> None:
        """Swap in per-site cosmetic selectors before a top-level load.

        QtWebEngine script sources are static per profile, so the stylesheet
        script is replaced just before navigating. Already-loaded pages keep
        the stylesheet they received when they opened.
        """

        if not isinstance(url, str):
            url = url.toString()
        self._current_url = url
        if not self.enabled or not self.cosmetic_engine or self.filter_engine is None:
            return
        if not self.filter_engine.available or not url or url.startswith("dyweb:"):
            return
        custom = self.filter_engine.cosmetic_css(url)
        self._install_cosmetic_script(COSMETIC_CSS + "\n" + custom)

    def _install_cosmetic_script(self, css: str) -> None:
        if self._profile is None:
            return
        collection = self._profile.scripts()
        for old_script in list(collection.find(COSMETIC_SCRIPT_NAME)):
            collection.remove(old_script)
        script = create_cosmetic_script(self.excluded_hosts, css)
        collection.insert(script)
        self._scripts = [
            item for item in self._scripts if item.name() != COSMETIC_SCRIPT_NAME
        ] + [script]

    @staticmethod
    def _matches_url_pattern(request: Any) -> bool:
        if request.resourceType() == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMainFrame:
            return False
        url = request.requestUrl().toString().lower()
        return any(pattern in url for pattern in URL_BLOCK_PATTERNS)

    def interceptRequest(self, request: Any) -> None:
        """Qt callback: called for every request on the profile."""

        host = request.requestUrl().host().lower().rstrip(".")

        # Optional per-host UA overrides (empty by default). They are applied
        # before ad blocking so they also work while ad blocking is toggled off.
        for suffix, user_agent in self.user_agent_overrides.items():
            if host == suffix or host.endswith("." + suffix):
                request.setHttpHeader(
                    QByteArray(b"User-Agent"), QByteArray(user_agent.encode("utf-8"))
                )
                break

        if not self.enabled or is_block_excluded(host, self.allowed_domains):
            return

        engine_result = None
        resource = request.resourceType()
        if (
            self.filter_engine is not None
            and self.filter_engine.available
            and resource != RT.ResourceTypeMainFrame
        ):
            url = request.requestUrl().toString()
            source = request.firstPartyUrl().toString() or url
            engine_result = self.filter_engine.check(
                url, source, RESOURCE_TYPE_MAP.get(resource, "other")
            )
            if engine_result is not None and engine_result.matched:
                request.block(True)
                return
            # An engine exception explicitly permits this request; do not let
            # the coarse DNS list or URL patterns override it.
            if engine_result is not None and engine_result.exception:
                return

        if domain_matches(host, self.blocked_domains, self.allowed_domains):
            request.block(True)
            return
        if self._matches_url_pattern(request):
            request.block(True)

    def install(self, profile: QWebEngineProfile) -> None:
        """Attach the interceptor to a profile before pages are created."""

        profile.setUrlRequestInterceptor(self)

    def install_scripts(
        self,
        profile: QWebEngineProfile,
        userscripts_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        """Install optional UA spoof, cosmetic CSS, and userscripts."""

        self._profile = profile
        self._userscripts_dir = userscripts_dir
        collection = profile.scripts()
        managed_names = {
            COSMETIC_SCRIPT_NAME,
            USER_AGENT_SCRIPT_NAME,
            USER_AGENT_READY_SCRIPT_NAME,
        }
        managed_names.update(
            script.name()
            for script in self._scripts
            if script.name().startswith(USERSCRIPT_PREFIX)
        )
        for name in managed_names:
            for old_script in list(collection.find(name)):
                collection.remove(old_script)

        # UA overrides and cosmetic CSS follow config; userscripts are always
        # loaded. No navigator.webdriver override: Google detects the redefine
        # itself, and the native value is already false with automation flags
        # disabled.
        self._scripts = list(create_user_agent_scripts(self.user_agent_overrides))
        if self.enabled:
            css = COSMETIC_CSS
            if (
                self.cosmetic_engine
                and self.filter_engine is not None
                and self.filter_engine.available
                and self._current_url
                and not self._current_url.startswith("dyweb:")
            ):
                css += "\n" + self.filter_engine.cosmetic_css(self._current_url)
            self._scripts.append(create_cosmetic_script(self.excluded_hosts, css))
        self._scripts.extend(load_userscripts(userscripts_dir, excluded_hosts=self.excluded_hosts))
        for script in self._scripts:
            collection.insert(script)

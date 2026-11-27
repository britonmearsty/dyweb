"""Internal dyweb pages and URL resolution helpers."""

from __future__ import annotations

import ipaddress
from html import escape as html_escape
from typing import Any, Dict, List, Optional
from urllib.parse import quote
import json

from PySide6.QtCore import QUrl

from .paths import resources_dir

RESOURCES_DIR = resources_dir()
NEW_TAB_URL = QUrl("about:blank")
MEDIA_DIAGNOSTICS_URL = QUrl("dyweb:media")


def search_template(config: Dict[str, Any]) -> str:
    return str(
        config.get("browser", {}).get(
            "search_engine", "https://www.google.com/search?q={query}"
        )
    )


def search_engine_name(template: str) -> str:
    """Derive a short engine name ('DuckDuckGo') from the search URL template."""

    labels = [part for part in QUrl(template).host().lower().split(".") if part]
    name = labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")
    branded = {
        "duckduckgo": "DuckDuckGo",
        "google": "Google",
        "bing": "Bing",
        "brave": "Brave",
    }
    return branded.get(name, name.capitalize() if name else "the web")


def new_tab_html(
    config: Dict[str, Any], bookmarks: Optional[List[Dict[str, str]]] = None
) -> str:
    """Render the bundled new-tab page using the active theme and search engine."""

    colors = config.get("colors", {})
    fonts = config.get("fonts", {})
    radii = config.get("radii", {})
    radius = radii.get("input", 0)
    radius = f"{radius}px" if isinstance(radius, (int, float)) else str(radius)
    template = search_template(config)
    bookmark_json = json.dumps(bookmarks or [], ensure_ascii=False)
    bookmark_json = (
        bookmark_json.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    html = (RESOURCES_DIR / "newtab.html").read_text(encoding="utf-8")
    replacements = {
        "__BACKGROUND__": str(colors.get("background", "#0a0712")),
        "__SURFACE__": str(colors.get("surface", "#140e24")),
        "__ACCENT__": str(colors.get("accent", "#7c5cff")),
        "__ACCENT_FAINT__": str(colors.get("accent_faint", "#7c5cff26")),
        "__TEXT__": str(colors.get("text", "#e4e0f0")),
        "__MUTED__": str(colors.get("text_muted", "#9a90b8")),
        "__BORDER__": str(colors.get("border", "#3a2f5c")),
        "__RADIUS__": radius,
        "__FONT__": str(fonts.get("ui", "sans-serif")),
        "__ENGINE_NAME__": html_escape(search_engine_name(template)),
        "__SEARCH_TEMPLATE__": json.dumps(template),
        "__BOOKMARKS_JSON__": bookmark_json,
    }
    for placeholder, value in replacements.items():
        html = html.replace(placeholder, value)
    return html


def media_diagnostics_html(config: Dict[str, Any]) -> str:
    """Render a small in-browser codec/DRM diagnostics page."""

    colors = config.get("colors", {})
    fonts = config.get("fonts", {})
    radii = config.get("radii", {})
    radius = radii.get("input", 0)
    radius = f"{radius}px" if isinstance(radius, (int, float)) else str(radius)
    browser = config.get("browser", {})
    flags = browser.get("chromium_flags", [])
    if isinstance(flags, str):
        flags = flags.split()
    flag_text = " ".join(str(flag) for flag in flags if str(flag).strip()) or "(none)"

    replacements = {
        "__BACKGROUND__": html_escape(str(colors.get("background", "#0a0712"))),
        "__SURFACE__": html_escape(str(colors.get("surface", "#140e24"))),
        "__SURFACE_ALT__": html_escape(str(colors.get("surface_alt", "#1c1433"))),
        "__ACCENT__": html_escape(str(colors.get("accent", "#7c5cff"))),
        "__ACCENT_FAINT__": html_escape(str(colors.get("accent_faint", "#7c5cff26"))),
        "__TEXT__": html_escape(str(colors.get("text", "#e4e0f0"))),
        "__MUTED__": html_escape(str(colors.get("text_muted", "#9a90b8"))),
        "__BORDER__": html_escape(str(colors.get("border", "#3a2f5c"))),
        "__RADIUS__": html_escape(radius),
        "__FONT__": html_escape(str(fonts.get("ui", "sans-serif"))),
        "__FLAGS__": html_escape(flag_text),
        "__PLUGINS__": html_escape(str(bool(browser.get("plugins_enabled", False)))),
        "__GESTURE__": html_escape(
            str(bool(browser.get("playback_requires_user_gesture", False)))
        ),
    }

    html = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Media diagnostics</title>
  <style>
    :root {
      --bg: __BACKGROUND__;
      --surface: __SURFACE__;
      --surface-alt: __SURFACE_ALT__;
      --accent: __ACCENT__;
      --accent-faint: __ACCENT_FAINT__;
      --text: __TEXT__;
      --muted: __MUTED__;
      --border: __BORDER__;
      --radius: __RADIUS__;
      --font: __FONT__;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 32px; background: var(--bg); color: var(--text);
      font: 14px/1.5 var(--font);
    }
    main { max-width: 920px; margin: 0 auto; }
    h1 { margin: 0 0 8px; font-size: 28px; }
    p { margin: 0 0 16px; color: var(--muted); }
    .card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 16px; margin: 16px 0;
    }
    h2 { margin: 0 0 12px; font-size: 16px; }
    table { width: 100%; border-collapse: collapse; }
    th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); vertical-align: top; }
    th { color: var(--muted); font-weight: 600; width: 240px; }
    code, pre {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
    }
    pre {
      margin: 0; padding: 12px; background: var(--surface-alt); border: 1px solid var(--border);
      border-radius: var(--radius); overflow: auto; white-space: pre-wrap; word-break: break-word;
    }
    .ok { color: #7ee787; }
    .bad { color: #ff7b72; }
    .warn { color: #f2cc60; }
    .note { font-size: 13px; color: var(--muted); margin-top: 10px; }
    a { color: var(--accent); }
  </style>
</head>
<body>
  <main>
    <h1>Media diagnostics</h1>
    <p>Checks the capabilities of the <strong>current QtWebEngine build</strong> running dyweb. Missing H.264/AAC usually means proprietary codecs were not compiled in. Widevine failure usually means the CDM/build support is unavailable.</p>

    <div class="card">
      <h2>Codec / DRM checks</h2>
      <table id="results"><tbody></tbody></table>
      <div class="note">Empty <code>canPlayType</code> means unsupported. Widevine requires a compatible Widevine-capable QtWebEngine build and a CDM; Qt/PySide6 wheels typically do not ship it.</div>
    </div>

    <div class="card">
      <h2>Relevant dyweb settings</h2>
      <table>
        <tbody>
          <tr><th>PlaybackRequiresUserGesture</th><td><code>__GESTURE__</code></td></tr>
          <tr><th>PluginsEnabled</th><td><code>__PLUGINS__</code></td></tr>
          <tr><th>Chromium flags</th><td><code>__FLAGS__</code></td></tr>
        </tbody>
      </table>
      <div class="note">For Widevine experiments, add <code>--widevine-path=/path/to/libwidevinecdm.so</code> to <code>browser.chromium_flags</code> in <code>config/theme.json</code> before launching dyweb. The CDM must match this QtWebEngine Chromium version.</div>
    </div>

    <div class="card">
      <h2>Raw probe</h2>
      <pre id="raw">Running…</pre>
    </div>
  </main>
  <script>
    const rows = [];
    const raw = [];
    function add(name, value, cls) {
      rows.push(`<tr><th>${name}</th><td class="${cls || ''}"><code>${String(value)}</code></td></tr>`);
      raw.push(`${name}: ${String(value)}`);
      render();
    }
    function render() {
      document.querySelector('#results tbody').innerHTML = rows.join('');
      document.getElementById('raw').textContent = raw.join('\\n');
    }
    function canPlay(label, type) {
      const v = document.createElement('video');
      const a = document.createElement('audio');
      const r = v.canPlayType(type) || a.canPlayType(type) || '';
      add(label, r || '(empty)', r ? 'ok' : 'bad');
    }
    canPlay('H.264 (avc1)', 'video/mp4; codecs="avc1.42E01E"');
    canPlay('AAC (mp4a)', 'audio/mp4; codecs="mp4a.40.2"');
    canPlay('H.264+AAC MP4', 'video/mp4; codecs="avc1.42E01E, mp4a.40.2"');
    canPlay('VP9', 'video/webm; codecs="vp9"');
    canPlay('Opus', 'audio/webm; codecs="opus"');
    add('User agent', navigator.userAgent, 'warn');
    if (!navigator.requestMediaKeySystemAccess) {
      add('Widevine (com.widevine.alpha)', 'requestMediaKeySystemAccess unavailable', 'bad');
    } else {
      navigator.requestMediaKeySystemAccess('com.widevine.alpha', [{
        initDataTypes: ['cenc'],
        videoCapabilities: [{contentType: 'video/mp4; codecs="avc1.42E01E"'}]
      }]).then(() => add('Widevine (com.widevine.alpha)', 'OK', 'ok'),
        e => add('Widevine (com.widevine.alpha)', e.name + (e.message ? ': ' + e.message : ''), 'bad'));
    }
  </script>
</body>
</html>"""
    for placeholder, value in replacements.items():
        html = html.replace(placeholder, value)
    return html


def is_media_diagnostics_url(url: QUrl) -> bool:
    if url is None or not url.isValid():
        return False
    if url.scheme().lower() != "dyweb":
        return False
    path = url.path().strip("/").lower()
    host = url.host().lower()
    return host == "media" or path == "media"


def resolve_location(text: str, config: Dict[str, Any]) -> QUrl:
    """Decide whether input is a URL or a search query."""

    query = text.strip()
    template = search_template(config)
    encoded = quote(query, safe="")
    search_url = (
        QUrl(template.format(query=encoded))
        if "{query}" in template
        else QUrl(template + encoded)
    )

    if not query or any(ch.isspace() for ch in query):
        return search_url

    lowered = query.lower()
    if lowered in ("dyweb:media", "about:media"):
        return QUrl("dyweb:media")

    if lowered.startswith(("about:", "file:", "view-source:", "data:", "dyweb:")):
        special_url = QUrl(query)
        if special_url.isValid():
            return special_url

    candidate = QUrl.fromUserInput(query)
    host = candidate.host()
    if candidate.isValid() and candidate.scheme() in ("http", "https") and host:
        try:
            ipaddress.ip_address(host)
            return candidate
        except ValueError:
            if "." in host or host == "localhost":
                return candidate
    return search_url

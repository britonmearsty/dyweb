"""Locate dyweb assets in a source checkout or an installed bundle.

Installed launches set DYWEB_HOME to the directory holding config/ and
resources/. Running from the repository keeps the original relative layout.
"""

from __future__ import annotations

import os
from pathlib import Path


def app_root() -> Path:
    """Return the root directory containing config/ and resources/."""

    override = os.environ.get("DYWEB_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    return app_root() / "config"


def resources_dir() -> Path:
    return app_root() / "resources"

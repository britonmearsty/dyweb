#!/usr/bin/env bash
# One-command launcher: uv creates/syncs .venv from pyproject.toml, then starts dyweb.
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/" >&2
    exit 1
fi

exec uv run python main.py "$@"

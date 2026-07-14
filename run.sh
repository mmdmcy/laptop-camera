#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
exec python3 "$APP_DIR/laptop-camera.py" "$@"

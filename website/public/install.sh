#!/usr/bin/env bash
# One-step installer for Auto Router (macOS / Linux).
# Clones or updates the repo into ~/.auto-router/app and configures detected AI hosts.
set -euo pipefail

REPO_URL="${AUTO_ROUTER_REPO_URL:-https://github.com/vishalneelkant/auto-router.git}"
TARBALL_URL="${AUTO_ROUTER_TARBALL_URL:-https://github.com/vishalneelkant/auto-router/archive/refs/heads/main.tar.gz}"
APP_DIR="${AUTO_ROUTER_HOME:-$HOME/.auto-router}/app"

find_python() {
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        command -v "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
if [[ -z $PYTHON_BIN ]]; then
  echo "error: Python 3.10 or later is required." >&2
  exit 1
fi

mkdir -p "$(dirname "$APP_DIR")"
if [[ -d $APP_DIR/.git ]] && command -v git >/dev/null 2>&1; then
  echo "==> Updating Auto Router in $APP_DIR"
  git -C "$APP_DIR" fetch --quiet origin main
  git -C "$APP_DIR" reset --hard --quiet origin/main
elif command -v git >/dev/null 2>&1; then
  echo "==> Downloading Auto Router to $APP_DIR"
  rm -rf "$APP_DIR"
  git clone --depth 1 --branch main "$REPO_URL" "$APP_DIR"
else
  echo "==> Downloading Auto Router archive to $APP_DIR"
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  curl -fsSL "$TARBALL_URL" -o "$WORK/auto-router.tar.gz"
  tar -xzf "$WORK/auto-router.tar.gz" -C "$WORK"
  EXTRACTED="$(find "$WORK" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  rm -rf "$APP_DIR"
  mv "$EXTRACTED" "$APP_DIR"
fi

exec "$PYTHON_BIN" "$APP_DIR/router/cli.py" install --source-dir "$APP_DIR" "$@"

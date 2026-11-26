#!/usr/bin/env bash
# Installs gentoo-chan for the current user:
#   - virtualenv in <repo>/.venv with gentoo-chan as editable install (assets stay in the repo)
#   - symlink ~/.local/bin/gentoo-chan
#   - ~/.config/gentoo-chan/config.toml from config.example.toml (only if missing)
# Does not touch the system. For Ollama on Gentoo see scripts/install-system.sh (root).
#
# Options:
#   --dev        also install test dependencies (pytest)
#   --python P   Python interpreter to use (default: python3)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON=python3
DEV=0
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/gentoo-chan"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dev) DEV=1 ;;
        --python) PYTHON="${2:?--python needs an argument}"; shift ;;
        -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 1 ;;
    esac
    shift
done

[[ $EUID -ne 0 ]] || { echo "do not run as root, gentoo-chan is installed per user" >&2; exit 1; }

command -v "$PYTHON" >/dev/null || { echo "$PYTHON not found" >&2; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
    || { echo "Python >= 3.12 required, found $("$PYTHON" -V 2>&1)" >&2; exit 1; }
"$PYTHON" -c 'import venv, ensurepip' 2>/dev/null \
    || { echo "$PYTHON has no venv/ensurepip module" >&2; exit 1; }

echo "==> virtualenv: $REPO/.venv"
[[ -x "$REPO/.venv/bin/python" ]] || "$PYTHON" -m venv "$REPO/.venv"
"$REPO/.venv/bin/python" -m pip install --quiet --upgrade pip

echo "==> pip install -e ."
if [[ $DEV -eq 1 ]]; then
    "$REPO/.venv/bin/python" -m pip install --quiet -e "$REPO[dev]"
else
    "$REPO/.venv/bin/python" -m pip install --quiet -e "$REPO"
fi

echo "==> symlink: $BIN_DIR/gentoo-chan"
mkdir -p "$BIN_DIR"
ln -sfn "$REPO/.venv/bin/gentoo-chan" "$BIN_DIR/gentoo-chan"

if [[ -e "$CONF_DIR/config.toml" ]]; then
    echo "==> config exists, left alone: $CONF_DIR/config.toml"
else
    echo "==> config: $CONF_DIR/config.toml"
    mkdir -p "$CONF_DIR"
    cp "$REPO/config.example.toml" "$CONF_DIR/config.toml"
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "note: $BIN_DIR is not in PATH" ;;
esac

if ! command -v ollama >/dev/null && ! command -v llama-server >/dev/null; then
    echo "note: neither ollama nor llama-server found. On Gentoo: sudo scripts/install-system.sh"
fi

echo
echo "done. Check the backend with: gentoo-chan toolcheck"

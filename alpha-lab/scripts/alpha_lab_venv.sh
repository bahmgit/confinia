#!/bin/zsh
set -euo pipefail

SCRIPT_PATH="${(%):-%N}"
if [[ -z "$SCRIPT_PATH" ]]; then
  SCRIPT_PATH="$0"
fi
ROOT_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
source "$ROOT_DIR/scripts/alpha_lab_env.sh"

VENV_DIR="$ALPHA_LAB_VENV_DIR"
VENV_STATE_ROOT="${ALPHA_LAB_VENV_DIR:h}"
LOCK_STATE_ROOT="${TMPDIR:-/tmp}/confinia_alpha_lab_venv"
LOCK_DIR="$LOCK_STATE_ROOT/lock"
LOCK_PID_FILE="$LOCK_DIR/pid"
STAMP_FILE="$VENV_STATE_ROOT/venv.install.stamp"
PYTHON_BIN="$ALPHA_LAB_PYTHON"
SELF_PID="$$"
PYPROJECT_HASH="$(/usr/bin/shasum -a 256 "$ROOT_DIR/pyproject.toml" | /usr/bin/awk '{print $1}')"
PYTHON_FINGERPRINT="$("$PYTHON_BIN" --version 2>&1)"
INSTALL_FINGERPRINT="$(printf '%s\n%s\n%s\n' "$ROOT_DIR" "$PYPROJECT_HASH" "$PYTHON_FINGERPRINT" | /usr/bin/shasum -a 256 | /usr/bin/awk '{print $1}')"

acquire_lock() {
  while true; do
    if /bin/mkdir "$LOCK_DIR" 2>/dev/null; then
      printf '%s\n' "$SELF_PID" > "$LOCK_PID_FILE"
      return 0
    fi
    if [[ -f "$LOCK_PID_FILE" ]]; then
      OWNER_PID="$(<"$LOCK_PID_FILE")"
      if [[ -n "$OWNER_PID" ]] && ! /bin/kill -0 "$OWNER_PID" 2>/dev/null; then
        /bin/rm -rf "$LOCK_DIR"
        continue
      fi
    else
      /bin/rm -rf "$LOCK_DIR"
      continue
    fi
    /bin/sleep 1
  done
}

cleanup() {
  if [[ -f "$LOCK_PID_FILE" ]] && [[ "$(<"$LOCK_PID_FILE")" == "$SELF_PID" ]]; then
    /bin/rm -rf "$LOCK_DIR"
  fi
}

trap 'cleanup' EXIT INT TERM
CURRENT_HASH=""
if [[ -f "$STAMP_FILE" ]]; then
  CURRENT_HASH="$(<"$STAMP_FILE")"
fi

INSTALL_OK=1
if [[ ! -x "$VENV_DIR/bin/python" ]] || [[ ! -x "$VENV_DIR/bin/alpha-lab" ]]; then
  INSTALL_OK=0
fi

if [[ "$CURRENT_HASH" == "$INSTALL_FINGERPRINT" ]] && [[ "$INSTALL_OK" -eq 1 ]]; then
  cleanup
  trap - EXIT INT TERM
  exit 0
fi

mkdir -p "$VENV_STATE_ROOT" "$LOCK_STATE_ROOT"
acquire_lock

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  /bin/rm -rf "$VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

if [[ -x "$VENV_DIR/bin/python" ]] && ! "$VENV_DIR/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
  /bin/rm -rf "$VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

if [[ "$CURRENT_HASH" != "$INSTALL_FINGERPRINT" ]] || [[ "$INSTALL_OK" -ne 1 ]]; then
  "$VENV_DIR/bin/python" -m pip install --upgrade pip >/dev/null
  "$VENV_DIR/bin/python" -m pip install -e "$ROOT_DIR"
  printf '%s\n' "$INSTALL_FINGERPRINT" > "$STAMP_FILE"
fi

cleanup
trap - EXIT INT TERM

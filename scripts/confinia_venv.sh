#!/bin/zsh
set -euo pipefail
SCRIPT_PATH="${(%):-%N}"
if [[ -z "$SCRIPT_PATH" ]]; then
  SCRIPT_PATH="$0"
fi
ROOT_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
LOCK_DIR="$ROOT_DIR/.venv.lock"
LOCK_PID_FILE="$LOCK_DIR/pid"
STAMP_FILE="$VENV_DIR/.install.stamp"
PYPROJECT_HASH="$(/usr/bin/shasum -a 256 "$ROOT_DIR/pyproject.toml" | /usr/bin/awk '{print $1}')"
SELF_PID="$$"
resolve_python() {
  local candidate=""
  for candidate in \
    "${CONFINIA_PYTHON:-}" \
    /opt/homebrew/bin/python3.12 \
    /opt/homebrew/bin/python3.11 \
    "$(command -v python3.12 2>/dev/null || true)" \
    "$(command -v python3.11 2>/dev/null || true)" \
    /usr/bin/python3
  do
    [[ -n "$candidate" ]] || continue
    [[ -x "$candidate" ]] || continue
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  echo "confinia requires Python 3.11+" >&2
  return 1
}
PYTHON_BOOTSTRAP="$(resolve_python)"
PYTHON_FINGERPRINT="$("$PYTHON_BOOTSTRAP" --version 2>&1)"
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
acquire_lock
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  TMP_VENV_DIR="${VENV_DIR}.tmp.$$"
  /bin/rm -rf "$TMP_VENV_DIR"
  "$PYTHON_BOOTSTRAP" -m venv "$TMP_VENV_DIR"
  /bin/mv "$TMP_VENV_DIR" "$VENV_DIR"
fi
source "$VENV_DIR/bin/activate"
PYTHON_BIN="$VENV_DIR/bin/python"
CURRENT_HASH=""
if [[ -f "$STAMP_FILE" ]]; then
  CURRENT_HASH="$(<"$STAMP_FILE")"
fi
INSTALL_OK=0
if "$PYTHON_BIN" -c 'import pathlib, sys; import confinia; module_path = pathlib.Path(confinia.__file__).resolve(); expected_root = pathlib.Path(sys.argv[1]).resolve() / "src"; raise SystemExit(0 if sys.version_info >= (3, 11) and expected_root in module_path.parents else 1)' "$ROOT_DIR" >/dev/null 2>&1; then
  INSTALL_OK=1
fi
if [[ "$CURRENT_HASH" != "$INSTALL_FINGERPRINT" ]] || [[ "$INSTALL_OK" -ne 1 ]]; then
  if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    /bin/rm -rf "$VENV_DIR"
    "$PYTHON_BOOTSTRAP" -m venv "$VENV_DIR"
    source "$VENV_DIR/bin/activate"
    PYTHON_BIN="$VENV_DIR/bin/python"
  fi
  "$PYTHON_BIN" -m pip install --upgrade pip >/dev/null
  "$PYTHON_BIN" -m pip install -e "$ROOT_DIR" >/dev/null
  printf '%s\n' "$INSTALL_FINGERPRINT" > "$STAMP_FILE"
fi
cleanup
trap - EXIT INT TERM

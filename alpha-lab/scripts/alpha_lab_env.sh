#!/bin/zsh
set -euo pipefail

SCRIPT_PATH="${(%):-%N}"
if [[ -z "$SCRIPT_PATH" ]]; then
  SCRIPT_PATH="$0"
fi
ROOT_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"

LOCAL_ENV_FILE="${ALPHA_LAB_ENV_FILE:-$ROOT_DIR/env/alpha_lab.env}"
if [[ -f "$LOCAL_ENV_FILE" ]]; then
  set -a
  source "$LOCAL_ENV_FILE"
  set +a
fi

SHARED_ENV_FILE="${CONFINIA_ENV_FILE:-$ROOT_DIR/../env/confinia.env}"
if [[ -f "$SHARED_ENV_FILE" ]]; then
  set -a
  source "$SHARED_ENV_FILE"
  set +a
fi

export ALPHA_LAB_ROOT="$ROOT_DIR"
export ALPHA_LAB_CONFIG="${ALPHA_LAB_CONFIG:-$ROOT_DIR/config/alpha_lab.toml}"
export ALPHA_LAB_DB_ROOT="${ALPHA_LAB_DB_ROOT:-$ROOT_DIR/.runtime}"
export ALPHA_LAB_RUNTIME_ROOT="${ALPHA_LAB_RUNTIME_ROOT:-$ALPHA_LAB_DB_ROOT/service_runtime}"
export ALPHA_LAB_VENV_DIR="${ALPHA_LAB_VENV_DIR:-$ROOT_DIR/.runtime/venv}"
resolve_alpha_lab_python() {
  local candidate=""
  for candidate in "${ALPHA_LAB_PYTHON:-}" python3.13 python3.12 python3.11 python3; do
    [[ -n "$candidate" ]] || continue
    if ! command -v "$candidate" >/dev/null 2>&1; then
      continue
    fi
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      command -v "$candidate"
      return 0
    fi
  done
  printf 'alpha-lab requires Python 3.11 or newer; set ALPHA_LAB_PYTHON to a compatible interpreter\n' >&2
  return 1
}

export ALPHA_LAB_PYTHON="$(resolve_alpha_lab_python)"
export HF_HOME="${HF_HOME:-$ALPHA_LAB_RUNTIME_ROOT/cache/huggingface}"
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-$ALPHA_LAB_RUNTIME_ROOT/cache/pip}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$ALPHA_LAB_RUNTIME_ROOT/cache/xdg}"
export JAX_PLATFORMS="${JAX_PLATFORMS:-cpu}"

mkdir -p \
  "$ROOT_DIR/var" \
  "$ROOT_DIR/var/control_plane" \
  "$ROOT_DIR/var/logs" \
  "$ALPHA_LAB_DB_ROOT" \
  "${ALPHA_LAB_VENV_DIR:h}" \
  "$ALPHA_LAB_RUNTIME_ROOT" \
  "$ALPHA_LAB_RUNTIME_ROOT/runtime" \
  "$ALPHA_LAB_RUNTIME_ROOT/logs" \
  "$ALPHA_LAB_RUNTIME_ROOT/state" \
  "$ALPHA_LAB_RUNTIME_ROOT/published" \
  "$ALPHA_LAB_RUNTIME_ROOT/artifacts" \
  "$ALPHA_LAB_RUNTIME_ROOT/health" \
  "$ALPHA_LAB_RUNTIME_ROOT/run" \
  "$ALPHA_LAB_RUNTIME_ROOT/cache" \
  "$HF_HOME" \
  "$PIP_CACHE_DIR" \
  "$XDG_CACHE_HOME"

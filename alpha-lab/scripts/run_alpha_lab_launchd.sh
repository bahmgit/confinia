#!/bin/zsh
set -euo pipefail

SCRIPT_PATH="${(%):-%N}"
if [[ -z "$SCRIPT_PATH" ]]; then
  SCRIPT_PATH="$0"
fi
ROOT_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"

source "$ROOT_DIR/scripts/alpha_lab_env.sh"

if [[ ! -x "$ALPHA_LAB_VENV_DIR/bin/alpha-lab" ]]; then
  "$ROOT_DIR/scripts/alpha_lab_venv.sh"
fi

cd "$ROOT_DIR"
echo "$(date -u +"%Y-%m-%dT%H:%M:%SZ") alpha_lab_launchd_start config=${ALPHA_LAB_CONFIG} runtime_root=${ALPHA_LAB_RUNTIME_ROOT}"
exec "$ALPHA_LAB_VENV_DIR/bin/alpha-lab" daemon --config "$ALPHA_LAB_CONFIG"

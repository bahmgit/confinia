#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/scripts/confinia_env.sh"
source "$ROOT_DIR/scripts/confinia_venv.sh"
"$ROOT_DIR/.venv/bin/python" -m confinia.cli research-job-daemon "$@"

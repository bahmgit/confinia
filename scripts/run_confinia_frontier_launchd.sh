#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/scripts/confinia_env.sh"
source "$ROOT_DIR/scripts/confinia_venv.sh"

PROGRAM_PATH="${CONFINIA_PROGRAM_PATH:-ops/confinia/config/program.toml}"
RUN_ID_PREFIX="${CONFINIA_FRONTIER_RUN_ID_PREFIX:-frontier}"

mkdir -p "$ROOT_DIR/var/logs" "$ROOT_DIR/var/health"
cd "$ROOT_DIR"

echo "$(date -u +"%Y-%m-%dT%H:%M:%SZ") confinia_frontier_launchd_start program=${PROGRAM_PATH} run_id_prefix=${RUN_ID_PREFIX}"
exec "$ROOT_DIR/.venv/bin/python" -m confinia.cli frontier-daemon --program "$PROGRAM_PATH" --run-id-prefix "$RUN_ID_PREFIX"

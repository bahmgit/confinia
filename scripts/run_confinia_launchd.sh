#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/scripts/confinia_env.sh"
source "$ROOT_DIR/scripts/confinia_venv.sh"

PROGRAM_PATH="${CONFINIA_PROGRAM_PATH:-ops/confinia/config/program.toml}"
DATA_SOURCES_PATH="${CONFINIA_DATA_SOURCES_PATH:-ops/confinia/config/data_sources.toml}"
DIRECTIVE_PATH="${CONFINIA_DIRECTIVE_PATH:-}"
RUN_ID_PREFIX="${CONFINIA_RUN_ID_PREFIX:-daemon}"

mkdir -p "$ROOT_DIR/var/logs" "$ROOT_DIR/var/health"
cd "$ROOT_DIR"

echo "$(date -u +"%Y-%m-%dT%H:%M:%SZ") confinia_launchd_start program=${PROGRAM_PATH} data_sources=${DATA_SOURCES_PATH} run_id_prefix=${RUN_ID_PREFIX}"

PREFLIGHT_ARGS=(--program "$PROGRAM_PATH" --data-sources "$DATA_SOURCES_PATH")
DAEMON_ARGS=(--program "$PROGRAM_PATH" --data-sources "$DATA_SOURCES_PATH" --run-id-prefix "$RUN_ID_PREFIX")
if [[ -n "$DIRECTIVE_PATH" ]]; then
  DAEMON_ARGS+=(--directive "$DIRECTIVE_PATH")
fi

"$ROOT_DIR/.venv/bin/python" -m confinia.cli preflight "${PREFLIGHT_ARGS[@]}"
exec "$ROOT_DIR/.venv/bin/python" -m confinia.cli run daemon "${DAEMON_ARGS[@]}"

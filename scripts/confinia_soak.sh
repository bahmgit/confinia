#!/bin/zsh
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PROGRAM_PATH=""
DATA_SOURCES_PATH=""
DIRECTIVE_PATH=""
RUN_ID_PREFIX="soak"
HOURS=8
FORCE=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --program) PROGRAM_PATH="$2"; shift 2 ;;
    --data-sources) DATA_SOURCES_PATH="$2"; shift 2 ;;
    --directive) DIRECTIVE_PATH="$2"; shift 2 ;;
    --run-id-prefix) RUN_ID_PREFIX="$2"; shift 2 ;;
    --hours) HOURS="$2"; shift 2 ;;
    --force) FORCE=true; shift ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
done
if [[ -z "$PROGRAM_PATH" || -z "$DATA_SOURCES_PATH" ]]; then
  echo "program and data-sources are required" >&2
  exit 1
fi
END_EPOCH=$(( $(date +%s) + HOURS * 3600 ))
"$ROOT_DIR/scripts/confinia_preflight.sh" --program "$PROGRAM_PATH" --data-sources "$DATA_SOURCES_PATH"
ARGS=(--program "$PROGRAM_PATH" --data-sources "$DATA_SOURCES_PATH" --run-id-prefix "$RUN_ID_PREFIX" --max-runtime-seconds $(( HOURS * 3600 )))
if [[ -n "$DIRECTIVE_PATH" ]]; then
  ARGS+=(--directive "$DIRECTIVE_PATH")
fi
if [[ "$FORCE" == true ]]; then
  ARGS+=(--force)
fi
"$ROOT_DIR/scripts/confinia_daemon.sh" "${ARGS[@]}"

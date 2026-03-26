#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT_DIR/scripts/confinia_env.sh"
source "$ROOT_DIR/scripts/confinia_venv.sh"

PROGRAM_PATH="${CONFINIA_PROGRAM_PATH:-ops/confinia/config/program.toml}"

mkdir -p "$ROOT_DIR/var/logs" "$ROOT_DIR/var/health"
cd "$ROOT_DIR"

echo "$(date -u +"%Y-%m-%dT%H:%M:%SZ") confinia_research_jobs_launchd_start program=${PROGRAM_PATH}"
exec "$ROOT_DIR/.venv/bin/python" -m confinia.cli research-job-daemon --program "$PROGRAM_PATH"

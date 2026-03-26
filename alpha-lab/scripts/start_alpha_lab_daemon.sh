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

PID_DIR="$ALPHA_LAB_RUNTIME_ROOT/run"
PID_FILE="$PID_DIR/alpha_lab.pid"
RUNNER_LOG="$ALPHA_LAB_RUNTIME_ROOT/logs/runner.log"
LAUNCHD_PLIST="${HOME}/Library/LaunchAgents/ai.confinia.alpha_lab.plist"
LAUNCHD_LABEL="gui/$(id -u)/ai.confinia.alpha_lab"
mkdir -p "$ROOT_DIR/var/logs" "$PID_DIR" "$(dirname "$RUNNER_LOG")"

if [[ -f "$LAUNCHD_PLIST" ]]; then
  if ! launchctl print "$LAUNCHD_LABEL" >/dev/null 2>&1; then
    launchctl bootstrap "gui/$(id -u)" "$LAUNCHD_PLIST" >/dev/null 2>&1 || true
  fi
  launchctl kickstart -k "$LAUNCHD_LABEL" >/dev/null 2>&1 || true
  echo "alpha_lab started manager=launchd"
  exit 0
fi

if [[ -f "$PID_FILE" ]]; then
  EXISTING_PID="$(<"$PID_FILE")"
  if [[ -n "$EXISTING_PID" ]] && kill -0 "$EXISTING_PID" 2>/dev/null; then
    echo "alpha_lab already running pid=$EXISTING_PID"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

cd "$ROOT_DIR"
nohup "$ALPHA_LAB_VENV_DIR/bin/alpha-lab" daemon --config "$ALPHA_LAB_CONFIG" </dev/null >>"$RUNNER_LOG" 2>&1 &
DAEMON_PID="$!"
disown "$DAEMON_PID" 2>/dev/null || true
printf '%s\n' "$DAEMON_PID" > "$PID_FILE"
echo "alpha_lab started pid=$DAEMON_PID"

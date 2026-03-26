#!/bin/zsh
set -euo pipefail

SCRIPT_PATH="${(%):-%N}"
if [[ -z "$SCRIPT_PATH" ]]; then
  SCRIPT_PATH="$0"
fi
ROOT_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
source "$ROOT_DIR/scripts/alpha_lab_env.sh"

PID_FILE="$ALPHA_LAB_RUNTIME_ROOT/run/alpha_lab.pid"
LAUNCHD_PLIST="${HOME}/Library/LaunchAgents/ai.confinia.alpha_lab.plist"
LAUNCHD_LABEL="gui/$(id -u)/ai.confinia.alpha_lab"

if [[ -f "$LAUNCHD_PLIST" ]]; then
  if launchctl print "$LAUNCHD_LABEL" >/dev/null 2>&1; then
    LAUNCHD_STOP_OK=0
    launchctl bootout "gui/$(id -u)" "$LAUNCHD_PLIST" >/dev/null 2>&1 && LAUNCHD_STOP_OK=1 || true
    if ! launchctl print "$LAUNCHD_LABEL" >/dev/null 2>&1; then
      echo "alpha_lab stopped manager=launchd"
      exit 0
    fi
    if [[ "$LAUNCHD_STOP_OK" -eq 1 ]]; then
      echo "alpha_lab stopped manager=launchd"
      exit 0
    fi
  fi
fi

PIDS="$(pgrep -f '.*/alpha-lab[^ ]* +(run-once|daemon)' 2>/dev/null || true)"
if [[ -n "$PIDS" ]]; then
  for PID in ${(f)PIDS}; do
    kill "$PID" 2>/dev/null || true
  done
  sleep 1
  for PID in ${(f)PIDS}; do
    if kill -0 "$PID" 2>/dev/null; then
      kill -9 "$PID" 2>/dev/null || true
    fi
  done
  rm -f "$PID_FILE"
  echo "alpha_lab stopped pids=${${(j: :)${(f)PIDS}}}"
  exit 0
fi

if [[ ! -f "$PID_FILE" ]]; then
  echo "alpha_lab not running"
  exit 0
fi

PID="$(<"$PID_FILE")"
rm -f "$PID_FILE"

if [[ -z "$PID" ]] || ! kill -0 "$PID" 2>/dev/null; then
  echo "alpha_lab not running"
  exit 0
fi

kill "$PID" 2>/dev/null || true
for _ in {1..20}; do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "alpha_lab stopped pid=$PID"
    exit 0
  fi
  sleep 1
done

kill -9 "$PID" 2>/dev/null || true
echo "alpha_lab force-stopped pid=$PID"

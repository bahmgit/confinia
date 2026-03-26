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
  LAUNCHD_STATE="$(launchctl print "$LAUNCHD_LABEL" 2>/dev/null || true)"
  if [[ -n "$LAUNCHD_STATE" ]]; then
    PID="$(printf '%s\n' "$LAUNCHD_STATE" | /usr/bin/awk '/^[[:space:]]*pid = / {print $3; exit}')"
    STATE="$(printf '%s\n' "$LAUNCHD_STATE" | /usr/bin/awk -F'= ' '/^[[:space:]]*state = / {print $2; exit}')"
    EXTRA_PIDS="$(pgrep -f '.*/alpha-lab[^ ]* +(run-once|daemon)' 2>/dev/null | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
    if [[ -n "$PID" ]]; then
      if [[ -n "$EXTRA_PIDS" ]]; then
        EXTRA_PIDS="$(printf '%s\n' "$EXTRA_PIDS" | tr ' ' '\n' | awk -v active="$PID" '$1 != active' | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
      fi
      if [[ -n "$EXTRA_PIDS" ]]; then
        echo "alpha_lab status=running manager=launchd pid=$PID orphan_pids=$EXTRA_PIDS"
      else
        echo "alpha_lab status=running manager=launchd pid=$PID"
      fi
      exit 0
    fi
    if [[ -n "$EXTRA_PIDS" ]]; then
      ACTIVE_PID="$(printf '%s\n' "$EXTRA_PIDS" | awk '{print $1; exit}')"
      REMAINING_PIDS="$(printf '%s\n' "$EXTRA_PIDS" | tr ' ' '\n' | awk -v active="$ACTIVE_PID" '$1 != active' | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
      if [[ -n "$REMAINING_PIDS" ]]; then
        echo "alpha_lab status=running manager=launchd state=${STATE:-unknown} pid=$ACTIVE_PID orphan_pids=$REMAINING_PIDS"
      else
        echo "alpha_lab status=running manager=launchd state=${STATE:-unknown} pid=$ACTIVE_PID"
      fi
      exit 0
    fi
    if [[ -n "$STATE" ]]; then
      echo "alpha_lab status=$STATE manager=launchd"
      exit 1
    fi
  fi
fi

if [[ ! -f "$PID_FILE" ]]; then
  echo "alpha_lab status=stopped"
  exit 1
fi

PID="$(<"$PID_FILE")"
if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
  echo "alpha_lab status=running pid=$PID"
  exit 0
fi

echo "alpha_lab status=stale_pid pid=${PID:-unknown}"
exit 1

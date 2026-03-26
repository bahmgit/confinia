#!/usr/bin/env python3
import argparse
import json
import sys
import time
from pathlib import Path

DEFAULT_HEALTH_PATH = (Path(__file__).resolve().parents[1] / "var" / "health" / "hl_confinia_health.json").resolve()
DEFAULT_STALE_MS = 120_000


def file_age_ms(path: Path) -> int:
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return 1_000_000_000
    return int((time.time() - mtime) * 1000)


def main() -> int:
    parser = argparse.ArgumentParser(description="Confinia health report")
    parser.add_argument("--health-path", default=str(DEFAULT_HEALTH_PATH))
    parser.add_argument("--stale-ms", type=int, default=DEFAULT_STALE_MS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    path = Path(args.health_path)
    if not path.exists():
        payload = {"ok": False, "issues": [f"missing:{path}"], "component": "confinia"}
    else:
        try:
            data = json.loads(path.read_text())
        except Exception as exc:
            payload = {"ok": False, "issues": [f"invalid_json:{exc}"], "component": "confinia"}
        else:
            issues = []
            status = str(data.get("status") or "")
            state = str(data.get("state") or "")
            if status != "ok":
                issues.append(f"status:{status or 'unknown'}")
            if state == "stopped":
                issues.append("state:stopped")
            age_ms = file_age_ms(path)
            if age_ms > max(1, int(args.stale_ms)):
                issues.append(f"stale:{age_ms}ms")
            if data.get("last_error"):
                issues.append(f"last_error:{data['last_error']}")
            payload = {
                "ok": not issues,
                "component": "confinia",
                "state": state,
                "status": status,
                "issues": issues,
                "last_run_id": data.get("last_run_id"),
                "last_success_run_id": data.get("last_success_run_id"),
                "last_cycle_decision": data.get("last_cycle_decision"),
                "next_wake_at_utc": data.get("next_wake_at_utc"),
                "consecutive_failures": data.get("consecutive_failures"),
                "updated_at_utc": data.get("updated_at_utc"),
            }

    if args.json:
        print(json.dumps(payload, indent=2))
    elif payload["ok"]:
        print(
            "confinia: ok "
            f"state={payload.get('state')} "
            f"last_run_id={payload.get('last_run_id')} "
            f"last_cycle_decision={payload.get('last_cycle_decision')} "
            f"next_wake_at_utc={payload.get('next_wake_at_utc')}"
        )
    else:
        print(f"confinia: unhealthy: {payload.get('issues', [])}")
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

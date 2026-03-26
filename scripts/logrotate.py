#!/usr/bin/env python3
import argparse
from pathlib import Path


def rotate(log_dir: Path, pattern: str, max_bytes: int, keep: int) -> None:
    for path in sorted(log_dir.glob(pattern)):
        if not path.is_file() or path.stat().st_size <= max_bytes:
            continue
        for idx in range(keep, 0, -1):
            src = path.with_name(f"{path.name}.{idx}")
            dst = path.with_name(f"{path.name}.{idx + 1}")
            if src.exists():
                if idx == keep:
                    src.unlink()
                else:
                    src.replace(dst)
        rotated = path.with_name(f"{path.name}.1")
        path.replace(rotated)
        path.touch()


def main() -> int:
    parser = argparse.ArgumentParser(description="Simple log rotation")
    parser.add_argument("--log-dir", required=True)
    parser.add_argument("--glob", default="*.log")
    parser.add_argument("--max-bytes", type=int, default=268435456)
    parser.add_argument("--keep", type=int, default=20)
    args = parser.parse_args()

    log_dir = Path(args.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    rotate(log_dir, args.glob, max(args.max_bytes, 1), max(args.keep, 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

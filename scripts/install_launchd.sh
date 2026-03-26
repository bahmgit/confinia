#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUTPUT_DIR="${1:-${HOME}/Library/LaunchAgents}"

mkdir -p "${OUTPUT_DIR}" "${ROOT_DIR}/var/logs"

find "${SCRIPT_DIR}" -maxdepth 1 -name 'ai.confinia.*.plist' -print | while read -r template; do
  target="${OUTPUT_DIR}/$(basename "${template}")"
  python3 - "${template}" "${target}" "${ROOT_DIR}" <<'PY'
from pathlib import Path
import sys

template_path = Path(sys.argv[1])
target_path = Path(sys.argv[2])
root_dir = sys.argv[3]
template = template_path.read_text()
if "__ROOT_DIR__" not in template:
    raise SystemExit(f"missing __ROOT_DIR__ placeholder in {template_path}")
target_path.write_text(template.replace("__ROOT_DIR__", root_dir))
PY
  plutil -lint "${target}" >/dev/null
  echo "Installed ${target}"
done

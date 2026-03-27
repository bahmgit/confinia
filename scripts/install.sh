#!/usr/bin/env bash
set -euo pipefail

REPO_URL_DEFAULT="https://github.com/bamhann/confinia.git"
INSTALL_REF_DEFAULT="main"
PYTHON_VERSION="3.11"

REPO_URL="${CONFINIA_INSTALL_REPO_URL:-$REPO_URL_DEFAULT}"
INSTALL_REF="${CONFINIA_INSTALL_REF:-$INSTALL_REF_DEFAULT}"
INSTALL_ROOT="${CONFINIA_INSTALL_ROOT:-${XDG_DATA_HOME:-$HOME/.local/share}/confinia/install}"
BIN_DIR="${CONFINIA_BIN_DIR:-$HOME/.local/bin}"

SCRIPT_NAME="$(basename "$0")"
UV_CMD=""
PYTHON_BIN=""
RC_PATH=""
PATH_UPDATED=0

log_info() {
  printf -- '-> %s\n' "$1"
}

log_success() {
  printf -- 'OK %s\n' "$1"
}

log_warn() {
  printf -- '!! %s\n' "$1"
}

log_error() {
  printf -- 'ERR %s\n' "$1" >&2
}

usage() {
  cat <<EOF
Confinia installer

Usage: $SCRIPT_NAME [OPTIONS]

Options:
  --dir PATH       Install root (default: $INSTALL_ROOT)
  --bin-dir PATH   Wrapper directory (default: $BIN_DIR)
  --ref NAME       Git branch or tag to install (default: $INSTALL_REF)
  --repo URL       Git repository to clone (default: $REPO_URL)
  -h, --help       Show this help
EOF
}

detect_os() {
  case "$(uname -s)" in
    Linux)
      log_success "Detected Linux"
      ;;
    Darwin)
      log_success "Detected macOS"
      ;;
    CYGWIN*|MINGW*|MSYS*)
      log_error "Native Windows is not supported."
      log_info "Install WSL2 and run this script inside WSL2."
      exit 1
      ;;
    *)
      log_error "Unsupported operating system: $(uname -s)"
      exit 1
      ;;
  esac
}

require_git() {
  if command -v git >/dev/null 2>&1; then
    log_success "Git found ($(git --version | awk '{print $3}'))"
    return
  fi
  log_error "Git is required but was not found."
  exit 1
}

install_uv() {
  if command -v uv >/dev/null 2>&1; then
    UV_CMD="uv"
    log_success "uv found ($(uv --version 2>/dev/null))"
    return
  fi
  if [ -x "$HOME/.local/bin/uv" ]; then
    UV_CMD="$HOME/.local/bin/uv"
    log_success "uv found at $UV_CMD"
    return
  fi
  log_info "Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  if [ -x "$HOME/.local/bin/uv" ]; then
    UV_CMD="$HOME/.local/bin/uv"
    log_success "uv installed at $UV_CMD"
    return
  fi
  if command -v uv >/dev/null 2>&1; then
    UV_CMD="uv"
    log_success "uv installed"
    return
  fi
  log_error "uv installation completed but uv was not found on PATH."
  exit 1
}

ensure_python() {
  if "$UV_CMD" python find "$PYTHON_VERSION" >/dev/null 2>&1; then
    PYTHON_BIN="$("$UV_CMD" python find "$PYTHON_VERSION")"
    log_success "Python found ($("$PYTHON_BIN" --version 2>&1))"
    return
  fi
  log_info "Installing Python $PYTHON_VERSION via uv"
  "$UV_CMD" python install "$PYTHON_VERSION"
  PYTHON_BIN="$("$UV_CMD" python find "$PYTHON_VERSION")"
  log_success "Python installed ($("$PYTHON_BIN" --version 2>&1))"
}

normalize_path() {
  "$PYTHON_BIN" -c 'import os, pathlib, sys; print(pathlib.Path(os.path.expanduser(sys.argv[1])).resolve())' "$1"
}

checkout_source_ref() {
  local source_root="$1"
  local ref="$2"
  git -C "$source_root" fetch --tags origin
  if git -C "$source_root" show-ref --verify --quiet "refs/tags/$ref"; then
    git -C "$source_root" checkout --detach "$ref"
    return
  fi
  git -C "$source_root" checkout "$ref"
  git -C "$source_root" pull --ff-only origin "$ref"
}

prepare_source_checkout() {
  local source_root="$1"
  local repo_url="$2"
  local ref="$3"
  mkdir -p "$INSTALL_ROOT"
  if [ -d "$source_root/.git" ]; then
    if [ -n "$(git -C "$source_root" status --porcelain)" ]; then
      log_error "Existing managed checkout at $source_root has local modifications."
      log_info "Commit, discard, or remove that checkout before re-running the installer."
      exit 1
    fi
    log_info "Updating managed checkout"
    checkout_source_ref "$source_root" "$ref"
    return
  fi
  if [ -e "$source_root" ]; then
    log_error "Install source path already exists and is not a git checkout: $source_root"
    exit 1
  fi
  local tmp_root="${source_root}.tmp.$$"
  rm -rf "$tmp_root"
  log_info "Cloning Confinia"
  git clone "$repo_url" "$tmp_root"
  checkout_source_ref "$tmp_root" "$ref"
  mv "$tmp_root" "$source_root"
  log_success "Managed checkout ready"
}

install_packages() {
  local source_root="$1"
  local venv_dir="$2"
  log_info "Creating runtime environment"
  if [ -d "$venv_dir" ]; then
    "$UV_CMD" venv --clear --python "$PYTHON_BIN" "$venv_dir"
  else
    "$UV_CMD" venv --python "$PYTHON_BIN" "$venv_dir"
  fi
  "$venv_dir/bin/python" -m ensurepip --upgrade >/dev/null
  log_info "Installing Confinia and alpha-lab"
  "$UV_CMD" pip install --python "$venv_dir/bin/python" --upgrade "$source_root" "$source_root/alpha-lab"
  log_success "Python packages installed"
}

select_shell_rc() {
  local shell_name
  shell_name="$(basename "${SHELL:-}")"
  case "$shell_name" in
    zsh)
      RC_PATH="$HOME/.zshrc"
      ;;
    bash)
      RC_PATH="$HOME/.bashrc"
      ;;
    *)
      RC_PATH="$HOME/.profile"
      ;;
  esac
}

ensure_path_entry() {
  local marker_start="# >>> confinia installer >>>"
  local marker_end="# <<< confinia installer <<<"
  local export_line="export PATH=\"$BIN_DIR:\$PATH\""
  case ":$PATH:" in
    *":$BIN_DIR:"*)
      return
      ;;
  esac
  mkdir -p "$(dirname "$RC_PATH")"
  touch "$RC_PATH"
  if grep -F "$marker_start" "$RC_PATH" >/dev/null 2>&1; then
    return
  fi
  {
    printf '\n%s\n' "$marker_start"
    printf '%s\n' "$export_line"
    printf '%s\n' "$marker_end"
  } >> "$RC_PATH"
  PATH_UPDATED=1
}

write_wrappers_and_manifest() {
  local install_root="$1"
  local source_root="$2"
  local venv_dir="$3"
  local bin_dir="$4"
  local install_ref="$5"
  local repo_url="$6"
  mkdir -p "$bin_dir"
  INSTALL_ROOT="$install_root" \
  SOURCE_ROOT="$source_root" \
  VENV_DIR="$venv_dir" \
  BIN_DIR="$bin_dir" \
  INSTALL_REF="$install_ref" \
  REPO_URL="$repo_url" \
  "$venv_dir/bin/python" - <<'PY'
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from shlex import quote
import subprocess

import alpha_lab
import confinia
from confinia.installation import source_tree_sha256

install_root = Path(os.environ["INSTALL_ROOT"]).resolve()
source_root = Path(os.environ["SOURCE_ROOT"]).resolve()
venv_dir = Path(os.environ["VENV_DIR"]).resolve()
bin_dir = Path(os.environ["BIN_DIR"]).resolve()
install_ref = str(os.environ["INSTALL_REF"]).strip() or "main"
repo_url = str(os.environ["REPO_URL"]).strip()
python_path = venv_dir / "bin" / "python"
confinia_wrapper = (bin_dir / "confinia").resolve()
alpha_wrapper = (bin_dir / "alpha-lab").resolve()


def write_wrapper(path: Path, module: str) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env bash",
                "set -euo pipefail",
                f"export CONFINIA_INSTALL_ROOT={quote(str(install_root))}",
                f"export CONFINIA_SOURCE_ROOT={quote(str(source_root))}",
                f"exec {quote(str(python_path))} -m {module} \"$@\"",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


write_wrapper(confinia_wrapper, "confinia.cli")
write_wrapper(alpha_wrapper, "alpha_lab.cli")

source_revision = (
    subprocess.run(
        ["git", "-C", str(source_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
)
timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
manifest = {
    "install_mode": "git_checkout",
    "install_ref": install_ref,
    "repo_url": repo_url,
    "installed_at_utc": timestamp,
    "updated_at_utc": timestamp,
    "install_root": str(install_root),
    "source_root": str(source_root),
    "source_revision": source_revision,
    "source_tree_sha256": source_tree_sha256(source_root),
    "python": str(python_path),
    "wrapper_path": str(confinia_wrapper),
    "alpha_lab_wrapper_path": str(alpha_wrapper),
    "confinia_version": getattr(confinia, "__version__", None),
    "alpha_lab_version": getattr(alpha_lab, "__version__", None),
}
(install_root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
PY
  log_success "Wrappers and install manifest written"
}

verify_install() {
  local confinia_cmd="$1"
  local alpha_lab_cmd="$2"
  log_info "Verifying installed commands"
  "$confinia_cmd" --help >/dev/null
  "$alpha_lab_cmd" --help >/dev/null
  log_success "Installed commands verified"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dir)
      INSTALL_ROOT="$2"
      shift 2
      ;;
    --bin-dir)
      BIN_DIR="$2"
      shift 2
      ;;
    --ref)
      INSTALL_REF="$2"
      shift 2
      ;;
    --repo)
      REPO_URL="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      log_error "Unknown option: $1"
      usage
      exit 1
      ;;
  esac
done

detect_os
require_git
install_uv
ensure_python
INSTALL_ROOT="$(normalize_path "$INSTALL_ROOT")"
BIN_DIR="$(normalize_path "$BIN_DIR")"
SOURCE_ROOT="$INSTALL_ROOT/source"
VENV_DIR="$INSTALL_ROOT/.venv"
prepare_source_checkout "$SOURCE_ROOT" "$REPO_URL" "$INSTALL_REF"
install_packages "$SOURCE_ROOT" "$VENV_DIR"
select_shell_rc
ensure_path_entry
write_wrappers_and_manifest "$INSTALL_ROOT" "$SOURCE_ROOT" "$VENV_DIR" "$BIN_DIR" "$INSTALL_REF" "$REPO_URL"
verify_install "$BIN_DIR/confinia" "$BIN_DIR/alpha-lab"

echo
log_success "Confinia installed to $INSTALL_ROOT"
if [ "$PATH_UPDATED" -eq 1 ]; then
  log_info "Reload your shell: source $RC_PATH"
fi
log_info "Next: confinia onboard"
log_info "Managed updates: confinia update"

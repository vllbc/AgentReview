#!/bin/sh
# AgentReview one-line installer for macOS & Linux
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --target claude
set -eu

REPO_URL="${AGENTREVIEW_REPO:-https://github.com/vllbc/AgentReview.git}"
DEST="${AGENTREVIEW_INSTALL_DIR:-$HOME/.local/share/agentreview}"
BIN_DIR="${AGENTREVIEW_BIN_DIR:-$HOME/.local/bin}"
TARGET="skill"
EXTRAS=""
REF=""
NO_LAUNCH=0
UNINSTALL=0
PURGE=0
CLI_ONLY=0
RESET_PERMISSIONS=0
REMOVE_SIGNING=0

usage() {
  cat <<'EOF'
AgentReview Installer

Usage:
  install.sh [options]

Options:
  --target <name>   Agent target: skill (default), claude, codex, cursor, gemini, windsurf, opencode, auto
  --extras <name>   Optional extras: docs, web, or all (default: lightweight core desktop only)
  --dir <path>      Install checkout directory (default: ~/.local/share/agentreview)
  --repo <url>      Git repository URL (default: https://github.com/vllbc/AgentReview.git)
  --ref <branch>    Optional branch or tag to checkout
  --cli-only        Skip installing and launching the macOS app
  --reset-permissions  With --uninstall, reset only AgentReview macOS permissions
  --remove-signing  With --uninstall, remove the local AgentReview signing identity
  --no-launch       Do not launch macOS AgentReview.app after installing
  --uninstall       Cleanly remove AgentReview integrations, CLI, app, and checkout
  --purge           With --uninstall, also delete local review database (~/.agentreview)
  -h, --help        Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --target)
      [ "$#" -ge 2 ] || { echo "Missing value for --target" >&2; exit 2; }
      TARGET="$2"; shift 2 ;;
    --extras)
      [ "$#" -ge 2 ] || { echo "Missing value for --extras" >&2; exit 2; }
      EXTRAS="$2"; shift 2 ;;
    --dir)
      [ "$#" -ge 2 ] || { echo "Missing value for --dir" >&2; exit 2; }
      DEST="$2"; shift 2 ;;
    --repo)
      [ "$#" -ge 2 ] || { echo "Missing value for --repo" >&2; exit 2; }
      REPO_URL="$2"; shift 2 ;;
    --ref)
      [ "$#" -ge 2 ] || { echo "Missing value for --ref" >&2; exit 2; }
      REF="$2"; shift 2 ;;
    --cli-only) CLI_ONLY=1; shift ;;
    --reset-permissions) RESET_PERMISSIONS=1; shift ;;
    --remove-signing) REMOVE_SIGNING=1; shift ;;
    --no-launch)
      NO_LAUNCH=1; shift ;;
    --uninstall)
      UNINSTALL=1; shift ;;
    --purge)
      PURGE=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2 ;;
  esac
done

case "$TARGET" in
  skill|claude|codex|cursor|gemini|windsurf|opencode|auto) ;;
  *)
    echo "Invalid --target '$TARGET'. Expected one of: skill, claude, codex, cursor, gemini, windsurf, opencode, auto" >&2
    exit 2 ;;
esac

case "$EXTRAS" in
  ""|docs|web|all) ;;
  *)
    echo "Invalid --extras '$EXTRAS'. Expected one of: docs, web, all" >&2
    exit 2 ;;
esac

OS="$(uname -s)"
case "$OS" in
  Darwin|Linux) ;;
  *)
    echo "Unsupported OS: $OS (this installer supports macOS and Linux)" >&2
    exit 1 ;;
esac

ORIGINAL_PATH="$PATH"
export PATH="$BIN_DIR:$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
ok() { printf '\033[1;32m[✓]\033[0m %s\n' "$*"; }

fail() { echo "$*" >&2; exit 1; }

if [ "$UNINSTALL" = 0 ] && [ "$PURGE$RESET_PERMISSIONS$REMOVE_SIGNING" != 000 ]; then
  fail "Cleanup options require --uninstall."
fi
case "$DEST" in ""|/|.|..|"$HOME") fail "Unsafe install directory." ;; /*) ;; *) DEST=$PWD/$DEST ;; esac
case "$BIN_DIR" in /*) ;; *) BIN_DIR=$PWD/$BIN_DIR ;; esac
case "$REF" in -*|*..*|*[!a-zA-Z0-9_./-]*) fail "Invalid branch or tag." ;; esac
[ ! -L "$DEST" ] && [ ! -L "$DEST/.venv" ] || fail "Install directory or environment is a symbolic link."
VENV_CLI="$DEST/.venv/bin/agentreview"
LINK="$BIN_DIR/agentreview"
MARKER="$DEST/.git/agentreview-installer"
own_link() { [ -L "$LINK" ] && [ "$(readlink "$LINK")" = "$VENV_CLI" ]; }
checkout_git() { git -C "$DEST" "$@"; }
check_project() {
  [ -f "$DEST/uv.lock" ] && [ -f "$DEST/agentreview/cli.py" ] &&
    grep -Eq '^name[[:space:]]*=[[:space:]]*"agentreview-local"[[:space:]]*$' "$DEST/pyproject.toml" ||
    fail "Unrecognized checkout, keeping $DEST intact."
}
if [ -e "$DEST" ]; then
  check_project
  [ -d "$DEST/.git" ] && [ ! -L "$DEST/.git" ] || fail "Only a Git checkout can be reused automatically. Keeping $DEST."
  ORIGIN=$(checkout_git remote get-url origin)
  [ "${ORIGIN%.git}" = "${REPO_URL%.git}" ] || fail "Existing origin differs from the selected repository. Keeping $DEST."
fi
if [ "$UNINSTALL" = 1 ]; then
  if [ ! -e "$DEST" ]; then
    own_link && rm "$LINK"
    [ "$PURGE$RESET_PERMISSIONS$REMOVE_SIGNING" = 000 ] || fail "No installer checkout. Use the installed agentreview uninstall command for cleanup."
    ok "No installer checkout at $DEST."
    exit 0
  fi
  [ -x "$VENV_CLI" ] || fail "CLI missing. Kept $DEST and integrations for recovery."
  set -- uninstall
  if [ "$PURGE" = 1 ]; then set -- "$@" --purge; fi
  if [ "$RESET_PERMISSIONS" = 1 ]; then set -- "$@" --reset-permissions; fi
  if [ "$REMOVE_SIGNING" = 1 ]; then set -- "$@" --remove-signing; fi
  if [ "$CLI_ONLY" = 1 ]; then set -- "$@" --keep-app; fi
  "$VENV_CLI" "$@" || fail "Uninstall did not finish. Checkout preserved."
  if own_link; then rm "$LINK"; fi
  # User-created clones, changes, ignored personal files, stashes and local branches survive.
  CLEAN=$(checkout_git status --porcelain)
  OTHER=$(checkout_git ls-files --others --exclude='/.venv/' --exclude='__pycache__/' --exclude='/agentreview_local.egg-info/')
  HEAD=$(checkout_git rev-parse HEAD)
  if [ -f "$MARKER" ] && [ ! -L "$MARKER" ] && [ "$(cat "$MARKER")" = "$HEAD" ] &&
     [ -z "$CLEAN$OTHER" ] && [ -z "$(checkout_git stash list)" ] &&
     [ "$(checkout_git for-each-ref --format='%(objectname)' refs/heads | wc -l)" -le 1 ] &&
     [ "$(checkout_git worktree list --porcelain | grep -c '^worktree ')" -eq 1 ]; then
    rm -rf "$DEST"
    ok "Removed installer checkout."
  else
    warn "Kept $DEST because it contains other files, local work or an unmanaged checkout."
  fi
  if [ "$PURGE" = 0 ]; then echo "Local review history preserved."; fi
  exit 0
fi
if [ -e "$LINK" ] || [ -L "$LINK" ]; then
  own_link || fail "Command already exists at $LINK. Choose AGENTREVIEW_BIN_DIR or use the existing installation."
fi
log "Installing AgentReview ($OS, target=$TARGET)..."
if ! command -v uv >/dev/null 2>&1; then
  command -v curl >/dev/null 2>&1 || fail "Install uv first: https://docs.astral.sh/uv/"
  log "Installing uv from astral.sh..."
  UV_SCRIPT=$(mktemp)
  trap 'rm -f "$UV_SCRIPT"' EXIT
  curl -fsSL https://astral.sh/uv/install.sh -o "$UV_SCRIPT"
  sh "$UV_SCRIPT"
  rm -f "$UV_SCRIPT"
  trap - EXIT
fi
ok "$(uv --version)"
mkdir -p "$(dirname "$DEST")" "$BIN_DIR"
OLD=""
NEW=""
BACKUP=""
TMP_AR=""
MOUNTED=0
MANAGED=0
cleanup_install() {
  status=$?
  trap - EXIT INT TERM
  if [ "$MOUNTED" = 1 ]; then /usr/bin/hdiutil detach "$TMP_AR/mount" -quiet || true; fi
  if [ -n "$TMP_AR" ]; then
    rm -f "$TMP_AR/AgentReview-macOS.dmg" "$TMP_AR/checksum" "$TMP_AR/source.tar.gz"
    rmdir "$TMP_AR/mount" "$TMP_AR" 2>/dev/null || true
  fi
  if [ -n "$BACKUP" ]; then
    if [ "$status" != 0 ] && [ -n "$NEW" ]; then
      if [ "$(checkout_git rev-parse HEAD)" = "$NEW" ] && [ -z "$(checkout_git status --porcelain)" ] &&
         checkout_git reset --keep "$OLD" &&
         { [ ! -e "$DEST/.venv" ] || mv "$DEST/.venv" "$BACKUP/failed"; } &&
         { [ ! -d "$BACKUP/venv" ] || mv "$BACKUP/venv" "$DEST/.venv"; }; then
        warn "Restored previous checkout and environment."
      else
        warn "Files changed. Kept recovery copy at $BACKUP (previous commit $OLD)."
        exit "$status"
      fi
    fi
    rm -rf "$BACKUP"
  fi
  exit "$status"
}
trap cleanup_install EXIT
trap 'exit 130' INT TERM
if [ -d "$DEST" ]; then
  CLEAN=$(checkout_git status --porcelain)
  [ -z "$CLEAN" ] || fail "Working tree has local changes. Kept $DEST."
  OLD=$(checkout_git rev-parse HEAD)
  if [ -f "$MARKER" ] && [ ! -L "$MARKER" ] && [ "$(cat "$MARKER")" = "$OLD" ]; then MANAGED=1; fi
  # A detached install stays pinned unless a new --ref is requested.
  BRANCH=$(checkout_git symbolic-ref -q --short HEAD || true)
  SELECTED=${REF:-$BRANCH}
  NEXT="$OLD"
  if [ -n "$SELECTED" ]; then
    checkout_git fetch --no-tags origin "$SELECTED"
    NEXT=$(checkout_git rev-parse --verify 'FETCH_HEAD^{commit}')
    checkout_git merge-base --is-ancestor "$OLD" "$NEXT" || fail "Cannot fast-forward to the requested revision."
  fi
  BACKUP=$(mktemp -d "$(dirname "$DEST")/.agentreview-rollback.XXXXXX")
  if [ -d "$DEST/.venv" ]; then cp -Rp "$DEST/.venv" "$BACKUP/venv"; fi
  checkout_git merge --ff-only "$NEXT"
  NEW="$NEXT"
elif command -v git >/dev/null 2>&1; then
  if [ -n "$REF" ]; then
    git clone --depth 1 --branch "$REF" -- "$REPO_URL" "$DEST"
  else
    git clone --depth 1 -- "$REPO_URL" "$DEST"
  fi
  MANAGED=1
else
  case "$REPO_URL" in https://github.com/*) ;; *) fail "Install Git for this repository." ;; esac
  TMP_AR=$(mktemp -d)
  curl -fsSL "${REPO_URL%.git}/archive/${REF:-main}.tar.gz" -o "$TMP_AR/source.tar.gz"
  mkdir "$DEST"
  tar -xz -C "$DEST" --strip-components 1 -f "$TMP_AR/source.tar.gz"
fi
check_project
unset VIRTUAL_ENV
export UV_PROJECT_ENVIRONMENT="$DEST/.venv"
PREVIOUS=""
if [ -x "$DEST/.venv/bin/python" ]; then
  PREVIOUS=$("$DEST/.venv/bin/python" -I -c 'import importlib.util as u
print(" ".join(k for k, m in (("docs","pypdfium2"),("web","playwright")) if u.find_spec(m)))')
fi
set -- sync --frozen --no-dev
for extra in docs web; do
  case " $EXTRAS $PREVIOUS " in *" all "*|*" $extra "*) set -- "$@" --extra "$extra" ;; esac
done
(cd "$DEST" && uv "$@")
[ -x "$VENV_CLI" ] || fail "CLI missing at $VENV_CLI"
"$VENV_CLI" install --target "$TARGET" --dry-run >/dev/null
APP_READY=0
if [ "$OS" = Darwin ] && [ "$CLI_ONLY" = 0 ]; then
  if /usr/bin/xcode-select -p >/dev/null 2>&1 && [ -x /usr/bin/clang ]; then
    log "Building AgentReview.app..."
    "$DEST/.venv/bin/python" -I -c "from agentreview.desktop import build; build()"
    APP_READY=1
  else
    log "Checking for a signed, notarized Universal2 release..."
    VERSION=$("$DEST/.venv/bin/python" -I -c 'from agentreview.updater import current_version; print(current_version())')
    DMG_URL="https://github.com/vllbc/AgentReview/releases/download/v$VERSION/AgentReview-macOS.dmg"
    TMP_AR=${TMP_AR:-$(mktemp -d)}
    TMP_DMG="$TMP_AR/AgentReview-macOS.dmg"
    mkdir "$TMP_AR/mount"
    if curl -fsSL --retry 2 "$DMG_URL" -o "$TMP_DMG" &&
       curl -fsSL --retry 2 "$DMG_URL.sha256" -o "$TMP_AR/checksum" &&
       EXPECTED=$(awk 'NR==1{print $1}' "$TMP_AR/checksum") &&
       [ "$EXPECTED" = "$(shasum -a 256 "$TMP_DMG" | awk '{print $1}')" ] &&
       /usr/bin/hdiutil verify "$TMP_DMG" -quiet &&
       /usr/bin/hdiutil attach "$TMP_DMG" -readonly -mountpoint "$TMP_AR/mount" -nobrowse -quiet; then
      MOUNTED=1
      "$DEST/.venv/bin/python" -I -c 'from agentreview.desktop import install_portable
from pathlib import Path
import sys
install_portable(Path(sys.argv[1]))' "$TMP_AR/mount/AgentReview.app"
      APP_READY=1
    else
      fail "No verified desktop build for v$VERSION. Install Xcode Command Line Tools, or use --cli-only."
    fi
  fi
fi
"$VENV_CLI" install --target "$TARGET" >/dev/null
if ! own_link; then ln -s "$VENV_CLI" "$LINK"; fi
if [ "$MANAGED" = 1 ]; then checkout_git rev-parse HEAD > "$MARKER"; fi
NEW=""
ok "Installed $LINK ($TARGET)"
if [ "$APP_READY" = 1 ]; then
  if [ "$NO_LAUNCH" = 0 ]; then "$VENV_CLI" desktop >/dev/null; fi
  command -v ffmpeg >/dev/null 2>&1 || warn "Optional recording tools: brew install ffmpeg"
  echo "Press ⌥⇧A to annotate. Local signing is optional. Set it up before granting permissions for more reliable upgrades."
fi
"$VENV_CLI" doctor
case ":${ORIGINAL_PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *) warn "Add $BIN_DIR to your PATH to use agentreview anywhere." ;;
esac

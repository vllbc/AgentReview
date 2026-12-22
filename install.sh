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
REF=""
NO_LAUNCH=0
UNINSTALL=0
PURGE=0

usage() {
  cat <<'EOF'
AgentReview Installer

Usage:
  install.sh [options]

Options:
  --target <name>   Agent target: skill (default), claude, codex, cursor, gemini, auto
  --dir <path>      Install checkout directory (default: ~/.local/share/agentreview)
  --repo <url>      Git repository URL (default: https://github.com/vllbc/AgentReview.git)
  --ref <branch>    Optional branch or tag to checkout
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
    --dir)
      [ "$#" -ge 2 ] || { echo "Missing value for --dir" >&2; exit 2; }
      DEST="$2"; shift 2 ;;
    --repo)
      [ "$#" -ge 2 ] || { echo "Missing value for --repo" >&2; exit 2; }
      REPO_URL="$2"; shift 2 ;;
    --ref)
      [ "$#" -ge 2 ] || { echo "Missing value for --ref" >&2; exit 2; }
      REF="$2"; shift 2 ;;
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
  skill|claude|codex|cursor|gemini|auto) ;;
  *)
    echo "Invalid --target '$TARGET'. Expected one of: skill, claude, codex, cursor, gemini, auto" >&2
    exit 2 ;;
esac

OS="$(uname -s)"
case "$OS" in
  Darwin|Linux) ;;
  *)
    echo "Unsupported OS: $OS (this installer supports macOS and Linux)" >&2
    exit 1 ;;
esac

export PATH="$BIN_DIR:$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
ok() { printf '\033[1;32m[✓]\033[0m %s\n' "$*"; }

if [ "$UNINSTALL" -eq 1 ]; then
  log "Uninstalling AgentReview (purge=$PURGE)..."
  CLI_CAND=""
  if [ -x "$DEST/.venv/bin/agentreview" ]; then
    CLI_CAND="$DEST/.venv/bin/agentreview"
  elif command -v agentreview >/dev/null 2>&1; then
    CLI_CAND="$(command -v agentreview)"
  fi
  if [ -n "$CLI_CAND" ]; then
    if [ "$PURGE" -eq 1 ]; then
      "$CLI_CAND" uninstall --purge >/dev/null || true
    else
      "$CLI_CAND" uninstall >/dev/null || true
    fi
  fi
  if [ -L "$BIN_DIR/agentreview" ] || [ -f "$BIN_DIR/agentreview" ]; then
    rm -f "$BIN_DIR/agentreview"
  fi
  if [ -d "$DEST" ] && [ -f "$DEST/pyproject.toml" ] && grep -q 'agentreview-local' "$DEST/pyproject.toml" 2>/dev/null; then
    rm -rf "$DEST"
    ok "Removed checkout: $DEST"
  fi
  ok "AgentReview has been cleanly uninstalled."
  if [ "$PURGE" -eq 0 ]; then
    echo "Local review history in ~/.agentreview was preserved (re-run with --purge to delete it)."
  fi
  exit 0
fi

log "Installing AgentReview ($OS, target=$TARGET)..."

# 1. Ensure uv is available (uv also manages Python 3.11+ automatically)
if ! command -v uv >/dev/null 2>&1; then
  if command -v curl >/dev/null 2>&1; then
    log "uv not found — installing uv from https://astral.sh/uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  else
    echo "Neither 'uv' nor 'curl' is available. Please install uv first: https://docs.astral.sh/uv/" >&2
    exit 1
  fi
fi
ok "uv $(uv --version 2>/dev/null || true)"

# 2. Clone or safely update persistent checkout
mkdir -p "$(dirname "$DEST")"
if [ -d "$DEST" ]; then
  if [ ! -f "$DEST/pyproject.toml" ] || ! grep -q 'agentreview-local' "$DEST/pyproject.toml" 2>/dev/null; then
    echo "Refusing to overwrite unrelated directory: $DEST" >&2
    echo "Use --dir <other-path> to choose another location." >&2
    exit 1
  fi
  if [ -d "$DEST/.git" ] && command -v git >/dev/null 2>&1; then
    if [ -z "$(git -C "$DEST" status --porcelain 2>/dev/null)" ]; then
      log "Updating existing checkout in $DEST..."
      git -C "$DEST" pull --ff-only >/dev/null 2>&1 || warn "Could not fast-forward $DEST; keeping current files."
    else
      warn "Local modifications detected in $DEST; keeping existing working tree."
    fi
  fi
else
  if command -v git >/dev/null 2>&1; then
    log "Cloning AgentReview into $DEST..."
    if [ -n "$REF" ]; then
      git clone --depth 1 --branch "$REF" -- "$REPO_URL" "$DEST"
    else
      git clone --depth 1 -- "$REPO_URL" "$DEST"
    fi
  elif command -v curl >/dev/null 2>&1 && command -v tar >/dev/null 2>&1; then
    log "git not found — downloading archive into $DEST..."
    TAR_REF="${REF:-main}"
    ARCHIVE_URL="$(printf '%s' "$REPO_URL" | sed 's/\.git$//')/archive/refs/heads/${TAR_REF}.tar.gz"
    TMP_ARC="$(mktemp -d)"
    trap 'rm -rf "$TMP_ARC"' EXIT
    curl -fsSL "$ARCHIVE_URL" | tar -xz -C "$TMP_ARC"
    EXTRACTED="$(find "$TMP_ARC" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    mv "$EXTRACTED" "$DEST"
  else
    echo "git (or curl + tar) is required to download AgentReview." >&2
    exit 1
  fi
fi

# 3. Sync locked Python environment (uv downloads Python 3.11+ if needed)
log "Setting up Python environment..."
(cd "$DEST" && uv sync --frozen --no-dev)

VENV_CLI="$DEST/.venv/bin/agentreview"
if [ ! -x "$VENV_CLI" ]; then
  echo "Expected CLI not found at $VENV_CLI" >&2
  exit 1
fi

# 4. Expose global `agentreview` command in ~/.local/bin
mkdir -p "$BIN_DIR"
ln -sf "$VENV_CLI" "$BIN_DIR/agentreview"
ok "Installed CLI -> $BIN_DIR/agentreview"

# 5. Register Agent Skill / MCP integration
log "Configuring agent integration (--target $TARGET)..."
"$VENV_CLI" install --target "$TARGET" >/dev/null
ok "Configured target: $TARGET"

# 6. macOS native app build & launch
if [ "$OS" = "Darwin" ]; then
  if ! /usr/bin/xcode-select -p >/dev/null 2>&1 || [ ! -x /usr/bin/clang ]; then
    warn "Xcode Command Line Tools are required to compile AgentReview.app."
    warn "Run:  xcode-select --install"
    warn "Then: agentreview desktop"
  else
    log "Building /Applications/AgentReview.app..."
    "$DEST/.venv/bin/python" -c "from agentreview.desktop import build; build()"
    ok "Built native macOS app"
    if [ "$NO_LAUNCH" -eq 0 ]; then
      log "Launching AgentReview menu bar app..."
      "$VENV_CLI" desktop >/dev/null 2>&1 || warn "AgentReview may already be running in your menu bar."
    fi
  fi
  if ! command -v ffmpeg >/dev/null 2>&1; then
    warn "Optional: install FFmpeg for ⌥⇧R region MP4 encoding & keyframes: brew install ffmpeg"
  fi
fi

# 7. Run health diagnostics
log "Running agentreview doctor..."
"$VENV_CLI" doctor || true

echo ""
ok "AgentReview installation complete!"
case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    warn "Add $BIN_DIR to your shell PATH to run 'agentreview' anywhere:"
    echo "  export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac
if [ "$OS" = "Darwin" ]; then
  echo "Next steps:"
  echo "  1. Open System Settings -> Privacy & Security -> enable Screen Recording & Accessibility for AgentReview."
  echo "  2. Press Option+Shift+A (⌥⇧A) anywhere to annotate, or click the AgentReview menu bar icon."
fi

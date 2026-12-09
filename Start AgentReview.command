#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
if [[ ! -x .venv/bin/agentreview ]]; then
  uv sync --frozen --no-dev
fi
if .venv/bin/python -c 'from agentreview.desktop import _lock_held;raise SystemExit(int(not _lock_held()))'; then
  open -b local.agentreview.desktop
  exit
fi
AR_SHOW_CLIENT=1 .venv/bin/agentreview desktop

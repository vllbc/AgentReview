#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"
if [[ ! -x .venv/bin/agentreview ]]; then
  uv sync --frozen --no-dev
fi
if [[ ! -e "${AGENTREVIEW_HOME:-$HOME/.agentreview}/agent.json" ]]; then
  .venv/bin/agentreview init --gui
fi
url="http://127.0.0.1:${AGENTREVIEW_PORT:-7823}"
if curl -fsS "$url/api/reviews" >/dev/null 2>&1; then
  open "$url"
  exit
fi
.venv/bin/agentreview serve &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for attempt in {1..60}; do
  if curl -fsS "$url/api/reviews" >/dev/null 2>&1; then
    open "$url"
    break
  fi
  sleep 0.25
done
wait "$pid"

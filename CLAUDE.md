# Claude Code Instructions (`CLAUDE.md`)

Read [`AGENTS.md`](./AGENTS.md) in full before making architectural, native macOS (`Desktop.m` / `Client.h` / `Client.inc`), terminal bridge (`terminal_bridge.py`), or dependency changes. It is the canonical engineering playbook for this repository.

## Quick Guardrails
- **Never spam live chats**: Always run `pytest` with `AGENTREVIEW_HOME=$(mktemp -d)`.
- **Keep core install slim (~42 MB)**: Never introduce top-level imports of `playwright`, `pypdfium2`, or `pptx` outside lazy `[docs]` / `[web]` guarded blocks.
- **Native macOS UI changes**: Compile and verify with `.venv/bin/python tests/desktop_native.py` in both Light and Dark modes (`AR_TEST_DARK=1 AR_TEST_SHOTS=...`).
- **Codesign safety**: Always test `codesign --verify --deep --strict /Applications/AgentReview.app` after rebuilding; never launch the binary directly via `Popen` (use `/usr/bin/open` so macOS TCC attributes permissions to `AgentReview.app`).
- **Before finishing**: Run `uv run --frozen ruff check agentreview tests` and `AGENTREVIEW_HOME=$(mktemp -d) .venv/bin/python -m pytest -q`.

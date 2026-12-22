# Contributing to AgentReview

Thank you for your interest in improving AgentReview!

## Local Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --frozen
```

Optional local tools for full test coverage:
- **FFmpeg** (`brew install ffmpeg`) — MP4 transcoding and recording keyframes
- **LibreOffice** (`brew install --cask libreoffice`) — PPTX / DOCX rendering
- **Google Chrome** (or `uv run playwright install chromium`) — HTML reports and Live Web tests
- **Xcode Command Line Tools** (macOS) — compiling the native menu bar app (`Desktop.m`)

## Running Tests

```sh
# Lint & unit tests (runs in CI)
uv run --frozen ruff check agentreview tests
uv run --frozen python -m pytest -q

# End-to-end browser & T3 bridge tests (runs in CI)
uv run --frozen python tests/browser.py
uv run --frozen python tests/t3_browser.py

# macOS native client & floating dock smoke test (interactive macOS session)
uv run --frozen python tests/desktop_native.py

# Optional isolated local CLI agent tests (requires codex / pi CLIs; no model calls)
uv run --frozen python tests/local_agents.py

# Package & lockfile verification
uv lock --check
uv build
```

## Guidelines

- Never send test messages to real user conversations; keep all tests isolated with temporary `AGENTREVIEW_HOME` directories and mocked transports.
- Keep user-controlled document contents, screenshots, and annotations strictly separated from automated delivery commands (no prompt/shell injection).
- Update `uv.lock` (`uv lock`) whenever `pyproject.toml` changes, and run `ruff check` + `pytest` before opening a pull request.

## Releasing & PyPI Publishing

Tagging a version (for example `git tag v0.4.1 && git push origin v0.4.1`) triggers [`.github/workflows/release.yml`](.github/workflows/release.yml):

1. Builds and verifies Python sdist + wheel (`uv build`).
2. Builds a portable Universal2 (`arm64` + `x86_64`) `AgentReview-macOS.dmg` with SHA256 checksum on `macos-latest`.
3. Publishes a GitHub Release attaching the `.dmg`, `.sha256`, wheel, and sdist.
4. Optionally publishes to PyPI via **OIDC Trusted Publishing** once you register `vllbc/AgentReview` (`release.yml`, environment `pypi`) on PyPI and set repository variable `ENABLE_PYPI_PUBLISH=true`.
5. A Homebrew Formula template is ready in [`packaging/homebrew/agentreview.rb`](packaging/homebrew/agentreview.rb) for a future `vllbc/homebrew-tap` repository.

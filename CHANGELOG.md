# Changelog

All notable changes to AgentReview are documented in this file.

## [0.4.1] - 2026-12-22

### Added
- **Pro visual markup & security mosaic redaction** in the macOS composer: 6 tools (`查看` / `箭头` / `框选` / `序号 ①②③` / `画笔` / `打码`), 4 color swatches, `⌘1`–`⌘6` tool shortcuts, preset chips, and post-redaction background Vision OCR.
- **Live 6× pixel magnifier loupe & `#HEX` color picker** during `⌥⇧A` selection (press `C` to copy hex; sampled color attached to annotation context).
- **In-modal video playback preview** (`AVPlayerLayer`) for `⌥⇧R` region recordings, plus a live red recording boundary frame and 10-second countdown warning before the 60s cap.
- **Persistent annotation queue (`0600`)**, Queue Manager sheet, and Floating Dock right-click context menu.
- **Live Web upgrades**: `⏸ 动画` toggle (freezes CSS animations, Web Animations API, and `<video>`), `Tab` / `↑` / `↓` parent-child element walk, React component detection, console error & failed request capture, and structured Markdown copy.
- **`agentreview doctor`** CLI diagnostic command (with LaunchServices macOS TCC check and `--json` output).
- **One-line installer (`install.sh`) & portable Universal2 DMG**: POSIX `curl | sh` installer (`uv`, global `~/.local/bin/agentreview`, Skill/MCP setup, macOS build & `doctor`), portable `arm64 + x86_64` DMG packaging without host-specific `ARPythonPath`, enhanced native Python discovery (`~/.local/bin/agentreview` shebang, `uv tool`, `pipx`), friendly `xcode-select --install` guidance, and automated GitHub Release / optional PyPI OIDC Trusted Publishing workflow (`.github/workflows/release.yml`).

### Changed
- Slimmed repository for first public release: removed legacy `panel.html`/`panel.js`, obsolete AppleScript picker, and duplicate `agentreview/SKILL.md`; deduplicated Objective-C and Python helpers; refreshed `uv.lock` and added macOS CI compile job.

### Fixed
- Fixed `ffmpeg` odd-dimension recording conversion failures (`scale=trunc(iw/2)*2:trunc(ih/2)*2`) and evenly spaced full-duration keyframe extraction.
- Fixed `review_desktop_done` MCP tool availability, SQLite WAL + lock-free document rendering, Claude Code mid-file `aiTitle` discovery, stale Unix socket recovery, and Codex TOML path updates on re-install.

## [0.4.0] - 2026-12-16

### Added
- Native macOS menu bar app (`AgentReview.app`) with resizable vibrancy Client window, History tab (`最近发送`), Launch at Login (`SMAppService`), multi-monitor frozen-screen selection, AX element hierarchy navigation (`Tab`/`↑`/`Space`), and self-contained structured Markdown copy prompts.
- Local multi-agent discovery & exact-conversation routing across T3 Code, Codex, Claude Code, Antigravity (T3-hosted & standalone), Pi (`pi-bridge.ts`), Gemini CLI, and temporary `agentreview listen` / `review_listen` online receivers.

## [0.3.0] - 2026-10-18

### Added
- Document review viewer for PPTX, DOCX, PDF, static HTML, and images with structural element matching, side-by-side revision diffs, and canvas walkthrough recordings.
- Experimental Live Web review mode (`agentreview web`) and MCP server (`agentreview mcp`).

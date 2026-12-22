# Changelog

All notable changes to AgentReview are documented in this file.

## [0.5.0] - 2026-12-22

### Added
- **Clean uninstall (`agentreview uninstall [--purge]` & `install.sh --uninstall [--purge]`)**: Surgically removes only `agentreview` MCP/Skill entries from Claude Code, Codex, Cursor, and Gemini configs without disturbing other settings, removes `.app` and CLI symlink, and preserves `~/.agentreview` unless `--purge` is passed.
- **In-app one-click MCP connect & disconnect**: Inspect MCP integration status and connect/disconnect Claude Code, Codex, Cursor, or Gemini directly inside the native macOS client window.
- **Customizable global shortcuts**: Click-to-record custom hotkeys for Annotate (`⌥⇧A` default) and Region Record (`⌥⇧R` default) inside General Settings, persisted in `NSUserDefaults` with instant re-registration and 1-click Reset Defaults.
- **Per-app floating dock blocklist**: Right-click the floating dock to hide it only in the current app (`不在 <App> 显示悬浮条`), with a 1-click clear button in General Settings.
- **Local secret detection & 1-click auto-redact**: On-device macOS Vision OCR automatically scans screenshot crops for leaked API keys / tokens (`sk-...`, `ghp_...`, `AKIA...`, `AIza...`, `Bearer ...`, private keys) and offers a 1-click **Auto-Redact** button to stamp irreversible security mosaic over detected regions.
- **Bilingual Chinese / English native UI**: Automatically follows macOS locale (`Auto` / `中文` / `English` switcher in General Settings) across the menu bar, floating dock, annotation composer, and native client window.
- **Persistent local macOS code signing (`agentreview setup-signing`)**: Creates a trusted local certificate (`AgentReview Local Signer`) in the login Keychain so macOS Screen Recording & Accessibility permissions persist across native rebuilds, exposed both in CLI and General Settings.
- **Magpie-inspired version check & in-app one-click updater (`agentreview update`)**: Checks GitHub Releases (6h cache + zero-rate-limit `302 Location` fallback), detects `git_checkout` / `uv_tool` / `manual` installs, safely blocks on dirty git trees, and upgrades + relaunches in place.
- **Homebrew Formula template**: Added [`packaging/homebrew/agentreview.rb`](packaging/homebrew/agentreview.rb) for future `brew tap` distribution.

### Fixed
- Fixed `ARMarkupCanvas` drag gestures being hijacked by `movableByWindowBackground` on the compose modal (`mouseDownCanMoveWindow` + `acceptsFirstMouse`).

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

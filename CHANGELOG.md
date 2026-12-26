# Changelog

All notable changes to AgentReview are documented in this file.

## [0.10.0] - 2026-12-26

- **Unified Native macOS AppKit Control Language & Accessibility**: Introduced adaptive `ARInputBox`, `ARCheckboxButton`, `ARSegmentedControl`, `ARSwitch`, `ARPageImageView`, rounded `ARScrollFadeView`, and `ARActionButton` hover/press states + `⌘↩`/`⌥↩` keycap hints; unified all alerts via `arMakeAlert()` with app icon & effective appearance; added native Full Keyboard Access focus rings (`focusRingMaskBounds`/`drawFocusRingMask`) across all 7 custom unbordered controls plus keyboard/VoiceOver controls.
- **Compose Canvas, Markup & Quick-Note Polish**: Added canvas zoom/pan, resizable Compose window, 6-color palette with high-contrast Dark Mode swatch rings, `S/M/L` stroke weights, snapshot-based undo/redo (`⌘Z`/`⌘⇧Z`), geometric shape hit-testing/drag/delete, `@4x` Retina practice assets, and smooth dynamic height expansion with 1-click inline secret redaction in Quick-Note popover.
- **Visual Recording Timeline & Export Preview**: Replaced legacy sliders with a filmstrip `ARTimelineScrubber` featuring tabular timecodes, draggable trim handles, clamped playhead, and arrow-key/VoiceOver seeking; migrated recording export progress and preview to bespoke `ARSheet` panels.
- **Verification, Queue, History & Delivery UX**: Added sequential multi-item verification navigation/auto-advance, `2-Up`/`Slider` side-by-side comparison mode with synced zoom/pan, framed multi-page document comparison with custom page pickers, bespoke `ARSheet` batch/ignore/queue-edit modals, 1-click inline cross-session `Move Here` in Queue, Linear-style History Detail timeline, strict single-primary-CTA delivery recovery banners, and stronger active-receiver/live-terminal differentiation in Sessions.
- **Complete Bilingual (ZH/EN) Localization & Apple HIG Consistency**: Added `mode_en` / `arLocalizedAgentMode()`, `arPlural()`, localized macOS Edit menu (live-updated on language switch), 20-role English AX labels, localized capture/recording HUD & alerts, and consistent Apple macOS HIG Title Case across all English buttons, menus, and dock pills.

## [0.9.0] - 2026-12-24

- Use the native macOS floating dock for all document reviews. The local web reader, browser pairing, and Linux installation support have been removed. Existing Linux installations can still be uninstalled.
- Replace local reader links with `agentreview resume ID` or the returned `resume_url`. Remove `--viewer` from `present`, `open`, and `resume`. Live website review still supports `agentreview web --viewer web` for the experimental Playwright overlay.
- Restart outdated local services on upgrade. Keep the current review when opening a new website fails, preserve revision indicators after a failed reopen, and report floating dock launch failures separately.

## [0.8.1] - 2026-12-24

- Accelerate local session discovery: read T3 Code's `statev2.sqlite` directly with `json_extract` instead of spawning per-project CLI subprocesses (71×–285× faster), and scan Claude Code `.jsonl` files with bounded head/tail windows (12×–700× faster).
- Accelerate visual document matching using macOS Accelerate (`vDSP_conv` / `vDSP_vfltu8`) with content-addressed page thumbnail caching and pure-Python fallback.
- Speed up batch submission and local RPC/DB operations via single-transaction `live.annotate_batch()`, thread-local SQLite connection reuse, bulk `history()` queries, O(1) PNG header checks in `optimize_image_for_ai`, C-accelerated Pillow BOX SSIM and RGB-LUT diff overlays, and lazy CLI imports.
- Parallelize native macOS visual region scanning (`arTextBands` + `arFindFills`) and deduplicate shared backend/Obj-C helpers.

## [0.8.0] - 2026-12-24

- Add a relocatable Universal2 standalone runtime and PDFKit fallback for PDF review.
- Keep optional extensions outside the signed app, retain installed extras, restart only the matching local service, and roll back on timeout.
- Keep uncertain page matches and recordings out of the default approval set. Let reviewers correct page pairs manually.
- Add a no-permission three-step local practice flow with click or drag selection, note editing and private preview.
- Improve delivery receipts, exact-batch retry, reconnect recovery, review-context isolation and native permission recheck.
- Improve PDF, DOCX, PPTX, HTML and SVG grounding with high-accuracy OCR, table cells, grouped shapes, reordered slides, duplicate evidence downgrading and manual candidates.

## [0.7.8] - 2026-12-23

- Add `agentreview doctor --fix` to start the local service before diagnostics.

## [0.7.7] - 2026-12-23

- Make uncertain delivery recovery explicit with a check-before-retry action.

## [0.7.6] - 2026-12-23

- Fix editable-development builds using stale wheel metadata for the app version.

## [0.7.5] - 2026-12-23

- Simplify permission settings language so first-time users see the outcome instead of signing terminology.

## [0.7.4] - 2026-12-23

- Lower first-run friction with a direct practice instruction and clearer local-only wording.
- Hide empty verification placeholders from the dock and menu while preserving compatibility with older single-item responses.

## [0.7.3] - 2026-12-23

- Documentation release. Updated the English and Chinese quick starts for native review, resuming conversations, batch approval, file replacement and undo.
- Clarified optional dependencies, delivery status, browser pairing and cleanup. No changes to application behavior.

## [0.7.2] - 2026-12-23

- Resume old review links in the native macOS app with the original conversation binding.
- Keep paired Web tabs stable while adding an explicit Web fallback.
- Make Codex queue failures fall back safely to the live terminal path.
- Restore the pending verification prompt when saving a decision fails.
- Validate review URLs and retry cold-start deep links safely.

## [0.7.1] - 2026-12-23

Includes the 0.7.0 changes below. Corrects Universal2 verification in CI and distinguishes private test notes from macOS temporary paths.

## [0.7.0] - 2026-12-23 (tag only)

- Open deliverables in native macOS apps with a review dock bound to the source session. Keep the local reader as an optional fallback.
- Select text, controls and chart elements, scroll during annotation, preview context, mask recordings and recover queued notes after restart.
- Separate GUI and terminal destinations. Add task claiming, progress, replies and per-item verification.
- Use source snapshots for document comparisons where available. Hide unavailable verification prompts after failed positioning.
- Add local CLI `revision --overwrite` for a separate revised file and an unchanged prior source. Internal review snapshots remain until cleanup.
- Isolate local browser sessions, protect existing installations and retain optional extras during upgrades.

## [0.6.2] - 2026-12-22

### Added
- **Zero-message live TUI discovery & 6-terminal in-place delivery**: Zero-subprocess macOS `libproc`/`sysctl` process inspection (`<1.2 ms`) surfaces newly opened Claude Code / Codex / Gemini / Pi tabs right at the top of session lists with emerald `● LIVE` + terminal host chips (`Ghostty`, `tmux`, `WezTerm`, `Kitty`, `iTerm2`, `Terminal.app`) and delivers prompts straight into the active terminal pane.
- **On-device Vision PPT/Keynote slide element picking**: `VNRecognizeTextRequest` + `VNDetectRectanglesRequest` + paragraph clustering enables hovering and clicking individual text blocks, bullet lists, and cards inside Keynote, PowerPoint, WPS, and Google Slides.
- **Authentic coding-agent icons & menu bar toggle**: Native macOS `.app` icons (`NSWorkspace`) + crisp vector brand marks in the sidebar; left-click menu bar icon toggles the main window, right-click opens quick menu.
- **`install.sh` Windsurf & OpenCode targets**: Added `windsurf` and `opencode` to `--target` validation alongside Claude Code, Codex, Cursor, Gemini, and Skill.

### Fixed
- **Clean Before/After visual verification**: Stores un-annotated `raw_png` baselines when markup strokes exist and sends clean `after.png` on reject so unchanged screens accurately report `no_change` and Round 2 diffs never pollute.
- **Safe Pixel-to-Source & CJK OCR**: Rejects `$HOME`/`/`/`/tmp` immediately (`<1 ms`), supports 2-char CJK UI labels, deduplicates per-file scoring, and falls back to Vision OCR for dragged regions.
- **Three-round native macOS UI & backend polish**: Fixed Verify modal Enter key safety, multi-monitor frozen capture & loupe, fullscreen video auto-hide dock, non-blocking background auto-prune, atomic `prefs.json`, strict `preferred_tty` isolation, Keychain codesign timeout fallback, and Light/Dark layout clipping.

## [0.6.1] - 2026-12-22

### Added
- High-contrast obsidian floating dock immune to macOS Liquid Glass washout, non-intrusive emerald `✓ Verify` dock pill, automatic T3/document project resolution, and zero-Xcode prebuilt DMG fallback in `install.sh`.

## [0.6.0] - 2026-12-22

### Added
- **`<25 ms` local Pixel-to-Source code locator** (`locate.py`) with ripgrep multi-pattern walk and confidence-scored `file:line` snippets.
- **Smart Multimodal Vision Token Optimizer** (`vision_opt.py`): 28px/512px grid-aligned scaling (60%–77% fewer vision tokens), video keyframe deduplication, and cumulative token savings counter.
- **Before/After Visual Verification loop** (`verify.py` + `ARCompareView`): interactive split slider, pixel-diff heatmap, SSIM/change metrics, and 1-click Accept or Reject-back-to-AI.
- **100× native speed overhaul**: ScreenCaptureKit GPU captures, 120Hz GPU-backed overlay, async coalesced AX hover, hardware ImageIO PNG encoding, O(1) session selection, warm loopback RPC, and SQLite WAL + mmap.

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

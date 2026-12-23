# AgentReview — Engineering Guide & Pitfalls (`AGENTS.md`)

> Single source of truth for AI coding agents and human contributors working on **AgentReview**.
> Every rule below comes from real production bugs and macOS/terminal edge cases hit while building and dogfooding this repo.

---

## 1. Architecture at a Glance

AgentReview is a **~775 KB native macOS Objective-C AppKit menu bar client** backed by a **lightweight local Python FastAPI + SQLite + MCP server** (`127.0.0.1:7823`).

### Core Modules
| Path | Responsibility |
| :--- | :--- |
| `agentreview/Desktop.m` | Native macOS menu bar app (`AgentReview.app`), global hotkeys (`⌥⇧A` / `⌥⇧R`), ScreenCaptureKit capture, multi-monitor overlay (`Shade`), Vision PPT slide picking, Compose modal, Verify modal, Floating Dock (`ARDockCapsuleView`), AVFoundation region recording, warm Keep-Alive HTTP RPC client |
| `agentreview/Client.h` | Pure AppKit UI primitives (`ARCardView`, `ARActionButton`, `ARPillView`, `ARRow`, `ARSearchBar`, `ARMarkupCanvas`, `ARCompareView`, `ARDynamicBox`, `arAgentBrandImage`, hardware `ImageIO` PNG/thumbnail helpers) |
| `agentreview/Client.inc` | Included directly inside `Desk` (`Desktop.m`): main resizable vibrancy window, sidebar, session search/pin/keyboard nav, History + History Detail, General Settings (MCP toggles, Optional Extras, retention, signing, updater) |
| `agentreview/server.py` | FastAPI app (`127.0.0.1:7823`), SQLite WAL storage (`~/.agentreview/review.db`), `/api/client/rpc` fast loopback RPC, `/api/health`, token-compact desktop `/feedback`, non-blocking background auto-prune |
| `agentreview/client.py` | RPC handlers (`catalog`, `sessions` with SWR cache + live TUI overlay, `bind`, `history`, `resend_history`, `delete_history`, `locate`, `verify_*`, `install_extras`, `setup_signing`) |
| `agentreview/desktop.py` | Desktop batch submission (`send`), Vision token optimization, `raw_png` clean baseline persistence, local macOS `.app` compilation (`clang`), codesigning, Universal2 `.dmg` builder |
| `agentreview/terminal_bridge.py` | `<1.2 ms` zero-subprocess macOS `libSystem.B.dylib` (`proc_listallpids` + `proc_pidinfo` + `sysctl KERN_PROCARGS2` + `sysctl KERN_PROC_PID`) live TUI discovery + 2-stage delivery across 6 mainstream terminals (`tmux`, `Ghostty 1.3+`, `WezTerm`, `Kitty`, `iTerm2`, `Terminal.app`) |
| `agentreview/locate.py` | `<25 ms` local Pixel-to-Source `file:line` locator (single multi-pattern `rg`, `$HOME` guard, 2-char CJK OCR support, per-file dedup scoring) |
| `agentreview/vision_opt.py` | 28px/512px grid-aligned image scaling (60%–77% vision token savings), keyframe dedup, thread-safe atomic `prefs.json` |
| `agentreview/verify.py` | Before/After pixel diff + fast local 8×8 SSIM, heatmap rendering, clean baseline comparison, and Round-2 non-poisoning reject loop |
| `agentreview/agents.py` & `agentreview/discovery.py` | Multi-agent config, session discovery (T3, Codex, Claude Code, Antigravity, Pi, Gemini), incremental `(mtime_ns, size)` JSONL caching |
| `agentreview/install.py` & `agentreview/cli.py` | CLI commands, MCP server (`agentreview mcp`), 6-host MCP config install/uninstall, `doctor`, optional extras installer (`[docs]` / `[web]` / `[all]`) |
| `agentreview/render.py`, `agentreview/structure.py`, `agentreview/live.py` | Optional `[docs]` (PDF/PPTX/DOCX) and `[web]` (HTML/Live Web Playwright) pipelines — **must stay lazily imported** |

---

## 2. Non-Negotiable Architecture Invariants

### A. Optional Dependencies (`[docs]` / `[web]` / `[all]`)
- **Core desktop install MUST remain zero-heavy-deps (`~42 MB` venv)**: `pyproject.toml` core `dependencies` contains only `fastapi`, `uvicorn`, `pillow`, `python-multipart`, `mcp`, `httpx`.
- **NEVER** add top-level imports of `playwright`, `pypdfium2`, or `pptx` in any module imported by `cli.py`, `desktop.py`, `server.py`, or `client.py`. Guard them lazily and raise clear `ValueError` hints pointing to `agentreview install-extras` / `--extra docs` / `--extra web`.
- **Union extras on `uv sync`**: Whenever installing one extra via `uv sync --frozen --no-dev`, ALWAYS union currently installed extras (`--extra docs --extra web`) so `uv sync` does not uninstall a previously installed extra.

### B. Native macOS AppKit, Permissions & Signing Pitfalls
1. **LaunchServices TCC Attribution**:
   - NEVER launch `/Applications/AgentReview.app/Contents/MacOS/AgentReview` directly via `subprocess.Popen` — macOS attributes Screen Recording & Accessibility TCC prompts to the parent terminal/IDE process (`t3`, `Ghostty`, etc.) instead of `AgentReview.app`.
   - Always install to `/Applications/AgentReview.app` and launch via `/usr/bin/open` (`LaunchServices`).
2. **Codesign & Keychain Traps**:
   - Ad-hoc signatures (`codesign -s -`) bind macOS TCC grants to the exact binary CDHash; every recompile invalidates permissions until the user removes (`−`) and re-adds (`+`) the app in System Settings. Persistent local signing (`agentreview setup-signing`, cert `AgentReview Local Signer`) fixes this.
   - Non-interactive `codesign -s "AgentReview Local Signer"` can hang forever if Keychain pops an unattended prompt. Always pass `timeout=25`, and on timeout/failure **delete `Contents/MacOS/*.cstemp` and `Contents/_CodeSignature` BEFORE running fallback `codesign --force -s -`** — otherwise the fallback seals a dying `.cstemp` file and fails `codesign --verify --deep --strict`.
   - Portable DMG builds (`portable=True`, `universal=True`) MUST omit host-specific `ARPythonPath` from `Info.plist`.
3. **macOS 15+ SDK & macOS 26 (Tahoe) Liquid Glass Traps**:
   - `CGDisplayCreateImage` is obsoleted in macOS 15 SDK → use weak-linked `ScreenCaptureKit` (`SCScreenshotManager`) with `screencapture` fallback.
   - `NSVisualEffectView` gets washed into low-contrast gray over white web pages under macOS 26 Liquid Glass → the floating dock uses custom-drawn opaque obsidian `ARDockCapsuleView`.
   - `ARMarkupCanvas` and `ARCompareView` MUST override `- (BOOL)mouseDownCanMoveWindow { return NO; }` and `- (BOOL)acceptsFirstMouse: { return YES; }` so dragging strokes/sliders never drags the `movableByWindowBackground` modal window.
   - `ARMarkupCanvas` MUST accept first responder and claim focus on non-text `mouseDown:` so `⌘Z` immediately undoes the canvas stroke just drawn rather than editing the text field.
   - Never freeze `NSColor.CGColor` on persistent `CALayer` borders/backgrounds in Light/Dark adaptive views — wrap them in `ARDynamicBox` (which redraws dynamically on appearance changes).
   - `NSView.tag` is `readonly` on `NSView` (only writable on `NSControl`) — use `view.identifier` (e.g. `@"rightMeta"`) when tagging non-control subviews like `ARPillView`.
   - Never bind `okBtn.keyEquivalent = @"\r"` on modals that also contain a rejection/reason text field (like `VerifyPanel`), and ALWAYS guard `⌘↩` / `⌥↩` / `↩` / `Esc` with `!textView.hasMarkedText` so CJK IME composition never prematurely submits or closes.
   - In `ARActionButton drawRect:`, always clamp left margin (`x >= 8`) and draw labels with `drawInRect:` + `NSLineBreakByTruncatingTail` so long paths never clip icons or overflow edges.
   - In `ARPillView`, wide SF Symbols like `terminal.fill` need `~38pt` total horizontal padding overhead (not `27pt`), or short host names like `Ghostty` truncate to `Ghos...`.

### C. Live TUI Terminal Discovery & Injection (`terminal_bridge.py`)
1. **Crossing root-owned `/usr/bin/login`**:
   - Ghostty, iTerm2, and Terminal.app spawn login shells through root-owned `/usr/bin/login`. `proc_pidinfo` fails with `EPERM` on root PIDs — **always fall back to `sysctl(CTL_KERN, KERN_PROC, KERN_PROC_PID, pid)`** to read `kp_eproc.e_ppid` and walk across `login` to the real terminal emulator process!
2. **Symlinked / Versioned Binaries & Node Wrappers**:
   - Claude Code installs as a versioned binary (`pbi_name = "2.1.353"`, `argv[0] = "claude"`). Inspect `KERN_PROCARGS2` (`list[str]`, never split on spaces!) for all TTY-holding processes (~5–20 per Mac) and match both `argv[0]` and npm `cli.js`/`index.js` markers (`claude-code`, `gemini-cli`, `pi-coding-agent`, `codex`, `opencode`).
3. **Strict Host & TTY Safety**:
   - NEVER misclassify IDE hosts (`Cursor`, `VS Code`, `Windsurf`, `Zed`, `Warp`, `Alacritty`) as `Terminal.app` — only expose `_INJECTABLE_HOSTS = {"tmux", "Ghostty", "WezTerm", "Kitty", "iTerm2", "Terminal"}` as live sessions.
   - When `preferred_tty` (`live-tty:/dev/ttysXXX`) is bound and that tab is closed, **NEVER fall back to another live tab or spawn a rogue `Terminal.app`** — fail cleanly and ask the user to re-select a session.
   - NEVER leak synthetic `live-tty:...` IDs into CLI flags (`--resume`, `--conversation`, `--session-id`).
4. **Two-Stage TUI Submit (Anti-Swallowed Enter)**:
   - Modern raw-mode TUIs (Ink/Bubbletea in Claude Code, Codex, OpenCode) treat `\r` inside a single paste chunk as a literal newline or drop it. Always inject text first (bracketed paste / `input text` / `write text ... without newline`), sleep `~120ms`, then send an explicit discrete `Enter`/`\r` key event.

### D. Speed, Storage & Verification Invariants
1. **Pixel-to-Source (`locate.py`)**:
   - Always reject `$HOME`, `/`, `/tmp`, `/Users`, `/Applications`, `/Library`, `/System` and non-project dirs with >120 top-level entries (`_is_searchable_project`) — scanning `$HOME` hangs `rg` for 1.5s!
   - Use a single multi-pattern `rg --json -F --max-depth 12` walk, allow 2-char CJK tokens (`_CJK_RE`), and deduplicate matches per file before computing specificity.
2. **Before/After Verification (`verify.py` & `Desktop.m`)**:
   - When the user draws markup shapes on the canvas, capture & persist the **clean un-annotated `raw_png`** (`raw_before_path`) alongside the annotated `crop_path`. Comparing against annotated crops causes unchanged screens to report false diffs!
   - When rejecting a fix (`reject_verification`), send **clean `after.png`** (NEVER dimmed green `diff.png`!) as Round 2's image baseline — sending `diff.png` poisons Round 2 with ~99% false diff!
3. **100× Native Performance**:
   - Prefer warm loopback HTTP Keep-Alive (`POST /api/client/rpc`, ~1.5 ms) over cold Python subprocess spawns (~240 ms).
   - Encode PNGs via hardware `CGImageDestination` with `kCGImagePropertyPNGCompressionFilter = 0x08` (`2.8 ms` vs `180 ms` `TIFFRepresentation`).
   - Run `maybe_auto_prune()` on a background daemon thread with `min_orphan_age=300` so in-flight captures are never deleted and startup/send never stall on SQLite `VACUUM`.
   - Use `threading.Lock` + unique temp file + `os.replace` for `prefs.json` and config files.
   - Include `"version"` in `/api/health` so `ensure_server()` auto-restarts stale local `uvicorn` processes after upgrades.
   - Keep `Pillow` forward-compatible: use `img.tobytes()`, never deprecated `img.getdata()`.

---

## 3. Verification & Testing Workflow

> **CRITICAL**: Always isolate tests with `AGENTREVIEW_HOME=$(mktemp -d)` so tests NEVER write to `~/.agentreview` or message the user's live coding agent sessions!
> Avoid running `uv run` concurrently with `.venv` installs (can race on `.dist-info`); use `.venv/bin/python` for parallel commands and `uv run --frozen ruff` sequentially.

```sh
# 1. Lint
uv run --frozen ruff check agentreview tests

# 2. Core-only zero-heavy-deps smoke check (~42 MB venv)
TMP_CORE=$(mktemp -d)
UV_PROJECT_ENVIRONMENT="$TMP_CORE/venv" uv sync --frozen --no-dev --quiet
"$TMP_CORE/venv/bin/python" -c "import importlib.util, agentreview.cli, agentreview.desktop, agentreview.server, agentreview.client, agentreview.locate, agentreview.verify, agentreview.vision_opt, agentreview.live; assert importlib.util.find_spec('playwright') is None"
rm -rf "$TMP_CORE"

# 3. Full Python unit test suite
AGENTREVIEW_HOME=$(mktemp -d) .venv/bin/python -m pytest -q

# 4. Native macOS AppKit compilation + Light & Dark UI smoke tests
.venv/bin/python tests/desktop_native.py
# Capture visual snapshots for UI review:
# AR_TEST_SHOTS=/tmp/ar_light .venv/bin/python tests/desktop_native.py
# AR_TEST_DARK=1 AR_TEST_SHOTS=/tmp/ar_dark .venv/bin/python tests/desktop_native.py

# 5. Browser / T3 end-to-end tests (requires [web] / dev deps)
.venv/bin/python tests/browser.py && .venv/bin/python tests/t3_browser.py

# 6. Rebuild macOS app & Universal2 DMG + strict verification
.venv/bin/python -c "from agentreview import desktop; desktop.build(force=True); desktop.build_dmg(universal=True)"
codesign --verify --deep --strict /Applications/AgentReview.app
hdiutil verify dist/AgentReview-macOS.dmg
```

---

## 4. Release Checklist

1. Bump version consistently in `pyproject.toml`, `uv.lock` (`uv lock`), `agentreview/updater.py`, `agentreview/Client.inc`, `agentreview/desktop.py` (`CFBundleVersion`), and `CHANGELOG.md`.
2. Ensure `install.sh` (`--target`, `--extras`) matches `cli.py` and `README.md` / `README.zh-CN.md`.
3. Run the full verification workflow above (including Light + Dark visual snapshot check for any UI edit).
4. Build Universal2 `dist/AgentReview-macOS.dmg` (`portable=True, universal=True`), verify with `hdiutil verify`, tag `vX.Y.Z`, and publish GitHub Release with the DMG attached.

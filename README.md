<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>Press <code>⌥⇧A</code> anywhere on macOS. Mark up, auto-redact secrets, and route visual feedback straight into your active coding agent.</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>

## Why AgentReview?

| | `⌘⇧4` → `⌘V` | Browser-only toolbars (Agentation / Stagewise) | **AgentReview** |
| :--- | :--- | :--- | :--- |
| **Works in any app** (logged-in Chrome/Brave, Figma, Keynote, PDF, Xcode, native apps) | Screenshot only | Local dev web apps only | **Yes — OS-level macOS Accessibility + AVFoundation** |
| **Structured AI context** (element breadcrumbs, pixel size `pt @2x`, Light/Dark, `#HEX`, OCR) | Manual typing | DOM only | **Automatic on every capture** |
| **Pixel → Source Code & Verification** | None | Browser DOM only | **`<25 ms` local `file:line` source locator + automatic Before/After slider & Diff Heatmap verification loop** |
| **Multimodal Token Efficiency** | Full Retina (~2,100+ tok/img) | Heavy JSON + raw images | **60%–77% fewer vision tokens (28px/512px grid-aligned) + video keyframe dedup + compact feedback JSON** |
| **Secret protection** (`sk-`, `ghp_`, JWT, DB URLs, private keys) | Easy to leak | Manual | **Vision auto-redact mosaic + automatic text `[REDACTED]`** |
| **Delivery & footprint** | 1 image per paste | Dev script or heavy IDE | **1–2 ms warm RPC · ~600 KB native Objective-C AppKit · routes straight into T3 / Codex / Claude / Antigravity / Pi / MCP** |

<a id="install"></a>

## Quick Install

### Option 1: One-line terminal install (macOS & Linux, recommended)

Automatically installs `uv` (and Python 3.11+ if needed), sets up `agentreview` globally in `~/.local/bin`, registers the shared Skill, builds & launches `/Applications/AgentReview.app` on macOS, and runs `agentreview doctor`:

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh
```

To also configure a specific MCP client (`claude`, `codex`, `cursor`, `gemini`, `windsurf`, `opencode`, or `auto`):

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --target claude
```

### Option 2: `uv tool install`

```sh
uv tool install git+https://github.com/vllbc/AgentReview.git
agentreview install --target skill
agentreview desktop   # macOS menu bar client (requires Xcode CLT)
agentreview doctor    # verify environment & permissions
```

### Option 3: Install with one message in your coding agent

Paste this message into Claude Code, Codex, Cursor, or T3 Code. It will follow [INSTALL.md](INSTALL.md) and verify the installation.

```text
Install AgentReview from https://github.com/vllbc/AgentReview for this coding agent. Follow INSTALL.md at the repository root and run agentreview doctor to verify it.
```

> **macOS-first desktop app** (CLI & MCP also work on Linux). Grant **Screen Recording** and **Accessibility** permissions for `AgentReview` in *System Settings → Privacy & Security* (the main window shows a 1-click prompt until both are enabled), then press **Option+Shift+A** anywhere. Run `agentreview setup-signing` once (or click **Enable Signing** in Settings) so future updates never reset permissions. If you download the standalone `.dmg` from Releases without notarization, run `xattr -cr /Applications/AgentReview.app` once (or prefer `install.sh` above). Optional extras: `brew install ffmpeg` (MP4 region recordings & keyframes) and `brew install --cask libreoffice` (PPTX/DOCX rendering).

### Update & Clean Uninstall

- **In-app or CLI update**: Click **Check Updates → Update Now** in General Settings, or run `agentreview update`.
- **Clean uninstall**: Surgically removes only `agentreview` entries from Claude Code / Codex / Cursor / Gemini / Windsurf / OpenCode configs, plus the app bundle and CLI symlink (preserving `~/.agentreview` unless `--purge` is passed):

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --uninstall
```

<details>
<summary>Manual install from a local checkout</summary>

With [uv](https://docs.astral.sh/uv/), run these commands from the project root.

```sh
uv sync --frozen --no-dev
uv run --frozen --no-dev agentreview install --target skill
uv run --frozen --no-dev agentreview desktop
```

See the [installation guide](INSTALL.md) for single-client setup and additional formats.

</details>

<a id="first-review"></a>

## macOS desktop annotations

Press **Option+Shift+A** in any app (or click the floating toolbar) to capture, mark up, and send visual feedback straight into your active coding agent conversation.

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="760" alt="AgentReview macOS workflow: press ⌥⇧A, hover-snap element, draw arrow, auto-redact API key, and route straight to your coding agent"></a>
</p>

<p align="center">
  <img src="docs/compose.png" width="49%" alt="macOS annotation composer with arrow, step pin, inline text label, and security mosaic redaction">
  <img src="docs/client.png" width="49%" alt="Native macOS client with multi-agent routing">
</p>

- **Precision selection & `<25 ms` Pixel-to-Source Locator**: Hover to highlight native or web UI elements via macOS Accessibility (press **Tab / ↑** or scroll to expand to parent containers, **Space** to snap the whole window, or drag to select any region). Transient dropdowns and hover states are frozen before the overlay activates, with a live **6× pixel magnifier loupe**, **`#HEX` color picker** (press **C**), logical pixel dimensions (`pt @2x`), and an instant **`<25 ms` local source code locator** (`⚡ path:line · 94%`) that attaches exact file/line + snippet directly so the AI skips 3–5 blind `grep` turns.
- **Smart Multimodal Token Saver (`-60%` to `-77%` Vision Tokens)**: Automatically downscales Retina captures onto Claude's `28×28` patch grid (`Eco 756px` / `Balanced 1008px` / `Original` in Settings), deduplicates redundant recording keyframes, strips bloat from desktop feedback JSON, and tracks cumulative saved tokens live (`⚡ Saved X.XK Tokens`).
- **Before / After Visual Verification Loop (`ARCompareView`)**: Once your agent finishes a fix (`review_desktop_done`), AgentReview pops a 1-click **Verify** trigger — recapture the exact screen rect, drag the native **Before / After split slider**, toggle the **Pixel Diff Heatmap** (`changed %` + local SSIM), then **Accept** or **Reject & Fix** to send the Diff image straight back to your agent.
- **Pro visual markup, `⌘⇧C` image copy & full-chain secret redaction**: Draw **arrows**, **highlight boxes**, **numbered step pins (`① ② ③`)**, **freehand strokes**, **inline text labels (`T`)**, or **irreversible security mosaic redactions** (`⌘1`–`⌘7`). Click **Copy Annotated Image (`⌘⇧C`)** anytime to paste directly into Slack, Linear, Cursor, or ChatGPT. On-device Vision scans for leaked API keys, JWTs, DB URLs, and private keys for **1-click Auto-Redact**, while text/OCR redaction masks secrets to `[REDACTED]` automatically.
- **1-second receiver switching, live TUI direct delivery & 1-click MCP setup**: Automatically discovers local **T3 Code, Codex, Claude Code, Antigravity, Pi, Gemini, Cursor, Windsurf, and OpenCode**. Delivers feedback straight into running **Claude Code / Codex / OpenCode / Gemini / Pi TUIs** across **Ghostty (1.3+), tmux, WezTerm, Kitty, iTerm2, and Terminal.app** using exact `(agent, cwd, tty)` matching and two-stage TUI submission (no duplicate windows). Switch target chats right inside the Compose modal (`● T3 ⌄`) or Menu Bar without losing your capture, pin favorite chats, navigate with **Raycast-style keyboard shortcuts (`⌘F`, `↑`/`↓`, `↩`, `Esc`)**, and toggle **1-click MCP integrations for 6 hosts** directly in Settings.
- **Native speed (~1.5 ms RPC), History & auto-cleanup**: Pure Objective-C AppKit (~600 KB DMG) talking over warm loopback HTTP Keep-Alive (~1.5 ms clicks vs 240 ms cold spawns) with hardware `ImageIO` thumbnails, searchable **History** (view all crops/recordings, **1-click Resend** to another agent, or delete single items), configurable **auto-cleanup retention** (`7/14/30/90d/Never` + `agentreview prune`), bilingual **EN / 中文** Light & Dark UI, persistent local signing (`agentreview setup-signing`), and in-app auto-updates (`agentreview update`).
- **Region recording (`Option+Shift+R`) & crash-safe queue**: Live red recording frame with 10-second countdown warning, **in-modal video playback preview**, even-dimension H.264 MP4 + evenly spaced keyframes, `0600` queue persistence, and Queue Manager with inline receiver switching.

**Receive a batch in an open conversation** on macOS or Linux. Ask the agent in that chat to run `agentreview listen --name MyProject --wait 120` or call `review_listen(name="MyProject")`. While it waits, select **MyProject** in the Mac sidebar, click **Set Receiver** and send a batch. The tool returns instructions in the calling chat. Pass its returned `receiver` on subsequent calls (`--receiver` in the CLI) to reuse the selection. Each wait accepts one batch for up to 300 seconds. Online targets are temporary. An expired listener never reroutes feedback elsewhere.

1. Run `agentreview desktop` (or double-click `Start AgentReview.command`) and choose **Open AgentReview…** in the menu bar. Pick an agent in the sidebar, click **Connect MCP** if needed, search by title, project, branch or ID, and double-click (or click **Set Receiver**) to bind.
2. Press **Option+Shift+A** (customizable) to pick an element or drag a region, or **Option+Shift+R** to record. Mark up or auto-redact secrets, then send immediately, queue, or click **Copy MD**.
3. Check the selected chat or terminal for the result. Screen Recording enables capture and Accessibility enables element lookup. For clipboard annotations use **Control+Shift+Command+4**, then **Annotate from Clipboard**.

## Document review (PPTX, DOCX, PDF, HTML & images)

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="720" alt="Select a bar on a PowerPoint slide and change its color"></a>
</p>

[Watch the 20-second demo](docs/agentreview.mp4) · [Installation guide](INSTALL.md) · [Sample files](examples)

The video shows a real PowerPoint selection and refresh. A deterministic script uses the matched shape ID and index to edit a copy. In normal use your coding agent performs the edit.

### Change one bar in a slide

1. **Open the sample.** With LibreOffice installed, send this prompt to your coding agent.

   ```text
   Open examples/demo-v1.pptx from the AgentReview checkout in AgentReview. After I submit my notes, edit a copy, send the revision back to the same review and link the edited PPTX in chat.
   ```

2. **Point and comment.** Open the returned link or T3 preview. On slide 1, hover over the green middle bar and click when it highlights. Type “Make this bar orange. Keep its height and position.” Click **添加** (Add). Drag to select a region instead. You can collect notes across slides before sending.
3. **Send.** Click **发给 AI 修改** to notify a connected T3 thread. If you see **提交意见** (Submit), click it to make the notes available to your agent. If it has stopped waiting, click **复制给 AI** (Copy for AI) and paste the message into the original chat.
4. **Check the result.** The viewer refreshes when the agent returns the revised file. Only the middle bar should change. Continue annotating the new slide or open the editable PPTX from the chat.

For a walkthrough, choose **录制** (Record), point or draw, then click **完成录制** (Finish). Review the clip, add a note, and click **加入待发列表** (Add to queue) before sending.

The Antigravity tab shows T3 main threads across detected projects (including settled threads) followed by the 60 most recent standalone `agy` conversations. T3 rows route back to the original T3 thread. Other local sources include Codex (with git branch and timestamps), Claude Code, Pi, and Gemini CLI session metadata. Run `agentreview agents` to inspect detected tools or `agentreview agents --sessions codex` to list local conversations. To build a local `.dmg` bundle on macOS, run `agentreview build-dmg`.

## Live web apps (experimental)

Ask your agent to open a trusted HTTP(S) app with AgentReview, or run `agentreview web --detach http://localhost:3000`. A separate Chrome window opens with a temporary session. Sign in there and navigate normally.

- Click **批注** or press Alt+A to select an element (press **Tab / ↑ / ↓** to walk parent/child elements) or drag a region. Click **⏸ 动画** to freeze CSS animations, Web Animations, and `<video>` elements mid-transition. Add a note with **添加**. Esc cancels. **↔** moves the toolbar.
- **录制** and **停止** capture a short silent walkthrough (FFmpeg required, low frame rate, up to 60 seconds). **撤回** removes the last draft.
- **发给 AI** notifies the original T3 thread. Otherwise use **提交意见** and click **复制给 AI** to copy a structured Markdown report (selector, React component, styles, console errors, and failed requests). Use `--local` to disable thread binding.

MCP clients use `review_web_open(url)`, `review_get_feedback` and `review_web_done(id,batch)`. After verifying code changes, CLI clients run `agentreview web-done ID BATCH`. Live updates depend on the target dev server. AgentReview does not deploy code.

Only the original tab and origin are instrumented. Cross-origin frame contents and individual canvas objects cannot be picked. Captures include visible page content and paths. Form fields are masked but sensitive information elsewhere may remain visible. Use only on trusted sites and avoid sensitive screens. Close the window to end the session.

## What the agent sees

Click a highlighted object, drag across several, or record a walkthrough with a pointer. Submitted notes include a crop, page context and candidate source objects. Check the crop for ambiguous matches. AgentReview supplies the context. Your agent edits a separate file.

| Input | Context | Local dependency |
| --- | --- | --- |
| PowerPoint | Shape ID, group path, chart series and table previews | LibreOffice |
| Word | Rendered text, paragraph or table hints for DOCX | LibreOffice |
| PDF | Text blocks | Included |
| Static HTML | DOM selectors and text, scripts disabled | Chrome or Playwright Chromium |
| PNG, JPEG, WebP | Crop and page image | Included |

The native macOS desktop app is fully bilingual (**English / 简体中文**); the optional document web viewer is currently in Chinese. Font substitution, grouped or rotated shapes, repeated text and rasterized charts can affect matching. A chart is selectable as an object, individual data points may require interpretation.

## Choose your default agent

AgentReview is not tied to T3 Code. Bind your preferred agent once with `agentreview init` (interactive CLI or `--agent` flags), or switch anytime from the macOS menu bar **AR → 打开 AgentReview…**:

```sh
agentreview init                                           # interactive picker
agentreview init --agent claude --project /path/to/project # bind Claude Code
agentreview init --agent codex --project /path/to/project  # bind Codex CLI
agentreview init --agent gemini --project /path/to/project # bind Gemini CLI
agentreview init --agent auto                              # T3 thread if present, else copy
agentreview init --show                                    # inspect current binding
```

- **T3 Code** can target the original thread or a selected project thread.
- **Codex** tries to queue into the selected thread. **Claude Code, Pi and Antigravity CLI** resume the chosen conversation in a terminal. Gemini CLI accepts an explicit session ID. Pi sessions started by AgentReview can receive follow-ups in process. For Codex, Gemini and Antigravity with only a folder selected, choose an explicit conversation or online receiver after the first batch.
- **Manual (`manual`)** copies a ready-to-paste prompt for any local agent.
- Each review remembers the agent bound when it was created, so changing the default later never reroutes an older review.

## One protocol, flexible delivery

- **T3 Code** uses `agentreview present FILE` in the originating shell. A valid thread binding lets the viewer notify that conversation. Never guess a thread ID.
- **Claude Code, Codex, Cursor and Gemini CLI** have installer targets (`agentreview install --dry-run`) with Cursor using MCP or manual copy. For other local stdio MCP hosts, use the printed command and args.
- **Manual / unlinked sessions** show the URL before waiting. If the agent stops waiting, click **复制给 AI** after submission and paste into the conversation. No background access to another host's chat is required.

| MCP | CLI |
| --- | --- |
| `review_listen` | `agentreview listen --name LABEL --wait 120` |
| `review_present` | `agentreview present FILE` |
| `review_open` (always unbound) | `agentreview open FILE` |
| `review_get_feedback` | `agentreview feedback ID --wait 45` |
| `review_crop` | — |
| `review_submit_revision` | `agentreview revision ID VERSION NEW_FILE --batch BATCH` |
| `review_desktop_done` | `agentreview desktop-done ID BATCH` |
| `review_web_open` / `review_web_done` | `agentreview web --detach URL` / `agentreview web-done ID BATCH` |

Only edit submitted items. Use the returned editable_path as a read-only snapshot. Save to a new path, then submit with the same ID, version and batch. Old batches are rejected. The viewer reloads the result.

## Privacy and operation

Use trusted documents on a private computer. The unauthenticated viewer listens on 127.0.0.1:7823. Never expose it publicly. Local processes can access reviews. Files, recordings and snapshots persist under ~/.agentreview until removed. Set AGENTREVIEW_HOME to an absolute directory and AGENTREVIEW_PORT consistently across processes. For manual lifecycle management run `agentreview serve` in the foreground before opening a file. Restart any older service after upgrading.

AgentReview requires no model key. Your agent may send document data to its provider. Optional browser speech recognition may use an online service. Leave it off for sensitive material. HTML is a static snapshot. Do not treat the renderer as a security boundary.

## Development

Run `uv sync --frozen`, then `uv run python -m pytest -q`, `uv run python tests/browser.py`, `uv run python tests/t3_browser.py` and `uv build`. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md) for contributor workflows and release notes.

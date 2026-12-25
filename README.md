<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>Press <code>⌥⇧A</code> on macOS to point at a change. Send the screenshot and your notes to a coding conversation, then check the result in the app you use.</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="840" alt="Capture, redact, send and verify a change"></a>
</p>

## Where to start

| Goal | First step |
| --- | --- |
| Comment on an open window | Choose a conversation from the menu bar and press `⌥⇧A` in the target window. Copy-only mode works too. |
| Review an agent’s deliverable | Ask in the original conversation, “Open this file for review with AgentReview.” |
| Return to a review | Open the agent’s `resume_url` (`agentreview://resume/ID`) or run `agentreview resume ID`. |

Both workflows share the macOS floating bar. Files open in system apps and URLs in your default browser. T3 Code is optional.

<a id="install"></a>

## Install

**Standalone app for macOS 13 and later.** Look for a standalone DMG explicitly marked as Apple-notarized on [Releases](https://github.com/vllbc/AgentReview/releases). Drag AgentReview into Applications and open it. The offline core includes Python and uses macOS PDFKit for PDFs. Full Word and PowerPoint rendering still needs LibreOffice. Installing optional extensions requires uv and keeps previously installed extensions in your user profile.

Start with the practice button in the menu bar app. For the CLI, use the helper inside the app. If no notarized standalone release is available, use the source installation below.

```sh
AR=/Applications/AgentReview.app/Contents/Helpers/agentreview
"$AR" --version
"$AR" doctor --fix
```

**Install from source**

Give your coding agent this prompt to follow [INSTALL.md](INSTALL.md), or run the terminal command below.

```text
Install AgentReview from https://github.com/vllbc/AgentReview for this coding agent. Follow INSTALL.md at the repository root and run agentreview doctor to verify it.
```

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh
```

The installer sets up `~/.local/bin/agentreview` and the shared Skill, installs and starts the menu bar app, then runs `agentreview doctor`. Local builds need Xcode Command Line Tools (`xcode-select --install`). If your shell cannot find the command, check that `~/.local/bin` is on `PATH`.

The default tracks `main`. To pin [v0.9.0](https://github.com/vllbc/AgentReview/releases/tag/v0.9.0), use this command instead.

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/v0.9.0/install.sh | sh -s -- --ref v0.9.0
```

Combine installer flags by replacing the first command’s `| sh` with `| sh -s -- --target claude --extras docs`, for example. Supported `--target` values: `skill` (default), `claude`, `codex`, `cursor`, `gemini`, `windsurf`, `opencode`, and `auto`. Use `--cli-only` to skip the desktop app. On an existing install, preview integration changes with `agentreview install --dry-run`.

**First launch.** Opening a file and copying text require no Screen Recording access. Grant it when capturing screenshots or video. Optional Accessibility access helps identify controls and windows. For local builds, set up persistent signing and restart before granting permissions. If an enabled permission still fails after restart, use **Fix** beside that permission in General and grant it again.

<details>
<summary>Install with uv or from a local checkout</summary>

```sh
uv tool install git+https://github.com/vllbc/AgentReview.git
agentreview install --target skill
agentreview desktop
agentreview doctor
```

For a fresh checkout, run these commands at the repository root. Preserve installed extras in existing environments and add more with `agentreview install-extras docs` or `agentreview install-extras web`.

```sh
uv sync --frozen --no-dev
.venv/bin/agentreview install --target skill
.venv/bin/agentreview desktop
.venv/bin/agentreview doctor
```

</details>

<a id="first-review"></a>

## Your first review

### Comment on an open window

1. Open AgentReview from the menu bar and select a project and conversation. Choose **Start practice** to select an area, write a note and preview it on a sample without granting permissions or sending anything.
2. Press `⌥⇧A` in the target window. Click the blue highlight or drag a custom rectangle. Use `Tab` for the parent and `⇧Tab` to step back. Scroll to another page, press `F` to freeze moving content or `Esc` to exit.
3. Type your request in the bubble. Press `Return` to queue and continue, `⌘E` to draw or redact, or `⌘Return` to send. Check the recipient, queued items for that conversation and attached context before sending.
4. To show a sequence, press `⌥⇧R` to record a region. Trim, mute or mask fixed areas and watch the exported clip before sending.

<p align="center">
  <img src="docs/compose.png" width="49%" alt="Screenshot markup and redaction">
  <img src="docs/client.png" width="49%" alt="Native macOS client with authentic coding-agent icons and live terminal TUI discovery">
</p>

### Ask an agent to open a deliverable

In a conversation with access to this checkout, ask the agent to open the [sample slides](examples/demo-v1.pptx) for review with AgentReview. It can run this command from the repository root.

```sh
agentreview present examples/demo-v1.pptx
```

Select the middle bar and type “Make this bar orange.” Check the filename and recipient on the floating bar, then press `⌘Return`. When the agent returns a revision, choose **File → Open latest delivery**. Try the [sample paper](examples/sample-paper.pdf) for a multi-page review.

- `present` prefers a verified calling conversation. Add `--use-default` to select the saved receiver explicitly. If no reliable link exists, follow the wait prompt or copy the feedback manually.
- `agentreview open FILE` starts an unbound review. Office documents open in an available local app, with Quick Look as a fallback when no Office app is installed.
- To return later, ask the agent to share the returned `resume_url`. Clients that support `agentreview://` restore the original local review and binding. If the link isn’t clickable, run `agentreview resume ID` with the original review ID.

## Verify changes and choose where to save them

**Check the result.** For multiple comments, open the pending review from the floating bar or choose **Review all** in History. Recordings and items with uncertain or missing matches start unchecked. Inspect the page pair or open the updated file, then use **Approve selected** for the items you have verified.

- Compare full document pages side by side and navigate each side independently. When page matching is uncertain, open the latest file and confirm manually without reselecting a region. Choose **Later** and return via **File → Resume review**.
- For desktop feedback, recapture the same area and inspect pixel changes with the slider or heatmap. You decide whether the fix works. Explain what remains when requesting changes. The next round uses a clean screenshot to keep heatmap colors out of the comparison.

**Choose the destination.** The default keeps the original. Save pending edits in your editor and check the target path in the floating bar’s **File** menu.

| Option | Effect |
| --- | --- |
| Apply this revision | Write this revision to the confirmed local file. |
| Replace on future revisions | Write future submissions back to that file. Replacement stops if the file has been changed independently. |
| Undo last replacement | Attempt to restore the previous contents and turn off automatic replacement. Clearing review history removes the corresponding recovery copy. |

If an older review has no registered original, select a file that matches the saved snapshot when prompted. Replacement and undo cover one deliverable. Keep project source history in version control or backups.

## Conversations and delivery status

Choose a default receiver in the menu bar or with `agentreview init`. AgentReview discovers local sessions across T3 Code, Claude Code, Codex, OpenCode, Gemini CLI, Pi, and Antigravity—including live TUI tabs in Ghostty, tmux, WezTerm, Kitty, iTerm2, and Terminal.app—and works with any other client via copy-only mode or MCP. Existing reviews keep their original binding. GUI and CLI entries in the same project can appear together when their identities match. Names alone are insufficient. Hover to check the available delivery route.

- A sent or queued request has reached the transport. A receipt (`received`) means the agent read the specified batch, claimed it or reported progress. Review the actual changes before approving.
- For a failed delivery, retry the original conversation or choose a new receiver in History. For `uncertain`, check the original conversation for the batch first to avoid duplicate messages.
- Agents can acknowledge a specific batch with `agentreview feedback ID --batch BATCH` or `review_get_feedback(id, batch=BATCH)`. Stale batches are rejected. Reads without a batch stay read-only.
- If a bound terminal tab closes, select a receiver again. Use `agentreview listen --name MyProject --wait 120` for temporary reception or copy the request to any agent.

### Agent integration

| MCP | CLI |
| --- | --- |
| `review_listen` | `agentreview listen --name LABEL --wait 120` |
| `review_present` | `agentreview present FILE` |
| `review_open` (always unbound) | `agentreview open FILE` |
| — | `agentreview resume ID` |
| `review_get_feedback` | `agentreview feedback ID --batch BATCH` / `--wait 45` |
| `review_crop` | — |
| `review_progress` | `agentreview progress ID BATCH COMMENT_ID STATE --message TEXT` |
| `review_claim` / `review_renew` / `review_handback` / `review_activity` | `agentreview claim` / `renew` / `handback` / `activity` |
| `review_submit_revision` | `agentreview revision ID VERSION NEW_FILE --batch BATCH` |
| `review_desktop_done` | `agentreview desktop-done ID BATCH` |
| `review_web_open` / `review_web_done` | `agentreview web --detach URL` / `agentreview web-done ID BATCH` |

Work only on submitted comments. Treat `editable_path` as a read-only snapshot. Edit authorized sources in place, build a single temporary deliverable and submit it with the returned review ID, version and batch. Avoid duplicating the project. Use `--overwrite` only with explicit permission to replace the previous submitted file. See the [Skill guide](skills/agentreview/SKILL.md).

## Optional components

The core has six direct dependencies. Viewing a local file in its system app requires no document converter.

| Need | Install |
| --- | --- |
| PDF rendering and text extraction (source installs; standalone includes PDFKit), PPTX structure | `agentreview install-extras docs` |
| Full-page PPTX / DOCX rendering | Add LibreOffice to docs (`brew install --cask libreoffice`) |
| HTML snapshots, live DOM and React hints | `agentreview install-extras web` plus Chrome or Playwright Chromium |
| MP4 encoding, recording edits and keyframes | Install FFmpeg (`brew install ffmpeg`) |

The first command uses your default browser and the floating bar. The second explicitly selects the experimental Playwright overlay viewer. In experimental web mode, add `--diagnostics` only when you want to include redacted console errors and failed request paths.

```sh
agentreview web --detach http://localhost:3000
agentreview web --viewer web --detach http://localhost:3000
```

## Privacy and cleanup

- Preview images, text and location hints before sending. Reduce context or copy just the marked image. Detection can miss secrets. Video masks stay at fixed positions as content moves. Your agent may forward data to its model provider.
- Open only trusted files and keep `127.0.0.1:7823` private. The local service accepts only requests signed by this installation.
- History defaults to `~/.agentreview` with 30-day retention. Automatic cleanup skips active tasks and pending verification. Preview with `agentreview prune --dry-run`. The unsent queue and optional drafts live separately in `~/Library/Application Support/AgentReview`. Local deletion cannot recall messages or clipboard copies.

## Update and uninstall

Check with `agentreview update --check`. Apply updates with `agentreview update` for source or uv tool installs; for the standalone app, replace it with a verified release from [Releases](https://github.com/vllbc/AgentReview/releases). For script installs, uninstall with the command below. Review data is kept by default.

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --uninstall
```

Append `--purge` only if you intend to delete local review data. For uv tool installs, remove integrations with `agentreview uninstall`, then run `uv tool uninstall agentreview-local`. For the standalone app, quit AgentReview and run `/Applications/AgentReview.app/Contents/Helpers/agentreview uninstall` (or move `AgentReview.app` to Trash if no integrations were installed).

## Development

Run in a dedicated development checkout. Native UI tests require macOS.

```sh
export AGENTREVIEW_HOME="$(mktemp -d)" AGENTREVIEW_CONFIG_HOME="$(mktemp -d)"
unset T3CODE_THREAD_ID
uv sync --frozen --extra docs --extra web
.venv/bin/python -m pytest -q
.venv/bin/python tests/desktop_native.py  # macOS
uv build
```

[Selection tests and limitations (Chinese)](docs/selection.zh-CN.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

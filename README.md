# AgentReview

**Point at the slide. Tell your coding agent what to change. See the new file in place.**

[![Clicking a PowerPoint bar and changing its color](docs/preview.gif)](docs/agentreview.mp4)

[Watch the 20-second demo with sound](docs/agentreview.mp4) · [Installation guide](INSTALL.md) · [Sample documents](examples) · [MIT](LICENSE)

The video shows a real PowerPoint selection and refresh. A deterministic script uses the matched shape ID and index to edit a copy. In normal use your coding agent performs the edit.

## Install with one message · 一句话安装

Paste one of these messages into your local coding agent. It will download AgentReview and verify the installation.

复制下面任意一条消息发给你的编程助手，无需手动下载或解压。私有测试期间，请先在运行助手的电脑上登录有仓库访问权限的 GitHub 账号。

```text
帮我安装 https://github.com/vllbc/AgentReview ，按仓库根目录的 INSTALL.md 配置当前助手，并打开示例 PDF 验证。
```

```text
Install AgentReview from https://github.com/vllbc/AgentReview for this coding agent. Follow INSTALL.md at the repository root and open the sample PDF to verify it.
```

**For coding agents** — On an install request, follow [INSTALL.md](INSTALL.md) from the linked repository. If you only see this README, clone the repository into a persistent user directory and read the file there. Keep the checkout after installation.

Once installed, try **“Open my slides in AgentReview”**. The viewer starts on demand. You may need to reload your agent’s tools once.

<details>
<summary>Manual install from a local checkout</summary>

With [uv](https://docs.astral.sh/uv/), run these commands from the project root.

```sh
uv run --frozen --no-dev agentreview install
uv run --frozen --no-dev agentreview open examples/sample-paper.pdf
```

Open the returned link. See the [installation guide](INSTALL.md) for single-client setup and additional formats.

</details>

## What the agent sees

Click a highlighted object, drag across several, or record a walkthrough with a pointer. Submitted notes include a crop, page context and candidate source objects. Check the crop for ambiguous matches. AgentReview supplies the context. Your agent edits a separate file.

| Input | Context | Local dependency |
| --- | --- | --- |
| PowerPoint | Shape ID, group path, chart series and table previews | LibreOffice |
| Word | Rendered text, paragraph or table hints for DOCX | LibreOffice |
| PDF | Text blocks | Included |
| Static HTML | DOM selectors and text, scripts disabled | Chrome or Playwright Chromium |
| PNG, JPEG, WebP | Crop and page image | Included |

The viewer is in Chinese. Font substitution, grouped or rotated shapes, repeated text and rasterized charts can affect matching. A chart is selectable as an object, individual data points may require interpretation.

## One protocol, two delivery modes

- **T3 Code** uses `agentreview present FILE` in the originating shell. A valid thread binding lets the viewer notify that conversation. Never guess a thread ID.
- **Claude Code, Codex, Cursor and Gemini CLI** have installer targets. The default detects local config directories. Preview with `agentreview install --dry-run`. For other local stdio MCP hosts, use the printed command and args. CLI-only agents can use the same operations.
- **Outside T3**, show the URL before waiting. If the agent stops waiting, click **复制给 AI** after submission and paste into the conversation. No background access to another host's chat is required.

| MCP | CLI |
| --- | --- |
| review_present | agentreview present FILE |
| review_open (always unbound) | agentreview open FILE |
| review_get_feedback | agentreview feedback ID --wait 45 |
| review_submit_revision | agentreview revision ID VERSION NEW_FILE --batch BATCH |

Only edit submitted items. Use the returned editable_path as a read-only snapshot. Save to a new path, then submit with the same ID, version and batch. Old batches are rejected. The viewer reloads the result.

## Privacy and operation

Use trusted documents on a private computer. The unauthenticated viewer listens on 127.0.0.1:7823. Never expose it publicly. Local processes can access reviews. Files, recordings and snapshots persist under ~/.agentreview until removed. Set AGENTREVIEW_HOME to an absolute directory and AGENTREVIEW_PORT consistently across processes. For manual lifecycle management run `agentreview serve` in the foreground before opening a file. Restart any older service after upgrading.

AgentReview requires no model key. Your agent may send document data to its provider. Optional browser speech recognition may use an online service. Leave it off for sensitive material. HTML is a static snapshot. Do not treat the renderer as a security boundary.

## Development

Run `uv sync --frozen`, then `uv run python -m pytest -q`, `uv run python tests/browser.py`, `uv run python tests/t3_browser.py` and `uv build`. Browser tests require Chrome and LibreOffice. The T3 test uses a fake message transport and edits a real PPTX copy. Client config tests use a temporary home. Native client behavior depends on tool permissions and timeout settings.

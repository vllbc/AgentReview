# AgentReview

**Point at the slide. Tell your coding agent what to change. See the new file in place.**

[![Clicking a PowerPoint bar and changing its color](docs/preview.gif)](docs/agentreview.mp4)

[Watch the 20-second demo with sound](docs/agentreview.mp4) · [First review · 使用教程](#first-review) · [Installation guide](INSTALL.md) · [Sample documents](examples) · [MIT](LICENSE)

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

<a id="first-review"></a>

## Your first review · 使用教程

### 中文 · 试着改一根柱子的颜色

**1. 让助手打开文件。** 安装后，在原对话里发送下面这句话。示例 [demo-v1.pptx](examples/demo-v1.pptx) 需要 LibreOffice。如果还没安装，可以先用 [示例 PDF](examples/sample-paper.pdf) 圈选一段文字试试。

```text
用 AgentReview 打开安装目录里的 examples/demo-v1.pptx。等我提交批注后，按意见修改副本，把新版送回同一个审阅页面，并在对话里给我改好的 PPT 文件链接。
```

**2. 点选或框选。** 打开助手返回的链接，或直接看 T3 右侧预览。第 1 页有五根柱子，把鼠标移到中间的绿色柱子上，等边框亮起后单击。输入「把这根柱子改成橙色，保持高度和位置不变」，点 **添加**，或按 `⌘ Enter` / `Ctrl Enter`。

想一次选中多处，按住鼠标直接拖出矩形即可。点 **添加** 只会保存草稿，可以继续翻页批注，或在 **待发给 AI** 列表里删除选错的条目。

**3. 提交给助手。** 根据右上角显示的按钮操作。

| 看到的按钮 | 怎么做 |
| --- | --- |
| **发给 AI 修改** | 点击后，AgentReview 会通知已绑定的 T3 原对话。若显示 **重试发送**，先检查原对话，确认没收到再重试。 |
| **提交意见** | 点击后，正在等待的助手可以读取批注。如果助手已经结束等待，点 **复制给 AI**，把复制的消息粘贴到原对话并发送。 |

**4. 查看结果。** 助手回传后，原页面自动刷新。检查第 1 页中间的柱子是否变成橙色，另外四根是否保持原样。需要再改，直接在新稿上继续圈选。要使用可编辑的 PPT，请打开助手在对话里返回的文件链接。

**想边演示边提意见？** 点 **录制**，翻页、滚动或圈画，再点 **完成录制**。回放并填写说明，点 **加入待发列表**，然后按第 3 步提交。可选的 **语音解说** 使用浏览器语音识别，敏感内容建议改用文字。

### English · Change one bar in a slide

1. **Open the sample.** With LibreOffice installed, send this prompt to your coding agent.

   ```text
   Open examples/demo-v1.pptx from the AgentReview checkout in AgentReview. After I submit my notes, edit a copy, send the revision back to the same review and link the edited PPTX in chat.
   ```

2. **Point and comment.** Open the returned link or T3 preview. On slide 1, hover over the green middle bar and click when it highlights. Type “Make this bar orange. Keep its height and position.” Click **添加** (Add). Drag to select a region instead. You can collect notes across slides before sending.
3. **Send.** Click **发给 AI 修改** to notify a connected T3 thread. If you see **提交意见** (Submit), click it to make the notes available to your agent. If it has stopped waiting, click **复制给 AI** (Copy for AI) and paste the message into the original chat.
4. **Check the result.** The viewer refreshes when the agent returns the revised file. Only the middle bar should change. Continue annotating the new slide or open the editable PPTX from the chat.

For a walkthrough, choose **录制** (Record), point or draw, then click **完成录制** (Finish). Review the clip, add a note, and click **加入待发列表** (Add to queue) before sending.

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

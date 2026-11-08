<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>在文档上点选想改的地方，告诉 AI 怎么改，在原页面查看新稿。</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

<a id="install"></a>

## 一句话安装

复制下面这条消息发给你的本地编程助手。私有测试期间，运行助手的电脑需要有仓库访问权限。

```text
帮我安装 https://github.com/vllbc/AgentReview ，按仓库根目录的 INSTALL.md 配置当前助手，并打开示例 PDF 验证。
```

助手会按[安装指南](INSTALL.md)配置工具。首次打开文件时，审阅服务会自动启动。安装后如果找不到工具，请重新加载助手的工具列表。

<details>
<summary>从本地仓库手动安装</summary>

在项目根目录使用 [uv](https://docs.astral.sh/uv/) 执行以下命令，再打开返回的链接。

```sh
uv run --frozen --no-dev agentreview install
uv run --frozen --no-dev agentreview open examples/sample-paper.pdf
```

</details>

<a id="first-review"></a>

## 使用教程

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="720" alt="Select a bar on a PowerPoint slide and change its color"></a>
</p>

[观看 20 秒有声演示](docs/agentreview.mp4) · [示例文件](examples)

视频展示真实的 PowerPoint 选区和页面刷新。演示使用脚本按图形编号和索引修改副本，日常使用时由你的编程助手完成修改。

### 试着改一根柱子的颜色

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

## Mac 桌面批注（原型）

在希望接收反馈的 T3 会话里让 AI 执行 `agentreview desktop`。首次运行需要 Apple 命令行开发工具。菜单栏出现 **AR** 后，在预览、PowerPoint 或其他应用中按 **⌥⇧A**，拖出矩形，检查截图和文件线索，写下意见再发送。Esc 或右键取消。只框选鼠标所在的屏幕。每次发送生成一条独立反馈，修改结果在对话里交付。

- 首次框选需在系统设置的隐私与安全性中允许屏幕录制，退出 AR 后重新启动。也可以按 **⇧⌃⌘4** 把选区截图存到剪贴板，再选 **AR → 从剪贴板批注**，此时请在意见里说明文件。
- **AR → 授权文件定位** 可选。辅助功能权限允许读取前台窗口标题和应用公开的文档路径。它们可能和选区不一致。请在发送前检查，截图不会自动脱敏。
- 发送目标是启动时绑定的会话。换会话前先退出 AR。使用 `agentreview desktop --local` 或无 T3 会话时，复制指令给同一台机器上的 AI。截图与批注存入本地审阅库。用 `agentreview desktop --check` 检查权限。
- 桌面模式只提供截图和线索。需要精确定位幻灯片元素、选择网页 DOM 或录屏时，请继续使用文档或网页模式。

## 动态网页批注（实验功能）

把网址发给助手，例如「用 AgentReview 打开 http://localhost:3000 进行网页批注」。也可以在项目终端执行以下命令。

```sh
agentreview web --detach http://localhost:3000
```

1. 在独立的 Chrome 窗口里登录、翻页、展开菜单。窗口使用临时会话，不读取日常浏览器的登录信息。
2. 点 **批注** 或按 **Alt + A**，悬停高亮，单击选中元素，拖拽选择区域。输入意见后点 **添加**，按 **Esc** 取消。**↔** 可将工具栏移到另一边。
3. 需要复现交互时，点 **录制**，操作页面后点 **停止**。需本机安装 FFmpeg，最长 60 秒，低帧率、无声，仅捕捉当前标签页。录制和批注都可以在发送前撤回最后一条。
4. **发给 AI** 会通知绑定的 T3 对话。其他客户端点 **提交意见**，助手停止等待时点 **复制给 AI**，复制提示到原对话。助手需要有项目源码权限。开发服务器可热更新，线上站点需要按项目流程部署后才能看到变化。

仅在可信页面使用。工具栏限打开时的同源主页面，不支持跨域 iframe、新标签页或画布内部元素。提交会提供当前视口截图、页面路径、选区以及点选元素的选择器和样式。输入框等区域会遮挡，但页面其他位置仍可能含敏感数据，请避开密码、客户资料等内容。关闭窗口结束会话。

## 助手能看到什么

提交后，助手可以读取选区截图、原始页面和可能匹配的源文件元素。遇到旋转、组合图形、重复文字或字体替换时，请结合截图核对。原生图表可以整体选中，单个数据点可能仍需助手判断。

| 文件 | 提供给助手的信息 | 本机依赖 |
| --- | --- | --- |
| PowerPoint | 图形编号、组合路径、图表数据系列、表格预览 | LibreOffice |
| Word | 渲染后的文字、DOCX 段落或表格位置 | LibreOffice |
| PDF | 文本块 | 已内置 |
| 静态 HTML | 元素选择器和文字，禁用脚本 | Chrome 或 Playwright Chromium |
| PNG、JPEG、WebP | 局部截图和完整页面 | 已内置 |

## 初始化绑定你的默认 Agent

AgentReview 不强绑定 T3 Code。首次使用时运行 `agentreview init`（或在 macOS 菜单栏点击 **AR → 接收批注…**、首次双击 `Start AgentReview.command`）即可绑定自己常用的 Agent：

```sh
agentreview init                                           # 交互式选择
agentreview init --agent claude --project /path/to/project # 绑定 Claude Code
agentreview init --agent codex --project /path/to/project  # 绑定 Codex CLI
agentreview init --agent gemini --project /path/to/project # 绑定 Gemini CLI
agentreview init --agent auto                              # 在 T3 里回传原会话，否则复制指令
agentreview init --show                                    # 查看当前绑定与已安装 CLI
```

- **T3 Code**：直接把批注发回启动时的原会话。
- **Codex / Claude Code / Gemini CLI**：每批提交会在你指定的信任项目目录中新开一个交互终端会话，保留正常的登录与权限确认流程。
- **手动复制（`manual`）**：生成可直接粘贴给任意本地 AI 的指令。
- 每份审阅都会记住创建时绑定的接收者与项目目录，之后更改默认设置不会影响旧审阅。

## 接入编程助手

T3 Code 在原会话终端运行 `agentreview present 文件路径`，绑定后可自动通知原会话。Claude Code、Codex、Cursor 和 Gemini CLI 既可以通过 `agentreview install` 注册 MCP/Skill，也可以用 `agentreview init` 绑定为默认接收者。用 `agentreview install --dry-run` 预览配置变更。

| MCP 工具 | 命令行 |
| --- | --- |
| review_present | `agentreview present FILE` |
| review_open（不绑定会话） | `agentreview open FILE` |
| review_get_feedback | `agentreview feedback ID --wait 45` |
| review_submit_revision | `agentreview revision ID VERSION NEW_FILE --batch BATCH` |

助手只处理已提交的意见，保留原始副本，另存新稿后使用同一审阅编号、版本和批次回传。过期批次会被拒绝。

## 隐私与运行

只在可信的个人电脑上打开可信文档。服务默认监听 `127.0.0.1:7823`，没有身份验证，本机进程可以访问审阅内容。请勿公开转发端口。审阅记录、录制和文件副本保存在 `~/.agentreview`，直至手动删除。自定义目录和端口时，各进程的 `AGENTREVIEW_HOME` 和 `AGENTREVIEW_PORT` 需保持一致。升级后请重启旧服务。

AgentReview 无需单独的模型密钥。编程助手可能将文档内容发送给模型服务商，浏览器也可能使用在线语音识别。处理敏感资料时请关闭语音解说。

## 开发与测试

运行 `uv sync --frozen`，再执行 `uv run python -m pytest -q`、`uv run python tests/browser.py`、`uv run python tests/t3_browser.py` 和 `uv build`。浏览器测试需要 Chrome 和 LibreOffice。T3 测试模拟消息发送，实际修改 PPTX 副本。

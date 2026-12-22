<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>在任意窗口按下 <code>⌥⇧A</code>，截图标注、自动打码，把修改意见直接送到正在工作的 Coding Agent 对话里。</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

## 为什么选 AgentReview？

| 维度 | 系统截图 `⌘⇧4` → `⌘V` | 仅限浏览器的前端工具 (Agentation / Stagewise) | **AgentReview** |
| :--- | :--- | :--- | :--- |
| **适用范围**（已登录 Chrome/Brave、Figma、Keynote、PDF、Xcode、任意桌面软件） | 只有一张静态图 | 仅限本地前端开发网页 | **全系统通吃：原生 macOS 辅助功能 + AVFoundation 录屏** |
| **AI 视觉上下文**（元素层级、逻辑像素 `pt @2x`、深浅色外观、`#HEX`、OCR） | 需手动打字解释 | 仅 DOM | **每次框选自动采集并结构化附带** |
| **像素 → 源码定位 & 改后验收闭环** | 无 | 仅网页 DOM | **`<25 ms` 本地源码 `file:line` 自动反查 + AI 改完一键 Before/After 滑动对比 & Diff 热图打回重修闭环** |
| **多模态省 Token 引擎** | 原始 Retina 图（~2,100+ tok/张） | 冗余 JSON + 原图 | **视觉 Token 直省 60%–77%（对齐 Claude 28px/OpenAI 512px 网格）+ 录屏去重 + 精简回传协议** |
| **敏感密钥防泄露**（`sk-`、`ghp_`、JWT、数据库连接串、私钥） | 极易误发泄露 | 需手动遮挡 | **本地 Vision 一键马赛克 + OCR/Markdown 自动 `[REDACTED]` 脱敏** |
| **投递与体量** | 一次贴一张 | 需注入代码或重型 IDE | **1–2 ms 热连接 RPC · ~600 KB 纯原生 AppKit · 直达 T3 / Codex / Claude / Antigravity / Pi / MCP** |

<a id="install"></a>

## 快速安装

### 方式 1：终端一行命令安装（macOS / Linux 推荐）

自动安装 `uv`（必要时自动拉取 Python 3.11+）、注册全局 `agentreview` 命令、安装共享 Skill、在 macOS 上自动编译并启动 `/Applications/AgentReview.app`，最后运行 `agentreview doctor` 一键体检：

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh
```

如需同时写入指定助手的 MCP 配置（`claude` / `codex` / `cursor` / `gemini` / `windsurf` / `opencode` / `auto`）：

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --target claude
```

### 方式 2：`uv tool install`

```sh
uv tool install git+https://github.com/vllbc/AgentReview.git
agentreview install --target skill
agentreview desktop   # 启动 macOS 菜单栏客户端（首次编译需 Xcode CLT）
agentreview doctor    # 一键检查环境与权限
```

### 方式 3：一句话让编程助手自动装

复制下面这条消息发给 Claude Code / Codex / Cursor / T3 Code，它会按 [INSTALL.md](INSTALL.md) 自动下载、配置并体检：

```text
帮我安装 https://github.com/vllbc/AgentReview ，按仓库根目录的 INSTALL.md 配置当前助手，并运行 agentreview doctor 验证。
```

> **macOS-first 原生桌面客户端**（CLI 与 MCP 同时兼容 Linux）。在「系统设置 → 隐私与安全性」中为 `AgentReview` 开启 **录屏与系统录音** 与 **辅助功能** 权限（未授齐前主窗口顶部会自动提示一键跳转），随后在任意窗口按 **`⌥⇧A`** 即可批注。运行一次 `agentreview setup-signing`（或在设置页点 **开启持久化签名**）后，更新重编永不掉权限；若直接从 Releases 下载未公证 `.dmg` 遇到系统拦截，执行一次 `xattr -cr /Applications/AgentReview.app` 即可（更推荐上方 `install.sh` 一行安装）。可选增强依赖：`brew install ffmpeg`（`⌥⇧R` 选区录屏转 MP4 + 抽关键帧）、`brew install --cask libreoffice`（PPTX/DOCX 渲染）。

### 更新与一键干净卸载

- **应用内 / 命令行更新**：在客户端「通用设置 → 版本与更新」点 **检查更新 → 立即更新**，或终端运行 `agentreview update`。
- **一键干净卸载**：精准只撤回写入 Claude Code / Codex / Cursor / Gemini / Windsurf / OpenCode 的 `agentreview` 条目，移除 `.app` 与命令行软链（默认保留 `~/.agentreview` 历史，追加 `--purge` 一并清理）：

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --uninstall
```

<details>
<summary>从本地仓库手动安装</summary>

在项目根目录使用 [uv](https://docs.astral.sh/uv/) 执行以下命令：

```sh
uv sync --frozen --no-dev
uv run --frozen --no-dev agentreview install --target skill
uv run --frozen --no-dev agentreview desktop
```

</details>

<a id="first-review"></a>

## Mac 桌面全局批注

在任意应用按 **⌥⇧A**（或点击悬浮条）即可完成截图标注、敏感密钥自动打码并直接发给正在工作的 AI 对话。

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="760" alt="AgentReview macOS 桌面核心流程：按 ⌥⇧A 悬停吸附、画箭头、一键密钥打码并直达 Coding Agent"></a>
</p>

<p align="center">
  <img src="docs/compose.png" width="49%" alt="Mac 桌面批注弹窗：内置箭头、步骤序号、文字标签与马赛克打码">
  <img src="docs/client.png" width="49%" alt="原生 Mac 客户端：自动发现本机 Agent 与对话">
</p>

- **跨多屏精准选取 & `<25 ms` 本地像素→源码反查**：悬停自动识别网页与原生 App 控件（按 **Tab / ↑** 或滚轮扩选父容器，**Space** 选中整窗，拖拽自由框选）；触发前自动冻结下拉菜单与 Hover 状态，附带 **6× 像素放大镜、`#HEX` 取色器（按 C 复制）**、逻辑像素尺寸（`pt @2x`），并在批注窗内 `<25 ms` 实时反查本地项目代码位置（`⚡ path:line · 94%`）附带给 AI，替模型省去 3–5 轮盲目 `grep` 翻找。
- **智能省 Token 引擎（视觉 Token 直降 60%–77%）**：按 Claude `28×28` Patch 与 OpenAI `512×512` Tile 网格自适应缩放 Retina 截图（设置页可选 `极致省流 756px` / `标准省流 1008px` / `原图无损`），自动剔除录屏冗余静帧、精简桌面回传 JSON，并在设置页实时累计已省 Token 数量（`⚡ 已省 X.XK Tokens`）。
- **改后 Before / After 视觉验收与像素 Diff 回归闭环**：AI 完成修改后（`review_desktop_done`），客户端自动提示一键验收——按原坐标重拍选区，在原生 **Before / After 拖动对比窗** 中滑动检查细节或切换 **像素 Diff 热图**（变更面积 % + 局部 SSIM），满意一键 **验收通过**，不满意点 **打回重修** 将差异图与原因直接退回原 Agent 对话自修复。
- **专业标注、`⌘⇧C` 复制带标注图片 & 全链路密钥脱敏**：内置 **箭头**、**高亮框**、**步骤序号（`① ② ③`）**、**画笔**、**图内文字标签（`T`）** 与 **不可逆安全马赛克**（`⌘1`–`⌘7`）。随时点击工具栏 **复制带标注图片（`⌘⇧C`）** 直接粘进飞书/Slack/Cursor/ChatGPT；本地 Vision 自动扫描 API Key、JWT、数据库连接串与私钥并提供 **一键打码**，同时在 OCR 与 Markdown 文本层自动脱敏为 `[REDACTED]`。
- **批注窗内 1 秒秒切会话 + 6 大主流终端 TUI 原会话直投 + 一键 MCP 接入**：自动发现本机 **T3 Code / Codex / Claude Code / Antigravity / Pi / Gemini / Cursor / Windsurf / OpenCode**；通过精确 `(进程 + 项目 cwd + TTY)` 匹配与两段式防吞回车提交，直接把批注送进 **Ghostty (1.3+) / tmux / WezTerm / Kitty / iTerm2 / Terminal.app** 中正在运行的 **Claude Code / Codex / OpenCode / Gemini / Pi** TUI 对话（无需新开窗口）。在批注窗右上角（`● T3 ⌄`）或菜单栏即可随时切接收者且不丢当前标注，支持 **常用会话星标置顶**、**Raycast 式全键盘流（`⌘F` / `↑`/`↓` / `↩` / `Esc`）**，以及设置页 **6 大主流助手一键 MCP 开关**。
- **毫秒级原生性能（1–2 ms RPC）、历史重发与自动磁盘清理**：纯原生 Objective-C AppKit（~600 KB DMG），复用常驻热连接 RPC 与硬件 `ImageIO` 异步缩略图；历史页支持 **实时搜索、查看全部截图与录屏、一键重发给当前接收者、单条删除**，设置页可自定义 **自动清理过时记录周期**（`7/14/30/90 天 / 从不` + `agentreview prune`）、深浅双色自适应、中英双语、持久化本地签名与应用内自动更新。
- **选区录屏（⌥⇧R）与防丢队列**：录制红框 + 末尾 10 秒倒计时、录完弹窗内直接 **播放预览** 与 **1 秒切接收者**、自动转码 H.264 MP4 与均匀抽帧、`0600` 队列落盘重启不丢。

**直接在当前对话接收批注**（macOS / Linux）。在已经打开的 Agent 对话中让它运行 `agentreview listen --name 我的项目 --wait 120`，或调用 `review_listen(name="我的项目")`。等待期间在 Mac 客户端左侧选择「我的项目」，点击「设为接收者」，再发送一批。工具会在原对话返回读取批注的指令。下一轮带回返回值里的 `receiver`（CLI 用 `--receiver`），就能复用同一接收者。一次等待接收一批，最长 300 秒。在线接收者仅在当前桌面进程中选定。超时后不会自动向其他会话转发。

1. 运行 `agentreview desktop`（或双击 `Start AgentReview.command`），在菜单栏选择 **打开 AgentReview…**。左侧选择 Agent（需要时直接点 **一键接入 MCP**），右侧按标题、项目、分支或编号搜索对话，双击或点击 **设为接收者** 完成绑定。
2. 在任意应用按 **⌥⇧A**（可自定义）点选元素或拖框，按 **⌥⇧R** 录制选区。可先标注重点或一键打码密钥，再直接发送、加入队列或点 **仅复制 MD**。
3. 在所选对话或打开的终端中查看结果。首次截图需要屏幕录制权限，元素识别需要辅助功能权限。没有录屏权限时可用 **⇧⌃⌘4** 截图后选择 **从剪贴板批注**。

## 文档审阅（PPTX / DOCX / PDF / HTML / 图片）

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

会话列表仅在本机生成。Antigravity 页优先显示各项目的 T3 对话（含已结束未归档主对话），随后列出最近 60 条独立 `agy` 记录。标有 T3 Code 的记录通过原线程接收批注。其他本机来源支持 Codex（含分支与更新时间）、Claude Code、Pi 与 Gemini CLI。用 `agentreview agents` 查看检测结果，`agentreview agents --sessions codex` 查看本地对话；运行 `agentreview build-dmg` 可重新构建本地 macOS `.dmg` 安装包。

## 动态网页批注（实验功能）

把网址发给助手，例如「用 AgentReview 打开 http://localhost:3000 进行网页批注」。也可以在项目终端执行以下命令。

```sh
agentreview web --detach http://localhost:3000
```

1. 在独立的 Chrome 窗口里登录、翻页、展开菜单。窗口使用临时会话，不读取日常浏览器的登录信息。
2. 点 **批注** 或按 **Alt + A**，悬停高亮（按 **Tab / ↑ / ↓** 切换父子元素），单击选中或拖拽选区；点 **⏸ 动画** 可瞬间冻结页面 CSS 动画、Web Animations 与视频。输入意见后点 **添加**，按 **Esc** 取消。**↔** 可将工具栏移到另一边。
3. 需要复现交互时，点 **录制**，操作页面后点 **停止**。需本机安装 FFmpeg，最长 60 秒，低帧率、无声，仅捕捉当前标签页。录制和批注都可以在发送前撤回最后一条。
4. **发给 AI** 会通知绑定的 T3 对话。其他客户端点 **提交意见** 后点 **复制给 AI**，自动复制包含选择器、React 组件名、样式、Console 报错与失败请求的结构化 Markdown。助手需要有项目源码权限。开发服务器可热更新，线上站点需要按项目流程部署后才能看到变化。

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

AgentReview 不强绑定 T3 Code。首次使用时运行 `agentreview init`（或在 macOS 菜单栏点击 **AR → 打开 AgentReview…**、首次双击 `Start AgentReview.command`）即可绑定自己常用的 Agent：

```sh
agentreview init                                           # 交互式选择
agentreview init --agent claude --project /path/to/project # 绑定 Claude Code
agentreview init --agent codex --project /path/to/project  # 绑定 Codex CLI
agentreview init --agent gemini --project /path/to/project # 绑定 Gemini CLI
agentreview init --agent auto                              # 在 T3 里回传原会话，否则复制指令
agentreview init --show                                    # 查看当前绑定与已安装 CLI
```

- **T3 Code**：可以选择启动时的会话或指定项目中的已有对话。
- **Codex** 优先向指定会话排队。**Claude Code、Pi、Antigravity CLI** 在终端续接所选对话。Gemini CLI 可手动指定会话 ID。通过 AgentReview 启动的 Pi 可以在原进程接收后续批注。只选目录时，Codex、Gemini 和 Antigravity 在首批后需明确选择对话或改用在线接收。
- **手动复制（`manual`）**：生成可直接粘贴给任意本地 AI 的指令。
- 每份审阅都会记住创建时绑定的接收者与项目目录，之后更改默认设置不会影响旧审阅。

## 接入编程助手

T3 Code 在原会话终端运行 `agentreview present 文件路径`，绑定后可自动通知原会话。Claude Code、Codex、Cursor 和 Gemini CLI 可通过 `agentreview install` 注册 MCP/Skill。Cursor 使用复制或 MCP。用 `agentreview install --dry-run` 预览配置变更。

| MCP 工具 | 命令行 |
| --- | --- |
| `review_listen` | `agentreview listen --name 标签 --wait 120` |
| `review_present` | `agentreview present FILE` |
| `review_open`（不绑定会话） | `agentreview open FILE` |
| `review_get_feedback` | `agentreview feedback ID --wait 45` |
| `review_crop` | — |
| `review_submit_revision` | `agentreview revision ID VERSION NEW_FILE --batch BATCH` |
| `review_desktop_done` | `agentreview desktop-done ID BATCH` |
| `review_web_open` / `review_web_done` | `agentreview web --detach URL` / `agentreview web-done ID BATCH` |

助手只处理已提交的意见，保留原始副本，另存新稿后使用同一审阅编号、版本和批次回传。过期批次会被拒绝。

## 隐私与运行

只在可信的个人电脑上打开可信文档。服务默认监听 `127.0.0.1:7823`，没有身份验证，本机进程可以访问审阅内容。请勿公开转发端口。审阅记录、录制和文件副本保存在 `~/.agentreview`，直至手动删除。自定义目录和端口时，各进程的 `AGENTREVIEW_HOME` 和 `AGENTREVIEW_PORT` 需保持一致。升级后请重启旧服务。

AgentReview 无需单独的模型密钥。编程助手可能将文档内容发送给模型服务商，浏览器也可能使用在线语音识别。处理敏感资料时请关闭语音解说。

## 开发与测试

运行 `uv sync --frozen`，再执行 `uv run python -m pytest -q`、`uv run python tests/browser.py`、`uv run python tests/t3_browser.py` 和 `uv build`。更多开发、macOS 原生测试与发布记录见 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [CHANGELOG.md](CHANGELOG.md)。

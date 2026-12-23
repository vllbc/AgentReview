<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>在任意窗口按下 <code>⌥⇧A</code>，截图标注、检测后一键打码，把修改意见直接送到正在工作的 Coding Agent 对话里。</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="840" alt="AgentReview 18 秒核心演示：⌥⇧A 悬停吸附元素、画箭头、一键密钥马赛克打码、<25ms 本地源码定位、Ghostty Claude Code 原位直投与 Before/After 滑动验收"></a>
</p>

## 为什么选 AgentReview？

| 维度 | 系统截图 `⌘⇧4` → `⌘V` | 仅限浏览器的前端工具 (Agentation / Stagewise) | **AgentReview** |
| :--- | :--- | :--- | :--- |
| **适用范围**（已登录 Chrome/Brave、Figma、Keynote、PDF、Xcode、任意桌面软件） | 只有一张静态图 | 仅限本地前端开发网页 | **全系统通吃：原生 macOS 辅助功能 + AVFoundation 录屏** |
| **AI 视觉上下文**（元素层级、逻辑像素 `pt @2x`、深浅色外观、`#HEX`、OCR） | 需手动打字解释 | 仅 DOM | **每次框选自动采集并结构化附带** |
| **像素 → 源码定位 & 改后验收闭环** | 无 | 仅网页 DOM | **`<25 ms` 本地源码 `file:line` 自动反查 + AI 改完一键 Before/After 滑动对比 & Diff 热图打回重修闭环** |
| **多模态省 Token 引擎** | 原始 Retina 图（~2,100+ tok/张） | 冗余 JSON + 原图 | **按尺寸估算视觉 Token（对齐 Claude 28px/OpenAI 512px 网格）+ 录屏去重 + 精简回传协议** |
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

> **极致轻量默认安装（约 42 MB 虚拟环境，体积直降 85%）**：默认只安装 6 个轻量核心包即可使用全部 macOS 全局桌面批注、6 大终端直投、`<25 ms` 源码反查、省 Token 引擎与 Before/After 视觉验收。重型文档渲染（`pypdfium2`、`python-pptx`）与动态网页（`playwright`）已拆为可选扩展，按需追加 `--extras docs`、`--extras web` 或 `--extras all` 即可。

### 方式 2：`uv tool install`

```sh
uv tool install git+https://github.com/vllbc/AgentReview.git
# 按需安装 PDF/PPTX 与动态网页可选扩展：
# uv tool install "agentreview-local[all] @ git+https://github.com/vllbc/AgentReview.git"
agentreview install --target skill
agentreview desktop   # 启动 macOS 菜单栏客户端（本地编译需要 Xcode 命令行工具）
agentreview doctor    # 一键检查环境与权限
```

### 方式 3：一句话让编程助手自动装

复制下面这条消息发给 Claude Code / Codex / Cursor / T3 Code，它会按 [INSTALL.md](INSTALL.md) 自动下载、配置并体检：

```text
帮我安装 https://github.com/vllbc/AgentReview ，按仓库根目录的 INSTALL.md 配置当前助手，并运行 agentreview doctor 验证。
```

> **macOS-first 原生桌面客户端**（CLI 与 MCP 同时兼容 Linux）。首次截图或录屏时再开启屏幕录制。辅助功能仅用于元素吸附、网址读取等增强功能。源码安装可在授权前选择持久化签名，重启后再授权。若已开启却未生效，先重启，再到「通用设置」点对应权限旁的「修复」，按系统提示重新授权。遇到系统拦截时请使用可信源码在本机编译，保留 macOS 安全检查。可选增强依赖：`brew install ffmpeg`（`⌥⇧R` 选区录屏转 MP4 + 抽关键帧）、`brew install --cask libreoffice`（PPTX/DOCX 渲染）。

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

在任意应用按 **⌥⇧A**（或点击悬浮条）即可完成截图标注、敏感密钥检测后一键打码并直接发给正在工作的 AI 对话。

<p align="center">
  <img src="docs/compose.png" width="49%" alt="Mac 桌面批注弹窗：内置箭头、一键马赛克打码、<25ms 本地源码定位与省 Token 引擎">
  <img src="docs/client.png" width="49%" alt="原生 Mac 客户端：真实 Agent 图标与实时终端 TUI 会话发现">
</p>

- **连续批注**。按 **⌥⇧A** 后悬停，蓝框显示将要截取的范围。单击选中，**Tab / ⇧Tab** 切换层级，拖拽可自由框选。滚轮和方向键留给阅读器，**⌘ + 单击** 可操作原页面。按 **F** 冻结再选取临时菜单，**Esc** 退出。文字和图形识别在 Mac 本机进行，扫描件、特殊画布或被遮挡的控件可能需要手动框选。
- **智能省 Token 引擎（按模型和尺寸估算）**：按 Claude `28×28` Patch 与 OpenAI `512×512` Tile 网格自适应缩放 Retina 截图（设置页可选 `极致省流 756px` / `标准省流 1008px` / `原图无损`），自动剔除录屏冗余静帧、精简桌面回传 JSON，并在设置页实时累计已省 Token 数量（`⚡ 预计省 X.XK Tokens`）。
- **改后 Before / After 视觉验收与像素 Diff 回归闭环**：AI 完成修改后（`review_desktop_done`），客户端自动提示一键验收——按原坐标重拍选区，在原生 **Before / After 拖动对比窗** 中滑动检查细节或切换 **像素 Diff 热图**（变更面积 % + 局部 SSIM），满意一键 **验收通过**，不满意点 **打回重修** 将差异图与原因直接退回原 Agent 对话自修复。
- **专业标注、`⌘⇧C` 复制带标注图片 & 常见密钥检测**：内置 **箭头**、**高亮框**、**步骤序号（`① ② ③`）**、**画笔**、**图内文字标签（`T`）** 与 **不可逆安全马赛克**（`⌘1`–`⌘7`）。随时点击工具栏 **复制带标注图片（`⌘⇧C`）** 直接粘进飞书/Slack/Cursor/ChatGPT；本地 Vision 自动扫描 API Key、JWT、数据库连接串与私钥并提供 **一键打码**，同时在 OCR 与 Markdown 文本层自动脱敏为 `[REDACTED]`。
- **批注窗内 1 秒秒切会话 + 6 大主流终端 TUI 原会话直投 + 一键 MCP 接入**：自动发现本机 **T3 Code / Codex / Claude Code / Antigravity / Pi / Gemini / Cursor / Windsurf / OpenCode**；通过精确 `(进程 + 项目 cwd + TTY)` 匹配与两段式防吞回车提交，直接把批注送进 **Ghostty (1.3+) / tmux / WezTerm / Kitty / iTerm2 / Terminal.app** 中正在运行的 **Claude Code / Codex / OpenCode / Gemini / Pi** TUI 对话（无需新开窗口）。在批注窗右上角（`● T3 ⌄`）或菜单栏即可随时切接收者且不丢当前标注，支持 **常用会话星标置顶**、**Raycast 式全键盘流（`⌘F` / `↑`/`↓` / `↩` / `Esc`）**，以及设置页 **6 大主流助手一键 MCP 开关**。
- **毫秒级原生性能（1–2 ms RPC）、历史重发与自动磁盘清理**：纯原生 Objective-C AppKit（~1 MB DMG），复用常驻热连接 RPC 与硬件 `ImageIO` 异步缩略图；历史页支持 **实时搜索、查看全部截图与录屏、核对目标后重发、单条删除**，设置页可自定义 **自动清理过时记录周期**（`7/14/30/90 天 / 从不` + `agentreview prune`）、深浅双色自适应、中英双语、持久化本地签名与应用内自动更新。
- **选区录屏（⌥⇧R）与防丢队列**：录制红框 + 末尾 10 秒倒计时、录完弹窗内直接 **播放预览** 与 **1 秒切接收者**、自动转码 H.264 MP4 与均匀抽帧、`0600` 队列落盘重启不丢。

**直接在当前对话接收批注**（macOS / Linux）。在已经打开的 Agent 对话中让它运行 `agentreview listen --name 我的项目 --wait 120`，或调用 `review_listen(name="我的项目")`。等待期间在 Mac 客户端左侧选择「我的项目」，点击「设为接收者」，再发送一批。工具会在原对话返回读取批注的指令。下一轮带回返回值里的 `receiver`（CLI 用 `--receiver`），就能复用同一接收者。一次等待接收一批，最长 300 秒。在线接收者仅在当前桌面进程中选定。超时后不会自动向其他会话转发。

1. 运行 `agentreview desktop`（或双击 `Start AgentReview.command`），在菜单栏选择 **打开 AgentReview…**。左侧选择 Agent（需要时直接点 **一键接入 MCP**），右侧按标题、项目、分支或编号搜索对话，双击或点击 **设为接收者** 完成绑定。
2. 在任意应用按 **⌥⇧A**（可自定义）点选元素或拖框，按 **⌥⇧R** 录制选区。可先标注重点或一键打码密钥，再直接发送、加入队列或点 **仅复制 MD**。
3. 在所选对话或打开的终端中查看结果。首次截图需要屏幕录制权限，元素识别需要辅助功能权限。没有录屏权限时可用 **⇧⌃⌘4** 截图后选择 **从剪贴板批注**。

## 统一交付物审阅（PPTX / DOCX / PDF / HTML / 图片 / 网页）

[观看 18 秒高清完整演示](docs/agentreview.mp4) · [示例文件](examples)

在 macOS 上，「用户主动反馈」与「Agent 交付审阅」（`review_present` / `review_open` / `review_web_open`）已统一为同一套悬浮条体验：
- **默认原生软件打开交付物**：URL/HTML 用系统默认浏览器打开，PDF/图片用预览（Preview）打开，PPTX/DOCX 优先用本机 Keynote / PowerPoint / Pages / Word / LibreOffice 打开；未安装 Office/Keynote 时自动降级到系统 QuickLook 或本地网页预览。随时可通过 `viewer="web"` / `--viewer web` 显式切回网页阅读器（Linux 默认走网页阅读器）。
- **悬浮条「审阅上下文模式」**：打开交付物的同时自动唤起悬浮条，展示当前交付物名称、版本号与自动绑定的来源 Agent 会话（保持会话隔离防误发），复用完全一致的 `⌥⇧A` 框选、`⌥⇧R` 录屏、队列发送与一键退出审阅态；未开启屏幕录制权限时不阻塞打开，并在悬浮条提供温和授权引导与一键「改用免权限网页预览」。
- **后台 OCR → 文档结构反查**：审阅态批注自动附带交付物路径/URL、review ID 与版本号（严格遵守打码与精简隐私规则），并对 PPTX/DOCX/PDF 结合 OCR 与文档结构自动反查页码与关联元素（明确标注「精准匹配」或「推测定位」）。
- **选择对话**。在同一个列表里选择接收者。仅在项目、来源和会话身份可以核对时合并记录，同名对话、导入副本和难以区分的多个窗口分别保留。悬停可查看发送方式。已排队表示服务接受了消息，不能据此判断修改已经开始。覆盖后「打开文件」指向实际文件，只有未应用且修订文件不可用时才回退到快照。
- **文件与验收**。悬浮条的「文件 ▾」默认保留原稿。选择「后续修订自动覆盖」可让当前审阅写回同一个本机文件，也可以只应用本次修订。旧审阅先用「指定原稿」选中与历史快照内容一致的文件。撤销上次覆盖会关闭自动覆盖，重新应用后可继续验收。请先保存编辑，清理历史会移除撤销所需的快照。此功能不回滚整个代码项目。
- **批量验收**。多条批注完成后，点悬浮条「待验收」或历史详情「批量验收」。默认全选，取消勾选可留待后续处理。「查看」进入单条对照或人工核对。只有点「通过所选」才会批量保存。
- **排版变化**。文档按完整页面并排显示，页码为内容推测，左右两栏都可切页。缺少可靠页面时可打开文件人工核对，无需重新框选。选择「稍后」后从文件菜单继续验收。

> 仅在需要降级使用网页文档阅读器、Playwright 动态网页 DOM 叠加层或 PDF 文本提取时，才需按需安装可选 `[docs]` / `[web]` 扩展。

复杂页面的原生选框、Word/PDF/PPTX/SVG 结构定位与离线复验方法见 [选择识别与复杂文档定位](docs/selection.zh-CN.md)。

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

助手只处理已提交的意见，在原项目中更新获准修改的源文件，单独构建交付文件并使用同一审阅编号、版本和批次回传。过期批次会被拒绝。

## 隐私与运行

服务监听 `127.0.0.1:7823`，请勿转发端口。升级后退出旧客户端并重启本地服务。首次使用网页时运行 `agentreview browser`，或用 `agentreview browser 审阅ID` 打开具体记录。一次性配对码两分钟失效，浏览器授权最长八小时，服务重启后失效。已配对窗口可访问本机审阅库，请使用可信的本机浏览器。原生管理接口另用用户目录下的凭据；同一系统账户内运行的软件仍可能读取凭据或文件。

历史、录屏副本和截图默认保存在 `~/.agentreview`。默认按 30 天清理，启动或发送时触发，间隔至少 6 小时，跳过待验收和投递中的记录。手动清空会删除待验收记录。未发队列和可选的自动草稿另存于 `~/Library/Application Support/AgentReview`，不受历史保留期控制。自定义 `AGENTREVIEW_HOME` 后两者共用指定目录，各进程的目录和端口应一致。清理本地文件不会清除剪贴板、聊天记录或服务商的副本。

**发送前建议先点「预览」。** 可关闭附加信息，仅复制带标注图片不会新建审阅。自动检测有漏报，录屏不做逐帧打码。遮挡后的新批注不保留未遮挡的验收底图。旧版本产生的文件不会自动重写，敏感记录请在历史中主动删除。[使用说明和升级注意事项](docs/upgrade.zh-CN.md)

AgentReview 无需单独的模型密钥。编程助手可能将文档内容发送给模型服务商，浏览器也可能使用在线语音识别。处理敏感资料时请关闭语音解说。

## 开发与测试

运行 `uv sync --frozen`，再执行 `uv run python -m pytest -q`、`uv run python tests/browser.py`、`uv run python tests/t3_browser.py` 和 `uv build`。更多开发、macOS 原生测试与发布记录见 [CONTRIBUTING.md](CONTRIBUTING.md) 和 [CHANGELOG.md](CHANGELOG.md)。

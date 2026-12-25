<p align="center">
  <img src="docs/hero.svg" width="100%" alt="AgentReview — Visual feedback for your coding agent">
</p>

<p align="center"><strong>在 Mac 上按 <code>⌥⇧A</code>，指出想改的地方。把截图和意见发到选定的编程助手对话，改完后在原应用里核对。</strong></p>

<p align="center">
  <a href="#install"><img src="docs/badges/install.svg" height="28" alt="INSTALL · ONE PROMPT"></a>
  <a href="docs/agentreview.mp4"><img src="docs/badges/demo.svg" height="28" alt="DEMO · 20 SEC"></a>
  <a href="#first-review"><img src="docs/badges/guide.svg" height="28" alt="GUIDE · FIRST EDIT"></a>
  <a href="examples"><img src="docs/badges/samples.svg" height="28" alt="FILES · SAMPLES"></a>
  <a href="LICENSE"><img src="docs/badges/license.svg" height="28" alt="LICENSE · MIT"></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

<p align="center">
  <a href="docs/agentreview.mp4"><img src="docs/preview.gif" width="840" alt="从截图批注、打码到发送和验收"></a>
</p>

## 从哪里开始？

| 你想做什么 | 第一步 |
| --- | --- |
| 给正在看的界面提意见 | 从菜单栏选接收对话，在目标窗口按 `⌥⇧A`。也可以只复制。 |
| 让助手打开交付物 | 在原对话里说「用 AgentReview 打开这个文件供我审阅」。 |
| 继续之前的审阅 | 打开助手返回的 `resume_url`（`agentreview://resume/ID`），或运行 `agentreview resume ID`。 |

两种入口共用一条悬浮条。文件在系统应用中打开，网页使用默认浏览器。无需安装 T3 Code。

<a id="install"></a>

## 安装

**macOS 独立版（13 及以上）**　从 [Releases](https://github.com/vllbc/AgentReview/releases) 选择明确标注已通过 Apple 公证的独立版 DMG。将 AgentReview 拖到「应用程序」后打开。核心功能可离线使用，无需另装 Python 或编译器。PDF 可用系统 PDFKit。完整渲染 Word 和 PPT 仍需 LibreOffice。只有选装扩展时需要 uv，扩展放在用户目录中，添加一项会保留已装的另一项。

菜单栏中可直接开始练习。需要命令行时，使用包内的工具。若发行页暂未提供公证版，可用下方源码安装方式。

```sh
AR=/Applications/AgentReview.app/Contents/Helpers/agentreview
"$AR" --version
"$AR" doctor --fix
```

**从源码安装**

让编程助手按 [INSTALL.md](INSTALL.md) 安装，或自己运行下面的终端命令。

```text
帮我安装 https://github.com/vllbc/AgentReview ，按仓库根目录的 INSTALL.md 配置当前助手，并运行 agentreview doctor 验证。
```

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh
```

脚本配置 `~/.local/bin/agentreview` 和共享 Skill，安装并启动菜单栏应用，最后运行 `agentreview doctor`。本机构建需要 Xcode 命令行工具，可用 `xcode-select --install` 安装。若终端找不到命令，先确认 `~/.local/bin` 已加入 `PATH`。

默认跟随 `main`。要固定到 [v0.9.0](https://github.com/vllbc/AgentReview/releases/tag/v0.9.0)，用下面的命令替代上面的安装命令。

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/v0.9.0/install.sh | sh -s -- --ref v0.9.0
```

安装参数可组合使用，例如把第一条命令末尾的 `| sh` 换成 `| sh -s -- --target claude --extras docs`。可选 `--target` 包括 `skill`（默认）、`claude`、`codex`、`cursor`、`gemini`、`windsurf`、`opencode` 和 `auto`。只装命令行和集成用 `--cli-only`。已有安装可运行 `agentreview install --dry-run` 预览配置变更。

**首次授权**　打开文件和手动复制文字无需屏幕录制权限。截图或录屏时再授权。辅助功能可选，可帮助识别控件和窗口。建议本机构建先设置持久签名并重启，再授权。若系统开关已开但重启后仍无效，到「通用设置」修复对应权限并重新授权。

<details>
<summary>通过 uv 或本地源码安装</summary>

```sh
uv tool install git+https://github.com/vllbc/AgentReview.git
agentreview install --target skill
agentreview desktop
agentreview doctor
```

首次从源码安装可在仓库根目录运行以下命令。已有环境请保留已装扩展，添加扩展用 `agentreview install-extras docs` 或 `agentreview install-extras web`。

```sh
uv sync --frozen --no-dev
.venv/bin/agentreview install --target skill
.venv/bin/agentreview desktop
.venv/bin/agentreview doctor
```

</details>

<a id="first-review"></a>

## 第一次审阅

### 主动批注

1. 从菜单栏打开 AgentReview，选项目和接收对话。首次可点「开始练习」，用示例图框选、写意见和预览，无需授权，也不会发送。
2. 回到要修改的窗口，按 `⌥⇧A`。移动鼠标查看蓝框，单击选择元素，或拖出任意区域。`Tab` 扩到外层，`⇧Tab` 缩回。可以滚动翻页，动态内容用 `F` 冻结，`Esc` 退出。
3. 在小气泡写意见。`↩` 入队继续标，`⌘E` 展开画布画箭头、打码，`⌘↩` 发送。发前核对接收人、同一会话的队列和将附带的上下文。
4. 要演示操作过程，按 `⌥⇧R` 录制选区。可裁剪、静音、遮挡固定区域，先看成片再发送。

<p align="center">
  <img src="docs/compose-zh.png" width="49%" alt="截图标注与打码">
  <img src="docs/client-zh.png" width="49%" alt="原生 Mac 客户端：真实 Agent 图标与实时终端 TUI 会话发现">
</p>

### 让助手打开交付物

在有仓库文件的对话里试一句「用 AgentReview 打开 [示例幻灯片](examples/demo-v1.pptx) 供我审阅」。也可以让助手在仓库根目录执行下面的命令。

```sh
agentreview present examples/demo-v1.pptx
```

在幻灯片里选中间的柱子，写「把这根柱子改成橙色」，按 `⌘↩`。发送前看一眼悬浮条上的文件名和接收人。助手交回修订后，从「文件 → 打开最新交付物」核对。也可用[示例论文](examples/sample-paper.pdf)试多页批注。

- `present` 优先绑定能确认的调用会话。要明确使用已保存的默认接收人，加 `--use-default`。没有可靠绑定时，按提示等待或手动复制意见。
- `agentreview open FILE` 只打开审阅，不绑定接收人。Office 文件优先用本机应用，缺少合适应用时可回退到快速查看。
- 继续已有审阅时，让助手分享返回的 `resume_url`。支持 `agentreview://` 的客户端可在本机恢复原记录和绑定。链接不可点时，用 `agentreview resume ID`，其中 `ID` 是原审阅编号。

## 核对修订和覆盖原稿

**先核对内容。** 多条批注可从悬浮条「待验收」或历史记录「批量验收」进入。候选页、无法定位的项目和录屏需手动勾选。点「查看」核对前后页或打开最新文件，只对确认过的内容点「通过所选」。

- 文档支持整页并排对照，两侧可分别换页。找不到可靠对应页时，直接打开最新文件人工核对，无需重新框选。选「稍后」后，从「文件 → 继续验收」回来。
- 桌面批注可重新截取同一区域，用滑块或热图查看像素变化。是否改对由你判断。打回时写明原因，下一轮使用干净截图，避免把热图当成原图。

**再决定保存位置。** 默认保留原稿。先保存编辑器里的改动，打开悬浮条「文件」菜单，核对目标路径。

| 选项 | 效果 |
| --- | --- |
| 用本次修订覆盖原稿 | 将本次修订写到已确认的本机文件。 |
| 后续修订自动覆盖 | 后续提交时自动写回该文件。原文件有其他改动时停止覆盖。 |
| 撤销上次覆盖 | 尝试恢复上次覆盖前的内容并关闭自动覆盖。清除审阅历史会失去对应恢复副本。 |

旧审阅如果没有登记原稿，可按提示选择内容与快照匹配的文件。覆盖和撤销只涉及一个交付文件。项目源码的历史请另用版本控制或备份保留。

## 接收会话和投递状态

用菜单栏或 `agentreview init` 设置默认接收人。AgentReview 支持发现本机 T3 Code、Claude Code、Codex、OpenCode、Gemini CLI、Pi 和 Antigravity 会话（包括 Ghostty、tmux、WezTerm、Kitty、iTerm2 和 Terminal.app 中的实时终端标签），也支持通过复制模式或 MCP 配合其他助手使用。已绑定的审阅会保留原接收人。同一项目里，能确认身份的 GUI 和 CLI 会话可以合并显示，重名本身不足以合并。实际投递方式取决于接收端，可悬停查看。

- 已发出或已入队（`queued`）表示投递通道已接收。助手按批次读取、领取或上报后才显示「已确认收到」（`received`）。完成修改仍需验收。
- 投递失败可在「最近发送」重试原对话或重新选接收人。结果未知（`uncertain`）时，先核对原对话是否已有这批意见，避免重复发送。
- 助手收到带批次的通知后，使用 `agentreview feedback ID --batch BATCH` 或 `review_get_feedback(id, batch=BATCH)` 读取并确认。旧批次会被拒绝。未指定批次的查询只读取内容。
- 绑定的终端标签关闭后，请重新选择。也可用 `agentreview listen --name MyProject --wait 120` 临时接收，或复制到任何助手。

### 给编程助手的接口

| MCP | CLI |
| --- | --- |
| `review_listen` | `agentreview listen --name LABEL --wait 120` |
| `review_present` | `agentreview present FILE` |
| `review_open` （不绑定会话） | `agentreview open FILE` |
| — | `agentreview resume ID` |
| `review_get_feedback` | `agentreview feedback ID --batch BATCH` / `--wait 45` |
| `review_crop` | — |
| `review_progress` | `agentreview progress ID BATCH COMMENT_ID STATE --message TEXT` |
| `review_claim` / `review_renew` / `review_handback` / `review_activity` | `agentreview claim` / `renew` / `handback` / `activity` |
| `review_submit_revision` | `agentreview revision ID VERSION NEW_FILE --batch BATCH` |
| `review_desktop_done` | `agentreview desktop-done ID BATCH` |
| `review_web_open` / `review_web_done` | `agentreview web --detach URL` / `agentreview web-done ID BATCH` |

只处理已提交的批注。把 `editable_path` 当作只读快照。在授权范围内修改源文件，单独构建一份临时交付文件，用返回的审阅 ID、版本和批次提交，无需复制整个项目。仅在用户明确要求替换上一轮交付文件时使用 `--overwrite`。详见 [Skill 指引](skills/agentreview/SKILL.md)。

## 按需安装扩展

基础安装只有六项直接依赖。用系统应用查看本机文件时，无需先安装文档转换工具。

| 需求 | 安装方式 |
| --- | --- |
| PDF 渲染和文字提取（源码安装；独立版已内置 PDFKit）、PPTX 结构解析 | `agentreview install-extras docs` |
| 将 PPTX / DOCX 渲染成整页预览 | 在 docs 基础上安装 LibreOffice（`brew install --cask libreoffice`） |
| HTML 快照、动态网页的 DOM 和 React 线索 | `agentreview install-extras web`，另需 Chrome 或 Playwright Chromium |
| MP4 编码、录屏编辑和关键帧 | 安装 FFmpeg（`brew install ffmpeg`） |

第一条命令用默认浏览器和悬浮条，第二条显式使用实验性 Playwright 网页审阅。仅在实验性网页审阅中需要附带脱敏的控制台错误和失败请求路径时才加 `--diagnostics`。

```sh
agentreview web --detach http://localhost:3000
agentreview web --viewer web --detach http://localhost:3000
```

## 隐私与清理

- 发前预览截图、文字和定位线索。可精简上下文或只复制标注图。自动识别可能漏掉敏感信息，视频遮挡固定在指定位置，不会跟踪移动内容。助手可能把收到的数据交给其模型服务商。
- 仅打开可信文件，保持 `127.0.0.1:7823` 私有。本地服务只接受由本机安装签名的请求。
- 历史默认保存在 `~/.agentreview`，保留期默认 30 天，自动清理跳过活跃任务和待验收项。用 `agentreview prune --dry-run` 预览。未发送队列和可选草稿另存于 `~/Library/Application Support/AgentReview`。删除本地历史无法撤回已发内容或剪贴板副本。

## 更新和卸载

用 `agentreview update --check` 检查更新；源码或 uv tool 安装可用 `agentreview update` 就地更新，独立版请从 [Releases](https://github.com/vllbc/AgentReview/releases) 下载已验证的新版本替换应用。通过安装脚本安装的用户可运行以下命令卸载，默认保留审阅数据。

```sh
curl -fsSL https://raw.githubusercontent.com/vllbc/AgentReview/main/install.sh | sh -s -- --uninstall
```

只有确认要删除本地审阅数据时才追加 `--purge`。通过 uv tool 安装的用户先运行 `agentreview uninstall` 清理集成，再运行 `uv tool uninstall agentreview-local`。独立版可先退出 AgentReview 并运行 `/Applications/AgentReview.app/Contents/Helpers/agentreview uninstall`（若未安装集成，直接移出 `AgentReview.app` 即可）。

## 开发与测试

在独立的开发副本中运行。原生界面测试仅限 macOS。

```sh
export AGENTREVIEW_HOME="$(mktemp -d)" AGENTREVIEW_CONFIG_HOME="$(mktemp -d)"
unset T3CODE_THREAD_ID
uv sync --frozen --extra docs --extra web
.venv/bin/python -m pytest -q
.venv/bin/python tests/desktop_native.py  # macOS
uv build
```

[选框识别与复杂文档定位](docs/selection.zh-CN.md) · [贡献指南](CONTRIBUTING.md) · [更新记录](CHANGELOG.md)

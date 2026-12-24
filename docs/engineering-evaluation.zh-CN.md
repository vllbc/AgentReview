# AgentReview 0.8.0 工程验收记录

本记录对应原 T3 评估中的工程目标。原评估把 88–91 分定义为产品工程改进，未把真实用户、官网、Windows/Linux 原生体验或 Apple 账号条件混进代码成绩。

## 本次可复核结果

| 方向 | 证据 |
| --- | --- |
| 独立安装 | `dist/0.8.0/AgentReview-macOS.dmg` 是 Universal2、可移动的独立应用，包内有 CPython 3.13.18、CLI、MCP、本地服务和 PDFKit 辅助程序。`hdiutil verify`、深度签名检查、arm64/x86_64 架构检查、移动到含中文和空格的目录后启动均通过。 |
| 核心轻量安装 | Python 3.11.12 临时核心环境约 47 MB。没有 Playwright、PDFium、python-pptx 或 pytest 仍可导入核心模块并运行 `agentreview --version`。 |
| 首次使用 | 原生浅色、深色和英文合成事件通过。新手卡片显示当前快捷键和“发送/复制”区别。练习流程为示例图框选、写意见、预览，练习不读取屏幕、不绑定对话、不写历史、不改剪贴板。 |
| 权限恢复 | 权限说明、持久签名提示、授权后复查、修复入口和重启保队列通过原生测试。没有替用户清理真实 TCC。 |
| 投递可靠性 | 断线、超时、进程硬退、重复提交、批次确认、旧批拒绝、原接收人重试、迟到结果、换文档和仅复制边界通过测试。`uncertain` 必须先核对原对话。 |
| 附件安全 | 原截图、遮挡和干净验收底图在转交中保留。附件丢失会停止重发并提供打开文件入口，不会拿整页文档冒充原选区。 |
| 文档定位 | 真实渲染的 PDF 16 例、DOCX 7 例、PPTX 7 例、HTML 5 例、SVG 2 例共 37 例，在独立版标准尺寸和半尺寸上均为 37/37，错误精准匹配 0。重复页眉、歧义文字和无匹配内容会转为候选或放弃定位。 |
| 框选识别 | 10 轮合成和实际文档混合回归为首选目标 601/601、外层目标 150/150、背景采样 0/358 误选。双倍噪声场景扫描中位数约 23.85 ms。这个数字是固定回归集，不是所有第三方应用的准确率。 |
| 浏览器与 T3 | 离线浏览器流程和模拟 T3 流程通过。 |
| 包内容 | 独立包内 185 个可执行文件和动态库逐个通过签名检查。最低系统版本为 macOS 13.0。构建源码路径和 Python 字节码没有写入应用。 |

## 复验命令

```sh
unset T3CODE_THREAD_ID
export AGENTREVIEW_HOME=$(mktemp -d)
export AGENTREVIEW_CONFIG_HOME=$(mktemp -d)
.venv/bin/python -m pytest -q
.venv/bin/python tests/selection_benchmark.py --documents --runs 10 --check
.venv/bin/python tests/document_benchmark.py --check
.venv/bin/python tests/browser.py
.venv/bin/python tests/t3_browser.py
```

独立版可以用下面的命令做核心和双架构检查。

```sh
.venv/bin/python tests/standalone_smoke.py \
  /Applications/AgentReview.app --both --launch-check
```

## 评分边界

按原评估的 74 分工程基线，本轮覆盖了安装、首次使用、投递恢复、文档定位、批量验收和失败降级。结合自动化结果和本机原生验收，我给 0.8.0 的工程自评为 **89/100**，落在原定的 88–91 分区间内。这个分数只衡量工程进展。

仍需验证 Apple Developer ID 签名与公证、真实 Intel 硬件和新用户首次使用。跨平台原生客户端和官网生态也有待完善。

## 发布记录

2026-12-24，[GitHub 正式版 v0.8.0](https://github.com/vllbc/AgentReview/releases/tag/v0.8.0) 已上线。[发布流程](https://github.com/vllbc/AgentReview/actions/runs/51487448406) 通过了 Linux 和 macOS 验证。公开附件包括 Python wheel 和源码发行包。两个附件下载后均通过 SHA-256 校验。

本次未发布到 PyPI。独立版 DMG 已构建，因缺少 Apple 公证，未附在公开发布页。

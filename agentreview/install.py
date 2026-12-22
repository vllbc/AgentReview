"""Cross-agent installer and environment diagnostics for AgentReview."""

import importlib.util
import json
import os
import re
import shutil
import site
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from contextlib import suppress
from pathlib import Path

import httpx


def _config_home() -> Path:
    return Path(os.environ.get("AGENTREVIEW_CONFIG_HOME", Path.home())).expanduser()


def _skill_source() -> Path:
    here = Path(__file__).resolve().parent
    rel = Path("share") / "agentreview" / "skills" / "agentreview" / "SKILL.md"
    candidates = [
        here.parent / "skills" / "agentreview" / "SKILL.md",
        Path(sys.prefix) / rel,
    ]
    if site.USER_BASE:
        candidates.append(Path(site.USER_BASE) / rel)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("找不到内置 SKILL.md 文件")


def _executable_path() -> str:
    sibling = Path(sys.executable).parent / (
        "agentreview.exe" if os.name == "nt" else "agentreview"
    )
    return (
        str(sibling)
        if sibling.exists()
        else shutil.which("agentreview") or "agentreview"
    )


def atomic_write(path, text):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as f:
        f.write(text)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def browser_ready():
    if not importlib.util.find_spec("playwright"):
        return False
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        return any(
            (
                shutil.which("google-chrome"),
                shutil.which("google-chrome-stable"),
                Path("/Applications/Google Chrome.app").exists(),
                Path(pw.chromium.executable_path).exists(),
                (
                    Path(os.environ.get("PROGRAMFILES", ""))
                    / "Google/Chrome/Application/chrome.exe"
                ).exists(),
            )
        )


def _has_codex_mcp(toml_path: Path) -> bool:
    if not toml_path.exists():
        return False
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8", errors="ignore"))
        return "agentreview" in (data.get("mcp_servers") or {})
    except (OSError, ValueError):
        return False


def _has_claude_mcp(json_path: Path) -> bool:
    if not json_path.exists():
        return False
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return "agentreview" in (data.get("mcpServers") or {})
    except (OSError, ValueError, TypeError):
        return False


def _has_opencode_mcp(json_path: Path) -> bool:
    if not json_path.exists():
        return False
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return "agentreview" in (data.get("mcp") or {})
    except (OSError, ValueError, TypeError):
        return False


def integration_status() -> dict[str, bool]:
    """Return whether AgentReview MCP/Skill integration is active for each host."""
    home = _config_home()
    return {
        "skill": (home / ".agents/skills/agentreview/SKILL.md").exists(),
        "claude": _has_claude_mcp(home / ".claude.json"),
        "codex": _has_codex_mcp(home / ".codex/config.toml"),
        "cursor": _has_claude_mcp(home / ".cursor/mcp.json"),
        "gemini": _has_claude_mcp(home / ".gemini/settings.json"),
        "windsurf": _has_claude_mcp(home / ".codeium/windsurf/mcp_config.json"),
        "opencode": _has_opencode_mcp(home / ".config/opencode/opencode.json"),
    }


def _remove_codex_section(text: str) -> tuple[str, bool]:
    sec_re = re.compile(
        r'(?ms)\n?^\[mcp_servers\.(?:agentreview|"agentreview")\]\s*(?:#[^\n]*)?\n.*?(?=^\[|\Z)'
    )
    m = sec_re.search(text)
    if not m:
        return text, False
    updated = (text[: m.start()] + text[m.end() :]).lstrip("\n")
    if updated and not updated.endswith("\n"):
        updated += "\n"
    if updated.strip():
        tomllib.loads(updated)
    return updated, True


def disconnect(target: str, dry_run: bool = False) -> dict:
    """Surgically remove AgentReview integration for one host without touching other entries."""
    home = _config_home()
    actions: list[dict] = []

    def rm_skill(dest: Path):
        existed = dest.exists()
        actions.append({"action": "remove_skill", "path": str(dest), "changed": existed})
        if existed and not dry_run:
            dest.unlink(missing_ok=True)
            with suppress(OSError):
                dest.parent.rmdir()

    if target in ("skill", "all"):
        rm_skill(home / ".agents/skills/agentreview/SKILL.md")
    if target in ("claude", "all"):
        rm_skill(home / ".claude/skills/agentreview/SKILL.md")

    for client, cfg in [
        ("claude", home / ".claude.json"),
        ("cursor", home / ".cursor/mcp.json"),
        ("gemini", home / ".gemini/settings.json"),
        ("windsurf", home / ".codeium/windsurf/mcp_config.json"),
    ]:
        if target not in (client, "all") or not cfg.exists():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        changed = isinstance(servers, dict) and "agentreview" in servers
        actions.append(
            {"action": f"remove_{client}_mcp", "path": str(cfg), "changed": changed}
        )
        if changed and not dry_run:
            del servers["agentreview"]
            atomic_write(cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    if target in ("opencode", "all"):
        oc_cfg = home / ".config/opencode/opencode.json"
        if oc_cfg.exists():
            with suppress(OSError, ValueError):
                data = json.loads(oc_cfg.read_text(encoding="utf-8"))
                mcp_map = data.get("mcp") if isinstance(data, dict) else None
                changed = isinstance(mcp_map, dict) and "agentreview" in mcp_map
                actions.append(
                    {"action": "remove_opencode_mcp", "path": str(oc_cfg), "changed": changed}
                )
                if changed and not dry_run:
                    del mcp_map["agentreview"]
                    atomic_write(
                        oc_cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                    )

    if target in ("codex", "all"):
        codex_cfg = home / ".codex/config.toml"
        if codex_cfg.exists():
            existing = codex_cfg.read_text(encoding="utf-8")
            updated, changed = _remove_codex_section(existing)
            actions.append(
                {"action": "remove_codex_mcp", "path": str(codex_cfg), "changed": changed}
            )
            if changed and not dry_run:
                atomic_write(codex_cfg, updated)

    return {
        "dry_run": dry_run,
        "target": target,
        "actions": actions,
        "integrations": integration_status(),
    }


def uninstall(
    *, purge: bool = False, dry_run: bool = False, remove_app: bool = True
) -> dict:
    """Cleanly remove AgentReview integrations, macOS app bundle, CLI symlink, and optionally data."""
    from . import agents

    res = disconnect("all", dry_run=dry_run)
    actions: list[dict] = list(res["actions"])
    home = _config_home()

    if remove_app:
        if not dry_run:
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["pkill", "-f", "/Applications/AgentReview.app/Contents/MacOS/AgentReview"],
                    capture_output=True,
                    check=False,
                )
                subprocess.run(
                    ["pkill", "-f", "uvicorn agentreview.server:app"],
                    capture_output=True,
                    check=False,
                )
        for app_path in (
            Path("/Applications/AgentReview.app"),
            home / "Applications/AgentReview.app",
        ):
            if app_path.exists():
                actions.append(
                    {"action": "remove_app", "path": str(app_path), "changed": True}
                )
                if not dry_run:
                    shutil.rmtree(app_path, ignore_errors=True)
        cli_link = home / ".local/bin/agentreview"
        if cli_link.is_symlink() or cli_link.exists():
            actions.append(
                {"action": "remove_cli_link", "path": str(cli_link), "changed": True}
            )
            if not dry_run:
                cli_link.unlink(missing_ok=True)

    data_dir = agents.home()
    if purge and data_dir.exists():
        actions.append({"action": "purge_data", "path": str(data_dir), "changed": True})
        if not dry_run:
            shutil.rmtree(data_dir, ignore_errors=True)

    return {
        "ok": True,
        "dry_run": dry_run,
        "purge": purge,
        "actions": actions,
        "data_preserved": not purge,
        "data_dir": str(data_dir),
    }


def status(port: int = 7823) -> dict:
    home = _config_home()
    server_ok = False
    review_count = None
    with suppress(httpx.HTTPError, OSError, ValueError):
        r = httpx.get(
            f"http://127.0.0.1:{port}/api/reviews", timeout=2.0, trust_env=False
        )
        h = httpx.get(
            f"http://127.0.0.1:{port}/api/health", trust_env=False, timeout=2
        ).json()
        if r.status_code == 200 and isinstance(h, dict) and h.get("agentreview") == 4:
            server_ok = True
            review_count = len(r.json())

    soffice = shutil.which("soffice") or (
        "/Applications/LibreOffice.app/Contents/MacOS/soffice"
        if Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").exists()
        else None
    )

    from . import agents

    try:
        configured_agent = agents.settings()
    except (OSError, ValueError) as exc:
        configured_agent = {"error": str(exc)}

    return {
        "server": {
            "running": server_ok,
            "url": f"http://127.0.0.1:{port}",
            "reviews": review_count,
        },
        "agent": {
            "configured": configured_agent,
            "available": agents.available(),
        },
        "capabilities": {
            "pdf_and_images": True,
            "pptx_and_docx_render": bool(soffice),
            "pptx_structure": importlib.util.find_spec("pptx") is not None,
            "html_reports": browser_ready(),
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "desktop_app": (
                sys.platform == "darwin"
                and (
                    Path("/Applications/AgentReview.app").is_dir()
                    or (Path.home() / "Applications/AgentReview.app").is_dir()
                )
            ),
        },
        "integrations": {
            "agents_skill": (home / ".agents/skills/agentreview/SKILL.md").exists(),
            "claude_skill": (home / ".claude/skills/agentreview/SKILL.md").exists(),
            "cursor_mcp": _has_claude_mcp(home / ".cursor/mcp.json"),
            "gemini_mcp": _has_claude_mcp(home / ".gemini/settings.json"),
            "claude_mcp": _has_claude_mcp(home / ".claude.json"),
            "codex_mcp": _has_codex_mcp(home / ".codex/config.toml"),
            "windsurf_mcp": _has_claude_mcp(home / ".codeium/windsurf/mcp_config.json"),
            "opencode_mcp": _has_opencode_mcp(home / ".config/opencode/opencode.json"),
        },
        "executable": _executable_path(),
    }


def install(target: str = "auto", dry_run: bool = False) -> dict:
    """Install AgentReview Skill and MCP server entries for detected coding agents."""
    home = _config_home()
    skill_text = _skill_source().read_text(encoding="utf-8")
    exe = _executable_path()
    actions: list[dict] = []

    def write_skill(dest: Path):
        changed = not dest.exists() or dest.read_text(encoding="utf-8") != skill_text
        actions.append({"action": "skill", "path": str(dest), "changed": changed})
        if not dry_run and changed:
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(dest, skill_text)

    # Universal ~/.agents/skills path (used by T3 Code, Codex, and OpenAgents)
    write_skill(home / ".agents/skills/agentreview/SKILL.md")

    want_claude = target in ("claude", "all") or (
        target == "auto"
        and ((home / ".claude").exists() or (home / ".claude.json").exists())
    )
    if want_claude:
        write_skill(home / ".claude/skills/agentreview/SKILL.md")
    for client, cfg in [
        ("claude", home / ".claude.json"),
        ("cursor", home / ".cursor/mcp.json"),
        ("gemini", home / ".gemini/settings.json"),
        ("windsurf", home / ".codeium/windsurf/mcp_config.json"),
    ]:
        auto = want_claude if client == "claude" else cfg.parent.is_dir()
        if target not in (client, "all") and not (target == "auto" and auto):
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
            if not isinstance(data, dict) or not isinstance(
                data.setdefault("mcpServers", {}), dict
            ):
                raise TypeError("expected an mcpServers object")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"无法合并 {cfg}: {exc}") from exc
        entry = {"command": exe, "args": ["mcp"]}
        if client == "claude":
            entry["type"] = "stdio"
        servers = data["mcpServers"]
        current = servers.get("agentreview", {})
        if not isinstance(current, dict) or "url" in current or "httpUrl" in current:
            raise ValueError(f"请检查已有的 agentreview 服务配置 {cfg}")
        entry = {**current, **entry}
        changed = current != entry
        actions.append(
            {"action": client + "_mcp", "path": str(cfg), "changed": changed}
        )
        if changed and not dry_run:
            servers["agentreview"] = entry
            atomic_write(cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    oc_cfg = home / ".config/opencode/opencode.json"
    if target in ("opencode", "all") or (target == "auto" and oc_cfg.parent.is_dir()):
        try:
            data = json.loads(oc_cfg.read_text(encoding="utf-8")) if oc_cfg.exists() else {}
            if not isinstance(data, dict) or not isinstance(data.setdefault("mcp", {}), dict):
                raise TypeError("expected an mcp object")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"无法合并 {oc_cfg}: {exc}") from exc
        entry = {"type": "local", "command": [exe, "mcp"], "enabled": True}
        current = data["mcp"].get("agentreview", {})
        changed = current != entry
        actions.append({"action": "opencode_mcp", "path": str(oc_cfg), "changed": changed})
        if changed and not dry_run:
            data["mcp"]["agentreview"] = entry
            atomic_write(oc_cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    want_codex = target in ("codex", "all") or (
        target == "auto" and (home / ".codex").exists()
    )
    if want_codex:
        codex_cfg = home / ".codex/config.toml"
        existing = codex_cfg.read_text(encoding="utf-8") if codex_cfg.exists() else ""
        parsed = tomllib.loads(existing) if existing.strip() else {}
        current_codex = (parsed.get("mcp_servers") or {}).get("agentreview")
        already_exact = (
            isinstance(current_codex, dict)
            and current_codex.get("command") == exe
            and current_codex.get("args") == ["mcp"]
        )
        actions.append(
            {
                "action": "codex_mcp",
                "path": str(codex_cfg),
                "changed": not already_exact,
            }
        )
        if not dry_run and not already_exact:
            codex_cfg.parent.mkdir(parents=True, exist_ok=True)
            cmd_line = f"command = {json.dumps(exe, ensure_ascii=False)}"
            args_line = 'args = ["mcp"]'
            if current_codex is not None:
                sec_re = re.compile(
                    r'(?ms)^\[mcp_servers\.(?:agentreview|"agentreview")\]\s*(?:#[^\n]*)?\n.*?(?=^\[|\Z)'
                )
                m = sec_re.search(existing)
                if m:
                    section = m.group(0)
                    if re.search(r"(?m)^\s*command\s*=", section):
                        section = re.sub(
                            r"(?m)^(\s*)command\s*=.*$",
                            lambda _: cmd_line,
                            section,
                            count=1,
                        )
                    else:
                        section = section.rstrip("\n") + "\n" + cmd_line + "\n"
                    if re.search(r"(?m)^\s*args\s*=", section):
                        section = re.sub(
                            r"(?m)^(\s*)args\s*=.*$",
                            lambda _: args_line,
                            section,
                            count=1,
                        )
                    else:
                        section = section.rstrip("\n") + "\n" + args_line + "\n"
                    merged = existing[: m.start()] + section + existing[m.end() :]
                else:
                    raise ValueError(
                        f"无法定位 {codex_cfg} 中的 [mcp_servers.agentreview] 区块，请手动更新 command"
                    )
            else:
                block = f"[mcp_servers.agentreview]\n{cmd_line}\n{args_line}\n"
                prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
                merged = prefix + block
            tomllib.loads(merged)
            atomic_write(codex_cfg, merged)

    return {
        "dry_run": dry_run,
        "target": target,
        "executable": exe,
        "actions": actions,
        "generic_mcp_config": {
            "mcpServers": {
                "agentreview": {
                    "command": exe,
                    "args": ["mcp"],
                }
            }
        },
        "next": "Reload your agent, then call review_present or run agentreview present FILE. The viewer starts on demand.",
    }


def doctor(port: int = 7823) -> dict:
    """Run comprehensive local diagnostics for AgentReview."""
    from . import agents, discovery

    st = status(port=port)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, fix: str | None = None):
        item = {"name": name, "ok": ok, "detail": detail}
        if fix and not ok:
            item["fix"] = fix
        checks.append(item)

    add(
        "python",
        sys.version_info >= (3, 11),
        f"Python {sys.version.split()[0]} ({sys.executable})",
    )
    add(
        "server",
        st["server"]["running"],
        f"运行中 ({st['server']['url']}，{st['server']['reviews']} 条记录)"
        if st["server"]["running"]
        else f"未运行（按需自动启动于 {st['server']['url']}）",
        "运行 agentreview serve 或 agentreview desktop 启动",
    )

    db_file = agents.home() / "review.db"
    if db_file.exists():
        wal_ok = False
        db_msg = "无法读取数据库"
        with suppress(sqlite3.Error):
            con = sqlite3.connect(db_file, timeout=3)
            try:
                mode = con.execute("PRAGMA journal_mode").fetchone()[0]
                cnt = con.execute("SELECT count(*) FROM reviews").fetchone()[0]
                wal_ok = True
                db_msg = f"{db_file}（{cnt} 条审阅，mode={mode}）"
            finally:
                con.close()
        add("database", wal_ok, db_msg)
    else:
        add("database", True, f"尚未初始化（首次使用时创建于 {db_file}）")

    ff = shutil.which("ffmpeg")
    add(
        "ffmpeg",
        bool(ff),
        ff or "未安装（选区录屏将保存原始 .mov，无法抽关键帧）",
        "brew install ffmpeg",
    )
    add(
        "libreoffice",
        st["capabilities"]["pptx_and_docx_render"],
        "已就绪（支持 PPTX / DOCX 审阅）"
        if st["capabilities"]["pptx_and_docx_render"]
        else "未安装（仅影响 PPTX / DOCX，桌面批注不受影响）",
        "brew install --cask libreoffice",
    )
    add(
        "browser",
        st["capabilities"]["html_reports"],
        "已就绪（支持 HTML 与动态网页批注）"
        if st["capabilities"]["html_reports"]
        else "未检测到 Chrome / Playwright Chromium",
        "uv run playwright install chromium",
    )

    if sys.platform == "darwin":
        bundle = Path("/Applications/AgentReview.app")
        if not bundle.is_dir():
            bundle = Path.home() / "Applications/AgentReview.app"
        binary = bundle / "Contents/MacOS/AgentReview"
        if binary.is_file():
            try:
                # Run --check-out via LaunchServices so macOS TCC reports AgentReview.app's
                # own Screen Recording / Accessibility grants instead of the parent terminal's.
                info = None
                with tempfile.TemporaryDirectory() as td:
                    out_file = Path(td) / "check.json"
                    res = subprocess.run(
                        [
                            "/usr/bin/open",
                            "-W",
                            "-n",
                            "-g",
                            str(bundle),
                            "--args",
                            "--check-out",
                            str(out_file),
                        ],
                        capture_output=True,
                        timeout=6,
                        check=False,
                    )
                    if res.returncode == 0 and out_file.is_file():
                        info = json.loads(out_file.read_text(encoding="utf-8"))
                if info is None:
                    info = json.loads(
                        subprocess.check_output([str(binary), "--check"], timeout=5)
                    )
                add(
                    "mac_app",
                    True,
                    f"{bundle}（检测到 {info.get('displays', 1)} 块显示器）",
                )
                dr = subprocess.run(
                    ["/usr/bin/codesign", "-d", "-r", "-", str(bundle)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5,
                )
                dr_out = (dr.stdout or "") + (dr.stderr or "")
                stable_sig = "certificate leaf" in dr_out or "anchor apple" in dr_out
                add(
                    "signing",
                    stable_sig,
                    "持久化签名（更新重编后自动保留系统权限）"
                    if stable_sig
                    else "临时签名 (ad-hoc)，原生代码重编后需重授权限",
                    "运行 agentreview setup-signing 创建本机持久化证书（只需一次）",
                )
                add(
                    "screen_recording",
                    bool(info.get("screen")),
                    "已授权" if info.get("screen") else "未授权（截图与录屏需要此权限）",
                    "系统设置 → 隐私与安全性 → 录屏与系统录音 → 开启 AgentReview",
                )
                add(
                    "accessibility",
                    bool(info.get("accessibility")),
                    "已授权"
                    if info.get("accessibility")
                    else "未授权（点选元素、抓 URL 与悬浮条吸附需要此权限）",
                    "系统设置 → 隐私与安全性 → 辅助功能 → 开启 AgentReview",
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                add("mac_app", False, f"自检失败：{exc}", "运行 agentreview desktop 重建")
        else:
            clt = subprocess.run(
                ["/usr/bin/xcode-select", "-p"], capture_output=True, check=False
            )
            add(
                "xcode_clt",
                clt.returncode == 0,
                "已安装 Xcode Command Line Tools"
                if clt.returncode == 0
                else "未安装 Xcode Command Line Tools（首次编译 Mac 客户端需要 clang）",
                "xcode-select --install",
            )
            add(
                "mac_app",
                False,
                "尚未构建 AgentReview.app",
                "运行 agentreview desktop 自动编译安装",
            )

    detected = discovery.scan()
    add(
        "agents",
        bool(detected),
        "、".join(f"{r['name']}({r['mode']})" for r in detected)
        if detected
        else "未检测到已知本机 Coding Agent（可使用手动复制 Markdown 模式）",
    )
    cfg = st["agent"]["configured"]
    add(
        "receiver",
        "error" not in cfg,
        f"当前配置：{cfg.get('agent', 'auto')}"
        + (f" ({cfg.get('session_id', '')[-8:]})" if cfg.get("session_id") else ""),
    )

    passed = sum(1 for c in checks if c["ok"])
    return {
        "ok": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "integrations": st["integrations"],
    }

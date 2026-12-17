"""Cross-agent installer and environment diagnostics for AgentReview."""

import importlib.util
import json
import os
import shutil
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
    for candidate in (
        here / "SKILL.md",
        here.parent / "skills" / "agentreview" / "SKILL.md",
    ):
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


def status(port: int = 7823) -> dict:
    home = _config_home()
    server_ok = False
    review_count = None
    with suppress(httpx.HTTPError, OSError, ValueError):
        r = httpx.get(
            f"http://127.0.0.1:{port}/api/reviews", timeout=2.0, trust_env=False
        )
        if r.status_code == 200 and httpx.get(
            f"http://127.0.0.1:{port}/api/health", trust_env=False, timeout=2
        ).json() == {"agentreview": 4}:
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

    want_codex = target in ("codex", "all") or (
        target == "auto" and (home / ".codex").exists()
    )
    if want_codex:
        codex_cfg = home / ".codex/config.toml"
        existing = codex_cfg.read_text(encoding="utf-8") if codex_cfg.exists() else ""
        already = "agentreview" in tomllib.loads(existing).get("mcp_servers", {})
        actions.append(
            {"action": "codex_mcp", "path": str(codex_cfg), "changed": not already}
        )
        if not dry_run and not already:
            codex_cfg.parent.mkdir(parents=True, exist_ok=True)
            block = (
                "\n[mcp_servers.agentreview]\n"
                f"command = {json.dumps(exe, ensure_ascii=False)}\n"
                'args = ["mcp"]\n'
            )
            prefix = existing.rstrip() + "\n" if existing.strip() else ""
            merged = prefix + block.lstrip("\n")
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

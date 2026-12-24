"""Cross-agent installer and environment diagnostics for AgentReview."""

import importlib.util
import json
import os
import plistlib
import re
import shutil
import site
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tomllib
from contextlib import suppress
from pathlib import Path

import httpx

from .tool_paths import find_tool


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
    from .standalone import app_path

    if app := app_path():
        return str(app / "Contents/Helpers/agentreview")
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


EXTRA_PACKAGES: dict[str, list[str]] = {
    "docs": ["pypdfium2>=4.30", "python-pptx>=1.0"],
    "web": ["playwright>=1.45"],
}


def extras_status() -> dict[str, bool]:
    """Report availability of optional document/web/media extensions."""
    soffice = (
        shutil.which("soffice")
        or (
            "/Applications/LibreOffice.app/Contents/MacOS/soffice"
            if Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").exists()
            else None
        )
    )
    return {
        "docs": importlib.util.find_spec("pypdfium2") is not None
        and importlib.util.find_spec("pptx") is not None,
        "web": importlib.util.find_spec("playwright") is not None,
        "ffmpeg": bool(find_tool("ffmpeg")),
        "libreoffice": bool(soffice),
    }


def _find_uv_binary() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    for cand in (
        Path.home() / ".local/bin/uv",
        Path.home() / ".cargo/bin/uv",
        Path("/opt/homebrew/bin/uv"),
        Path("/usr/local/bin/uv"),
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def install_extras(extra: str) -> dict:
    from .updater import _update_lock
    with _update_lock():
        return _install_extras(extra)


def _install_extras(extra: str) -> dict:
    """Install optional [docs], [web], or [all] extensions into the active environment."""
    key = (extra or "").strip().lower()
    if key not in ("docs", "web", "all"):
        raise ValueError(f"不支持的可选扩展：{extra}（可选 docs / web / all）")

    wanted_keys = ("docs", "web") if key == "all" else (key,)
    cur = extras_status()
    if all(cur.get(k) for k in wanted_keys):
        return {
            "ok": True,
            "extra": key,
            "already_installed": True,
            "extras": cur,
        }

    pkgs: list[str] = []
    for k in wanted_keys:
        pkgs.extend(EXTRA_PACKAGES[k])

    from .standalone import app_path, install_extensions

    uv = _find_uv_binary()
    if app := app_path():
        return install_extensions(app, key, cur, uv)
    repo_root = Path(__file__).resolve().parent.parent
    is_checkout = (repo_root / "pyproject.toml").is_file() and (
        repo_root / "uv.lock"
    ).is_file()
    in_dev = importlib.util.find_spec("pytest") is not None

    if uv and is_checkout and not in_dev and (repo_root / ".venv").resolve() == Path(sys.prefix).resolve():
        # Union currently installed extras so `uv sync` never removes an already-installed extra.
        union_keys = sorted({*wanted_keys, *(k for k in ("docs", "web") if cur.get(k))})
        cmd = [uv, "sync", "--frozen", "--no-dev"]
        for uk in union_keys:
            cmd.extend(["--extra", uk])
        res = subprocess.run(
            cmd, cwd=repo_root, capture_output=True, text=True, timeout=180, check=False, env={**os.environ,"UV_PROJECT_ENVIRONMENT":sys.prefix}
        )
    elif uv:
        cmd = [uv, "pip", "install", "--python", sys.executable, *pkgs]
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=180, check=False
        )
    else:
        cmd = [sys.executable, "-m", "pip", "install", *pkgs]
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=180, check=False
        )

    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip().splitlines()
        detail = err[-1] if err else f"exit {res.returncode}"
        raise RuntimeError(f"安装 [{key}] 扩展失败：{detail}")

    importlib.invalidate_caches()
    updated = extras_status()
    return {
        "ok": all(updated.get(k) for k in wanted_keys),
        "extra": key,
        "already_installed": False,
        "packages": pkgs,
        "extras": updated,
    }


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


_CONFIG_LOCK = threading.RLock()


def _ours(entry):
    """Avoid repurposing or removing a remote server that happens to share the name."""
    if not isinstance(entry, dict) or "url" in entry or "httpUrl" in entry:
        return False
    cmd = entry.get("command")
    args = entry.get("args")
    if isinstance(cmd, list) and cmd:
        cmd, args = cmd[0], cmd[1:]
    return isinstance(cmd, str) and Path(cmd).name in ("agentreview", "agentreview.exe") and args == ["mcp"]


def _remove_codex_section(text: str) -> tuple[str, bool]:
    parsed = tomllib.loads(text)
    servers = parsed.get("mcp_servers", {})
    if not _ours(servers.get("agentreview")):
        return text, False
    section = re.compile(
        r'(?ms)^\[mcp_servers\.(?:agentreview|"agentreview")(?:\.[^\]\n]+)?\][ \t]*(?:#[^\n]*)?\n.*?(?=^\[|\Z)'
    )
    updated = section.sub("", text)
    if updated == text:
        raise ValueError("无法安全定位 Codex 中的 AgentReview 配置")
    del servers["agentreview"]
    if not servers:
        parsed.pop("mcp_servers", None)
    after = tomllib.loads(updated)
    if after.get("mcp_servers") == {}:
        after.pop("mcp_servers")
    if parsed != after:
        raise ValueError("断开 AgentReview 会影响其他 Codex 配置，已保留原文件")
    return updated, True


def _write_configs(changes):
    """Validate every host before writing and restore earlier files on a write failure."""
    saved = []
    try:
        for path, content in changes:
            previous = path.read_text(encoding="utf-8") if path.exists() else None
            atomic_write(path, content)
            saved.append((path, previous))
    except OSError:
        for path, previous in reversed(saved):
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, previous)
        raise


def _owned_skill(dest: Path) -> bool:
    return dest.is_file() and re.search(
        r"(?m)^name:[ \t]*agentreview[ \t]*$", dest.read_text(encoding="utf-8")[:1024]
    ) is not None


def disconnect(target: str, dry_run: bool = False) -> dict:
    """Surgically remove AgentReview integration for one host without touching other entries."""
    home = _config_home()
    actions: list[dict] = []

    def rm_skill(dest: Path):
        link = dest.parent if dest.parent.is_symlink() else dest
        # A shared skills directory can itself be linked into a source checkout.
        shared = any(parent.is_symlink() for parent in (dest.parents[1], dest.parents[2]))
        existed = not shared and (link.is_symlink() or _owned_skill(dest))
        actions.append({"action": "remove_skill", "path": str(link), "changed": existed})
        if existed and not dry_run:
            link.unlink(missing_ok=True)
            if link == dest:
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
        changed = isinstance(servers, dict) and _ours(servers.get("agentreview"))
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
                changed = isinstance(mcp_map, dict) and _ours(mcp_map.get("agentreview"))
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


def _app_locations(home):
    paths = [home / "Applications/AgentReview.app"]
    if home == Path.home() and sys.platform == "darwin" and not os.getenv("AGENTREVIEW_CONFIG_HOME"):
        paths.insert(0, Path("/Applications/AgentReview.app"))
    return paths


def _owned_app(path):
    if path.is_symlink() or not path.is_dir():
        return False
    with suppress(OSError, ValueError, plistlib.InvalidFileException):
        meta = plistlib.loads((path / "Contents/Info.plist").read_bytes())
        return isinstance(meta, dict) and (
            meta.get("CFBundleIdentifier") == "local.agentreview.desktop"
            and meta.get("CFBundleExecutable") == "AgentReview"
        )
    return False


def _purge_paths(root: Path, *, native=False):
    """Enumerate our files. Never recursively delete a caller-supplied home."""
    if not root.is_dir() or root.is_symlink():
        return
    names = (
        {"queue.json", "draft.json", "desktop.lock"} if native else
        {"agent.json", "sessions.json", "sessions.lock", "review.db", "review.db-wal",
         "review.db-journal", "review.db-shm", "service.log", "rpc.key", "update_cache.json",
         "update.lock", "retention.json", "prefs.json", "active_review.json"}
    )
    for child in root.iterdir():
        if child.is_symlink():
            continue
        if child.is_file() and (
            child.name in names
            or (not native and re.fullmatch(r"submit-[0-9a-f]\.lock", child.name))
            or (native and re.fullmatch(r"[0-9a-fA-F-]{36}\.(mov|mp4)", child.name))
        ):
            yield child
        elif child.is_dir():
            if native and child.name=="queue-recovery":
                for directory in child.iterdir():
                    if (directory.is_symlink() or not directory.is_dir()
                            or not re.fullmatch(r"[0-9a-fA-F-]{36}", directory.name)):
                        continue
                    for entry in directory.iterdir():
                        if (not entry.is_symlink() and entry.is_file() and
                                (entry.name=="queue.json" or re.fullmatch(r"[0-9a-fA-F-]{36}\.png",entry.name))):
                            yield entry
                continue
            pattern = {"queue-media": r"[0-9a-fA-F-]{32,36}\.png"} if native else {
                "artifacts": r"[a-f0-9]{32}", "pair": r"[a-f0-9]{48}\.(code|used)"
            }
            if child.name not in pattern:
                continue
            for entry in child.iterdir():
                if not entry.is_symlink() and re.fullmatch(pattern[child.name],entry.name):
                    yield entry


def _unload_legacy_service(home, actions, dry_run):
    path = home / "Library/LaunchAgents/local.agentreview.server.plist"
    if not path.is_file() or path.is_symlink():
        return
    meta = plistlib.loads(path.read_bytes())
    args = meta.get("ProgramArguments") or []
    if (meta.get("Label") != "local.agentreview.server" or len(args) < 2 or
        Path(args[0]).name != "agentreview" or args[1] != "serve"):
        return
    actions.append({"action":"remove_launch_agent","path":str(path),"changed":True})
    if dry_run:
        return
    if sys.platform == "darwin" and home == Path.home() and not os.getenv("AGENTREVIEW_CONFIG_HOME"):
        service = f"gui/{os.getuid()}/local.agentreview.server"
        if not subprocess.run(["/bin/launchctl","print",service],capture_output=True,timeout=5,check=False).returncode:
            subprocess.run(["/bin/launchctl","bootout",service],check=True,timeout=15)
    path.unlink()


def uninstall(
    *, purge: bool = False, dry_run: bool = False, remove_app: bool = True,
    reset_permissions: bool = False, remove_signing: bool = False,
) -> dict:
    """Remove owned components only. Keychain and privacy changes require explicit flags."""
    from . import agents

    home = _config_home()
    data_dir = agents.home()
    raw = Path(os.getenv("AGENTREVIEW_HOME", "~/.agentreview")).expanduser()
    if purge and (raw.is_symlink() or data_dir in {home.resolve(), Path.home().resolve(),
                     Path.cwd().resolve(),Path(data_dir.anchor),Path(tempfile.gettempdir()).resolve()}):
        raise ValueError("数据目录为链接或共享目录，无法安全清理")
    actions = []
    system = sys.platform == "darwin" and home == Path.home() and not os.getenv("AGENTREVIEW_CONFIG_HOME")
    if not remove_app and (reset_permissions or remove_signing):
        raise ValueError("--keep-app 不能与系统权限或签名清理同时使用")
    if (reset_permissions or remove_signing) and not system:
        raise ValueError("仅支持当前 macOS 用户的系统权限与本地签名")
    if remove_app:
        apps = [path for path in _app_locations(home) if _owned_app(path)]
        if system and not dry_run and apps:
            from .desktop import _lock_held

            if _lock_held():
                raise ValueError("请先从菜单栏退出 AgentReview，避免中断录制或丢失待发批注")
        _unload_legacy_service(home, actions, dry_run)
        if not dry_run and home == Path.home() and not os.getenv("AGENTREVIEW_HOME"):
            from .cli import PORT, _stop_outdated_server
            _stop_outdated_server(PORT)
        if reset_permissions:
            actions.append({"action":"reset_permissions","changed":True})
            if not dry_run:
                subprocess.run(["/usr/bin/tccutil","reset","All","local.agentreview.desktop"],
                               check=True,timeout=10)
        if remove_signing:
            from .desktop import LOCAL_SIGNING_CERT
            actions.append({"action":"remove_local_signer","changed": True})
            if not dry_run:
                # Never select a Developer ID, imported signing identity or system keychain.
                chain = str(home / "Library/Keychains/login.keychain-db")
                result = subprocess.run(
                    ["/usr/bin/security","find-certificate","-a","-Z","-c",LOCAL_SIGNING_CERT,chain],
                    capture_output=True,text=True,check=True,timeout=10)
                hashes = re.findall(r"SHA-256 hash: ([A-Fa-f0-9]{64})", result.stdout)
                if len(hashes) != 1 or f'"alis"<blob>="{LOCAL_SIGNING_CERT}"' not in result.stdout:
                    raise ValueError("未找到唯一的 AgentReview 本地签名证书，已保留钥匙串")
                subprocess.run(["/usr/bin/security","delete-identity","-t","-Z",hashes[0],chain],
                               check=True, timeout=25)
        for app_path in apps:
            actions.append({"action": "remove_app", "path": str(app_path), "changed": True})
            if not dry_run:
                shutil.rmtree(app_path)
        cli_link = home / ".local/bin/agentreview"
        if cli_link.is_symlink() and cli_link.resolve() == Path(_executable_path()).resolve():
            actions.append({"action":"remove_cli_link","path":str(cli_link),"changed":True})
            if not dry_run:
                cli_link.unlink()

    res = disconnect("all", dry_run=dry_run)
    actions.extend(res["actions"])
    if purge:
        roots = [(data_dir,False)]
        if os.environ.get("AGENTREVIEW_HOME"):
            roots.insert(0,(data_dir,True))
        if not os.environ.get("AGENTREVIEW_HOME"):
            roots.append((home / "Library/Application Support/AgentReview",True))
        for root,native in roots:
            paths = list(_purge_paths(root,native=native))
            if not paths:
                continue
            actions.append({"action":"purge_queue" if native else "purge_data",
                            "path":str(root),"changed": True,"count":len(paths)})
            if not dry_run:
                for path in paths:
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
                for directory in {path.parent for path in paths} | {root}:
                    if directory != root:
                        with suppress(OSError):
                            directory.rmdir()
                with suppress(OSError):
                    root.rmdir()
        if system and remove_app and not os.environ.get("AGENTREVIEW_HOME"):
            prefs = home / "Library/Preferences/local.agentreview.desktop.plist"
            if prefs.exists() and not prefs.is_symlink():
                actions.append({"action":"clear_preferences","path":str(prefs),"changed":True})
                if not dry_run:
                    subprocess.run(["/usr/bin/defaults","delete","local.agentreview.desktop"],check=True,timeout=5)
    return {"ok":True, "dry_run":dry_run, "purge":purge, "actions":actions,
            "data_preserved": not purge or dry_run, "data_dir":str(data_dir)}


def status(port: int = 7823) -> dict:
    from . import access, native_pdf

    home = _config_home()
    server_ok = False
    review_count = None
    conflict = False
    pdf_ready = importlib.util.find_spec("pypdfium2") is not None or bool(native_pdf.helper())
    with suppress(httpx.HTTPError, OSError, ValueError):
        health = httpx.get(f"http://127.0.0.1:{port}/api/health",trust_env=False,timeout=2)
        conflict = True
        h = health.json()
        if isinstance(h,dict) and h.get("agentreview") == 4 and h.get("rpc") == access.RPC_VERSION:
            with access.client(port,timeout=2) as reader:
                r = reader.get("/api/reviews?all=1")
            if r.status_code == 200:
                review_count = len(r.json())
                server_ok, conflict = True,False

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
            "conflict":conflict,
            "url": f"http://127.0.0.1:{port}",
            "reviews": review_count,
        },
        "agent": {
            "configured": configured_agent,
            "available": agents.available(),
        },
        "capabilities": {
            "images": True,
            "pdf_and_images": pdf_ready,
            "pptx_and_docx_render": bool(soffice) and pdf_ready,
            "pptx_structure": importlib.util.find_spec("pptx") is not None,
            "html_reports": browser_ready(),
            "ffmpeg": bool(find_tool("ffmpeg")),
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
    with _CONFIG_LOCK:
        return _install(target, dry_run)


def _install(target, dry_run):
    """Install AgentReview Skill and MCP server entries for detected coding agents."""
    home = _config_home()
    skill_text = _skill_source().read_text(encoding="utf-8")
    exe = _executable_path()
    actions: list[dict] = []

    changes = []

    def write_skill(dest: Path):
        if any(parent.is_symlink() for parent in (dest, *dest.parents[:3])):
            actions.append({"action": "keep_linked_skill", "path": str(dest), "changed": False})
            return
        if dest.exists() and not _owned_skill(dest):
            raise ValueError(f"已保留同名的其他 Skill 文件 {dest}")
        changed = not dest.exists() or dest.read_text(encoding="utf-8") != skill_text
        actions.append({"action": "skill", "path": str(dest), "changed": changed})
        if not dry_run and changed:
            changes.append((dest, skill_text))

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
        if current != {} and not _ours(current):
            raise ValueError(f"请检查已有的 agentreview 服务配置 {cfg}")
        entry = {**current, **entry}
        changed = current != entry
        actions.append(
            {"action": client + "_mcp", "path": str(cfg), "changed": changed}
        )
        if changed and not dry_run:
            servers["agentreview"] = entry
            changes.append((cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n"))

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
        if current != {} and not _ours(current):
            raise ValueError(f"请检查已有的 agentreview 服务配置 {oc_cfg}")
        entry = {**current, **entry}
        changed = current != entry
        actions.append({"action": "opencode_mcp", "path": str(oc_cfg), "changed": changed})
        if changed and not dry_run:
            data["mcp"]["agentreview"] = entry
            changes.append((oc_cfg, json.dumps(data, ensure_ascii=False, indent=2) + "\n"))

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
        if current_codex is not None and not _ours(current_codex):
            raise ValueError(f"请检查已有的 agentreview 服务配置 {codex_cfg}")
        if not already_exact:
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
            changes.append((codex_cfg, merged))

    if not dry_run:
        _write_configs(changes)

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
    from . import agents, discovery, standalone

    st = status(port=port)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, fix: str | None = None):
        optional = name in {
            "ffmpeg", "docs_extra", "libreoffice", "browser", "xcode_clt",
            "agents", "accessibility", "screen_recording", "signing",
        }
        if name == "mac_app" and not ok and detail.startswith("尚未构建"):
            optional = True
        idle = name == "server" and not st["server"].get("conflict")
        level = "ready" if ok else "optional" if optional else "idle" if idle else "error"
        item = {"name": name, "ok": ok, "detail": detail, "level": level}
        if fix and not ok and level != "idle":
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
        else f"端口已被占用或本地服务版本不匹配（{st['server']['url']}）"
        if st["server"]["conflict"] else f"未运行（按需自动启动于 {st['server']['url']}）",
        "重启本次安装的服务，或为独立安装指定其他 AGENTREVIEW_PORT",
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

    ff = find_tool("ffmpeg")
    add(
        "ffmpeg",
        bool(ff),
        ff or "未安装（选区录屏将保存原始 .mov，无法抽关键帧）",
        "brew install ffmpeg",
    )
    has_docs_extra = (
        st["capabilities"]["pdf_and_images"] and st["capabilities"]["pptx_structure"]
    )
    add(
        "docs_extra",
        has_docs_extra,
        "已安装（支持 PDF / PPTX 结构解析）"
        if has_docs_extra
        else "未安装可选文档扩展（桌面批注不受影响；如需审阅 PDF/PPTX 请安装 [docs]）",
        "agentreview install-extras docs",
    )
    add(
        "libreoffice",
        st["capabilities"]["pptx_and_docx_render"],
        "已就绪（支持 PPTX / DOCX 审阅）"
        if st["capabilities"]["pptx_and_docx_render"]
        else "未安装（仅影响 PPTX / DOCX，桌面批注不受影响）",
        "brew install --cask libreoffice",
    )
    has_pw = importlib.util.find_spec("playwright") is not None
    add(
        "browser",
        st["capabilities"]["html_reports"],
        "已就绪（支持 HTML 与动态网页批注）"
        if st["capabilities"]["html_reports"]
        else (
            "未检测到 Chrome / Playwright Chromium（仅影响 HTML 与动态网页批注）"
            if has_pw
            else "未安装可选网页扩展 [web]（仅影响 HTML 与动态网页批注，桌面批注不受影响）"
        ),
        "uv run playwright install chromium" if has_pw else "agentreview install-extras web",
    )

    if sys.platform == "darwin":
        bundled = standalone.app_path()
        bundle = bundled or next((p for p in _app_locations(_config_home()) if _owned_app(p)),
                                 _config_home() / "Applications/AgentReview.app")
        binary = bundle / "Contents/MacOS/AgentReview"
        if binary.is_file() and _owned_app(bundle):
            try:
                from .desktop import check_bundle
                info = check_bundle(bundle)
                standalone_app = bool(bundled or "backend" in info)
                backend_ok = not standalone_app or info.get("backend") is True
                add(
                    "mac_app",
                    backend_ok,
                    f"{bundle}（检测到 {info.get('displays', 1)} 块显示器）" if backend_ok else "内置服务未通过自检",
                    "请重新下载独立版并替换应用",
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
                    "持久化签名（有助于保留授权）"
                    if stable_sig
                    else "临时签名（可选设置，更新后可能需要重新授权）",
                    "升级独立版后若授权失效，请在通用设置中选择「修复」" if standalone_app else
                    "可在首次授权前运行 agentreview setup-signing，完成后先重启应用",
                )
                add(
                    "screen_recording",
                    bool(info.get("screen")),
                    "已授权" if info.get("screen") else "未授权（截图与录屏需要此权限）",
                    "系统设置 → 隐私与安全性 → 录屏与系统录音 → 开启 AgentReview。开关已开但未生效时，在应用通用设置中点对应的「修复」",
                )
                add(
                    "accessibility",
                    bool(info.get("accessibility")),
                    "已授权"
                    if info.get("accessibility")
                    else "未授权（可选，仅影响元素识别、网址读取等增强功能）",
                    "系统设置 → 隐私与安全性 → 辅助功能 → 开启 AgentReview。开关已开但未生效时，在应用通用设置中点对应的「修复」",
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                add("mac_app", False, f"自检失败：{exc}", "请重新下载独立版并替换应用" if bundled else
                    "运行 agentreview desktop 重建")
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
        "ok": not any(c["level"] == "error" for c in checks),
        "optional": [c["name"] for c in checks if c["level"] == "optional"],
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "integrations": st["integrations"],
    }

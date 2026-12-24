"""Version check and Magpie-inspired self-update support for AgentReview."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager, suppress
from pathlib import Path

import httpx

from . import agents, install

DEFAULT_REPO = "vllbc/AgentReview"
CACHE_TTL_SECONDS = 6 * 3600
_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:([a-zA-Z]+)(\d*))?$")
_SAFE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]{1,24})?$")


def current_version() -> str:
    """Return the installed AgentReview version string."""
    # Editable checkouts can still expose metadata from an older wheel. Prefer
    # the adjacent project manifest when it exists so a rebuilt app cannot
    # silently carry the previous bundle version.
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    if pyproject.is_file():
        with suppress(OSError):
            m = re.search(
                r'^version\s*=\s*"([^"]+)"',
                pyproject.read_text(encoding="utf-8"),
                re.MULTILINE,
            )
            if m:
                return m.group(1)
    with suppress(importlib.metadata.PackageNotFoundError):
        return importlib.metadata.version("agentreview-local")
    return "0.8.0"


def parse_version(raw: str) -> tuple[int, int, int, int, int]:
    """Parse semver-like tag ('v0.4.1', '0.4.1b1') into a comparable tuple."""
    s = (raw or "").strip()
    m = _TAG_RE.match(s)
    if not m:
        nums = [int(x) for x in re.findall(r"\d+", s)[:3]]
        while len(nums) < 3:
            nums.append(0)
        return (nums[0], nums[1], nums[2], 1, 0)
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_kind = (m.group(4) or "").lower()
    pre_num = int(m.group(5) or 0)
    # Final release (1) sorts newer than any pre-release (0) of the same major.minor.patch
    is_final = 0 if pre_kind else 1
    rank = {"a": 1, "alpha": 1, "b": 2, "beta": 2, "rc": 3}.get(pre_kind, 0)
    return (major, minor, patch, is_final, rank * 1000 + pre_num)


def _repo_slug() -> str:
    raw = os.getenv("AGENTREVIEW_UPDATE_REPO", DEFAULT_REPO).strip()
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        return raw
    return DEFAULT_REPO


def detect_install() -> dict:
    """Detect how AgentReview was installed to choose a safe update strategy."""
    from .standalone import app_path

    if app_path():
        return {"install_kind": "standalone", "repo_dir": "", "dirty": False, "can_auto_update": False}
    pkg_root = Path(__file__).resolve().parent.parent
    exe = Path(sys.prefix)

    if (pkg_root / ".git").exists() and (pkg_root / "pyproject.toml").is_file():
        dirty = True
        with suppress(OSError, subprocess.SubprocessError):
            st = subprocess.run(
                ["git", "-C", str(pkg_root), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            dirty = st.returncode != 0 or bool(st.stdout.strip())
        return {
            "install_kind": "git_checkout",
            "repo_dir": str(pkg_root),
            "dirty": dirty,
            "can_auto_update": not dirty and bool(shutil.which("git")),
        }

    if "uv/tools/agentreview-local" in exe.as_posix():
        return {
            "install_kind": "uv_tool",
            "repo_dir": "",
            "dirty": False,
            "can_auto_update": bool(shutil.which("uv")),
        }

    return {
        "install_kind": "manual",
        "repo_dir": "",
        "dirty": False,
        "can_auto_update": False,
    }


def _cache_path() -> Path:
    return agents.home() / "update_cache.json"


def _load_cache(repo: str) -> dict | None:
    p = _cache_path()
    if not p.is_file():
        return None
    with suppress(OSError, ValueError):
        data = json.loads(p.read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and data.get("repo") == repo
            and (time.time() - float(data.get("checked_at", 0))) < CACHE_TTL_SECONDS
        ):
            return data
    return None


def _save_cache(payload: dict) -> None:
    p = _cache_path()
    with suppress(OSError):
        p.parent.mkdir(parents=True, exist_ok=True)
        install.atomic_write(p,json.dumps(payload, ensure_ascii=False))


def check_update(*, force: bool = False, repo: str | None = None) -> dict:
    """Check GitHub Releases for a newer AgentReview version (cached 6h)."""
    cur = current_version()
    slug = repo or _repo_slug()
    inst = detect_install()
    releases_fallback = f"https://github.com/{slug}/releases"

    cached = None if force else _load_cache(slug)
    if cached and cached.get("latest"):
        latest = str(cached["latest"])
        return {
            "current": cur,
            "latest": latest,
            "tag": cached.get("tag") or f"v{latest}",
            "has_update": parse_version(latest) > parse_version(cur),
            "release_url": cached.get("release_url") or releases_fallback,
            "notes": cached.get("notes") or "",
            "published_at": cached.get("published_at") or "",
            "checked_at": cached.get("checked_at") or 0,
            "cached": True,
            **inst,
        }

    api_url = f"https://api.github.com/repos/{slug}/releases/latest"
    web_latest_url = f"https://github.com/{slug}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"AgentReview/{cur}",
    }
    tag = ""
    release_url = releases_fallback
    notes = ""
    published_at = ""
    try:
        with httpx.Client(timeout=6.0, follow_redirects=True) as client:
            res = client.get(api_url, headers=headers)
        if res.status_code in (403, 429):
            # Fallback to github.com/releases/latest 302 Location (not subject to API 60/hr limit)
            with httpx.Client(timeout=6.0, follow_redirects=False) as client:
                redir = client.get(
                    web_latest_url, headers={"User-Agent": f"AgentReview/{cur}"}
                )
            loc = redir.headers.get("location", "")
            if redir.status_code in (301, 302, 303, 307, 308) and "/releases/tag/" in loc:
                tag = loc.rsplit("/releases/tag/", 1)[-1].split("?", 1)[0].strip()
                release_url = loc
            elif redir.status_code == 404:
                return {
                    "current": cur,
                    "latest": cur,
                    "has_update": False,
                    "release_url": releases_fallback,
                    "error": "未找到公开 Release（仓库可能尚未公开发布）",
                    **inst,
                }
            else:
                res.raise_for_status()
        elif res.status_code == 404:
            return {
                "current": cur,
                "latest": cur,
                "has_update": False,
                "release_url": releases_fallback,
                "error": "未找到公开 Release（仓库可能尚未公开发布）",
                **inst,
            }
        else:
            res.raise_for_status()
            rel = res.json()
            tag = str(rel.get("tag_name") or "").strip()
            release_url = str(rel.get("html_url") or releases_fallback)
            notes = str(rel.get("body") or "").strip()[:600]
            published_at = str(rel.get("published_at") or "")
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "current": cur,
            "latest": cur,
            "has_update": False,
            "release_url": releases_fallback,
            "error": f"检查更新失败：{str(exc)[:140]}",
            **inst,
        }

    latest = tag.lstrip("vV") or cur
    now = int(time.time())
    _save_cache(
        {
            "repo": slug,
            "tag": tag or f"v{latest}",
            "latest": latest,
            "release_url": release_url,
            "notes": notes,
            "published_at": published_at,
            "checked_at": now,
        }
    )
    return {
        "current": cur,
        "latest": latest,
        "tag": tag or f"v{latest}",
        "has_update": parse_version(latest) > parse_version(cur),
        "release_url": release_url,
        "notes": notes,
        "published_at": published_at,
        "checked_at": now,
        "cached": False,
        **inst,
    }


def _git(repo, *args, timeout=30):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True,
        text=True, timeout=timeout, env={**os.environ,"GIT_TERMINAL_PROMPT":"0"},
    ).stdout.strip()


def _check_origin(repo, slug):
    remote = _git(repo, "remote", "get-url", "origin").removesuffix("/").removesuffix(".git")
    roots = ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
    if remote.lower() not in {(prefix + slug).lower() for prefix in roots}:
        raise RuntimeError("更新源与 Git 仓库不一致，已保留当前版本。请核对 origin 和 AGENTREVIEW_UPDATE_REPO")


def _target_commit(repo, tag, slug):
    _check_origin(repo, slug)
    # A main-branch pull can install unreleased work newer than the selected tag.
    _git(repo, "fetch", "--no-tags", "origin", f"refs/tags/{tag}", timeout=100)
    revision = _git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    if not re.fullmatch("[0-9a-f]{40,64}", revision):
        raise RuntimeError("无法验证更新提交")
    project = tomllib.loads(_git(repo, "show", f"{revision}:pyproject.toml")).get("project", {})
    if project.get("name") != "agentreview-local" or project.get("version") != tag.removeprefix("v"):
        raise RuntimeError("发布标签与项目版本不一致，已取消升级")
    return revision


def _installed_extras():
    status = install.extras_status()
    return [name for name in ("docs", "web") if status[name]]


def _sync_checkout(repo, extras, python):
    uv = install._find_uv_binary()
    if uv:
        cmd = [uv,"sync","--frozen","--no-dev"]
        for extra in extras:
            cmd.extend(["--extra",extra])
        # Do not prune unrelated packages from a developer environment.
        if importlib.util.find_spec("pytest") is not None:
            cmd.append("--inexact")
    else:
        spec = ".[" + ",".join(extras) + "]" if extras else "."
        cmd = [str(python), "-m", "pip", "install", "-e", spec]
    subprocess.run(cmd,cwd=repo,check=True,capture_output=True,text=True,timeout=180,
                   env={**os.environ, "UV_PROJECT_ENVIRONMENT":str(repo / ".venv")})


def _check_new_install(python, version, extras):
    # The calling server still has the old modules in memory.
    script = """import sys
from importlib.metadata import version
from agentreview import cli, server, client, desktop
if version("agentreview-local") != sys.argv[1]:
    raise RuntimeError("new CLI version mismatch")
if "docs" in sys.argv[2:]:
    import pypdfium2, pptx
if "web" in sys.argv[2:]:
    import playwright.sync_api
"""
    subprocess.run([str(python), "-I", "-c", script, version, *extras],
                   check=True, capture_output=True, timeout=35)
    if sys.platform != "darwin":
        return False
    from .desktop import default_app_bundle
    bundle = default_app_bundle()
    if not bundle.exists():
        return False
    before = (bundle / "Contents/MacOS/AgentReview").stat().st_ino
    # New build() stages and verifies a replacement and reuses unchanged native code.
    subprocess.run([str(python), "-I", "-c", "from agentreview.desktop import build; build()"],
                   check=True,capture_output=True,timeout=150)
    return before != (bundle / "Contents/MacOS/AgentReview").stat().st_ino


def _upgrade_checkout(repo, tag, slug, extras):
    previous = _git(repo, "rev-parse", "HEAD")
    revision = _target_commit(repo, tag, slug)
    if _git(repo,"status","--porcelain") or _git(repo,"rev-parse","HEAD") != previous:
        raise RuntimeError("下载期间目录发生变化，请保存改动后再升级")
    env = repo / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if env.is_symlink() or not python.is_file() or Path(sys.prefix).resolve() != env.resolve():
        raise RuntimeError("当前安装没有独立的项目 .venv，已保留原环境，请手动升级")
    backup = Path(tempfile.mkdtemp(prefix=".agentreview-rollback-",dir=repo.parent))
    keep_backup = False
    try:
        # Never depend on the network or the availability of old wheels to recover.
        shutil.copytree(env, backup / "venv", symlinks=True)
        try:
            _git(repo,"merge","--ff-only",revision)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError("无法快进至所选版本，已保留本地分支") from exc
        if _git(repo, "rev-parse", "HEAD") != revision:
            raise RuntimeError("本地代码领先于所选版本，不执行降级")
        try:
            _sync_checkout(repo, extras, python)
            return _check_new_install(python, tag.removeprefix("v"), extras)
        except Exception as error:
            try:
                if _git(repo,"rev-parse","HEAD") != revision or _git(repo,"status","--porcelain"):
                    raise RuntimeError("更新期间文件已变动")
                _git(repo,"reset","--keep",previous)
                if env.exists():
                    env.rename(backup / "failed")
                (backup / "venv").rename(env)
            except Exception as recovery:
                keep_backup = True
                raise RuntimeError(f"更新中断，未覆盖新改动。原提交 {previous}，环境备份 {backup}") from recovery
            raise RuntimeError("更新或验证失败，已恢复原版代码和依赖。请检查网络、磁盘及签名后重试") from error
    finally:
        if not keep_backup:
            shutil.rmtree(backup, ignore_errors=True)


def _upgrade_tool(tag, slug, extras, cur):
    uv = install._find_uv_binary()
    if not uv:
        raise RuntimeError("未找到 uv 命令，请手动更新")
    def replace(target):
        url = f"git+https://github.com/{slug}.git@{target}"
        spec = "agentreview-local[" + ",".join(extras) + "] @ " + url if extras else url
        subprocess.run([uv,"tool","install","--force",spec],check=True,
                       capture_output=True,text=True,timeout=180)
    replace(tag)
    try:
        return _check_new_install(sys.executable,tag.removeprefix("v"),extras)
    except Exception as exc:
        try:
            replace("v"+cur)
            _check_new_install(sys.executable,cur,extras)
        except Exception as recovery:
            raise RuntimeError(f"更新验证失败，自动恢复未成功，请手动重装 v{cur}") from recovery
        raise RuntimeError(f"更新验证失败，已重新安装 v{cur}") from exc


@contextmanager
def _update_lock():
    home = agents.home()
    home.mkdir(mode=0o700, parents=True,exist_ok=True)
    with (home / "update.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("有其他更新或扩展安装正在进行，请稍后重试") from exc
        yield


def apply_update(target_tag: str | None = None) -> dict:
    with _update_lock():
        return _apply_update(target_tag)


def _apply_update(target_tag: str | None = None) -> dict:
    """Apply an available update safely based on the detected installation method."""
    cur = current_version()
    slug = _repo_slug()
    inst = detect_install()

    if target_tag is not None:
        target_tag = target_tag.strip()
        if not _SAFE_TAG_RE.fullmatch(target_tag):
            raise ValueError(f"非法版本标签: {target_tag}")
    else:
        info = check_update(force=True, repo=slug)
        if info.get("error"):
            raise RuntimeError(info["error"])
        if not info.get("has_update"):
            return {
                "ok": True,
                "already_latest": True,
                "current": cur,
                "updated_to": cur,
                "relaunch_required": False,
            }
        target_tag = str(info.get("tag") or f"v{info['latest']}")
        if not _SAFE_TAG_RE.fullmatch(target_tag):
            raise ValueError(f"非法版本标签: {target_tag}")

    kind = inst["install_kind"]
    if kind == "git_checkout" and inst["dirty"]:
        raise RuntimeError(
                "本地仓库存在未提交修改，为保护你的改动已中止自动更新，请手动 git pull 或打开发布页更新。"
            )
    if parse_version(target_tag) <= parse_version(cur):
        raise ValueError("更新目标必须高于当前版本")
    extras = _installed_extras()
    if kind == "git_checkout":
        rebuilt = _upgrade_checkout(Path(inst["repo_dir"]), target_tag,slug,extras)
    elif kind == "uv_tool":
        rebuilt = _upgrade_tool(target_tag,slug,extras,cur)
    else:
        raise RuntimeError(
            f"当前安装方式不支持原地自动更新，请访问 https://github.com/{slug}/releases 手动升级。"
        )

    with suppress(OSError):
        _cache_path().unlink(missing_ok=True)

    return {
        "ok": True,
        "already_latest": False,
        "previous": cur,
        "updated_to": target_tag.lstrip("vV"),
        "install_kind": kind,
        "rebuilt_app": rebuilt,
        "retained_extras": extras,
        "relaunch_required": sys.platform == "darwin",
    }

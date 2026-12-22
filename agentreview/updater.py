"""Version check and Magpie-inspired self-update support for AgentReview."""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import httpx

from . import agents

DEFAULT_REPO = "vllbc/AgentReview"
CACHE_TTL_SECONDS = 6 * 3600
_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:([a-zA-Z]+)(\d*))?$")
_SAFE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]{1,24})?$")


def current_version() -> str:
    """Return the installed AgentReview version string."""
    with suppress(importlib.metadata.PackageNotFoundError):
        return importlib.metadata.version("agentreview-local")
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
    return "0.5.0"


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
    pkg_root = Path(__file__).resolve().parent.parent
    exe = Path(sys.executable).resolve()

    if (pkg_root / ".git").exists() and (pkg_root / "pyproject.toml").is_file():
        dirty = False
        with suppress(OSError, subprocess.SubprocessError):
            st = subprocess.run(
                ["git", "-C", str(pkg_root), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            dirty = bool(st.stdout.strip())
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
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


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


def apply_update(target_tag: str | None = None) -> dict:
    """Apply an available update safely based on the detected installation method."""
    cur = current_version()
    slug = _repo_slug()
    inst = detect_install()

    if target_tag is not None:
        target_tag = target_tag.strip()
        if not _SAFE_TAG_RE.match(target_tag):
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
        if not _SAFE_TAG_RE.match(target_tag):
            raise ValueError(f"非法版本标签: {target_tag}")

    kind = inst["install_kind"]
    if kind == "git_checkout":
        if inst["dirty"]:
            raise RuntimeError(
                "本地仓库存在未提交修改，为保护你的改动已中止自动更新，请手动 git pull 或打开发布页更新。"
            )
        repo_dir = Path(inst["repo_dir"])
        subprocess.run(
            ["git", "-C", str(repo_dir), "fetch", "--tags", "origin"],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        pull = subprocess.run(
            ["git", "-C", str(repo_dir), "pull", "--ff-only"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if pull.returncode != 0:
            raise RuntimeError(
                f"无法快进更新本地分支：{(pull.stderr or pull.stdout).strip()[:200]}"
            )
        uv = shutil.which("uv")
        if uv:
            subprocess.run(
                [uv, "sync", "--frozen", "--no-dev"],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
        else:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", "-e", "."],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
    elif kind == "uv_tool":
        uv = shutil.which("uv")
        if not uv:
            raise RuntimeError("未找到 uv 命令，请手动更新")
        spec = f"git+https://github.com/{slug}.git@{target_tag}"
        subprocess.run(
            [uv, "tool", "install", "--force", spec],
            check=True,
            capture_output=True,
            text=True,
            timeout=150,
        )
    else:
        raise RuntimeError(
            f"当前安装方式不支持原地自动更新，请访问 https://github.com/{slug}/releases 手动升级。"
        )

    rebuilt = False
    if sys.platform == "darwin":
        from .desktop import build

        with suppress(RuntimeError, OSError, subprocess.SubprocessError):
            build(force=True)
            rebuilt = True

    with suppress(OSError):
        _cache_path().unlink(missing_ok=True)

    return {
        "ok": True,
        "already_latest": False,
        "previous": cur,
        "updated_to": target_tag.lstrip("vV"),
        "install_kind": kind,
        "rebuilt_app": rebuilt,
        "relaunch_required": sys.platform == "darwin",
    }

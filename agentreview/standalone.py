"""Launch a movable, read-only app backend, optionally with a private extension environment."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import runpy
import shutil
import stat
import subprocess
import sys
import time
import uuid
from contextlib import suppress
from pathlib import Path


def app_path() -> Path | None:
    """Both bundled Python and its versioned optional environment use the same CLI."""
    prefix = Path(sys.prefix).resolve()
    if prefix.parent.name == "Runtime":
        app = prefix.parents[3]
    elif (
        os.environ.get("AGENTREVIEW_APP")
        and (prefix / ".agentreview-extension").is_file()
    ):
        app = Path(os.environ["AGENTREVIEW_APP"])
    else:
        return None
    if (
        app.suffix == ".app"
        and (app / "Contents/Resources/Runtime/manifest.json").is_file()
    ):
        return app
    return None


def build_id(app: Path) -> str:
    """Invalidate extension wheels when a same-version bundle is rebuilt."""
    return hashlib.sha256(
        (app / "Contents/Resources/Runtime/manifest.json").read_bytes()
    ).hexdigest()


def runtime_id() -> dict[str, str] | None:
    """The service exposes no installation paths or extension names."""
    if app := app_path():
        return {
            "app": hashlib.sha256(os.fsencode(app.resolve())).hexdigest(),
            "environment": hashlib.sha256(
                os.fsencode(sys.prefix) + build_id(app).encode()
            ).hexdigest(),
        }
    return None


def _extension_root(app):
    from .agents import home

    manifest = json.loads(
        (app / "Contents/Resources/Runtime/manifest.json").read_text()
    )
    version = manifest["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]+)?", version):
        raise ValueError("安装包版本信息有误，请重新安装")
    return home() / "extensions" / f"{version}-{platform.machine()}"


def _private_dir(path):
    info = path.lstat()
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o022
    )


def selected_python(app):
    """Only environments created by this version's installer are selectable."""
    with suppress(OSError, ValueError, KeyError, TypeError):
        root = _extension_root(app)
        record = json.loads((root / "active.json").read_text())
        if not isinstance(record, dict) or record.get("build") != build_id(app):
            return None
        if not (
            re.fullmatch(r"[a-f0-9]{32}", record["env"])
            and _private_dir(root.parent)
            and _private_dir(root)
        ):
            return None
        folder = root / record["env"]
        python = folder / "bin/python"
        if not _private_dir(folder) or not os.access(python, os.X_OK):
            return None
        choice = (folder / ".agentreview-extension").read_text()
        if choice not in ("docs", "web", "all"):
            return None
        site = folder / "lib/python3.13/site-packages"
        modules = ["agentreview/standalone", "agentreview/cli", "agentreview/desktop"]
        if choice in ("docs", "all"):
            modules.extend(["pptx/__init__", "pypdfium2/__init__"])
        if choice in ("web", "all"):
            modules.append("playwright/__init__")
        if all((site / f"{name}.py").is_file() for name in modules):
            return python
    return None


def _reload_service(python, app):
    """Switch a warm service only when both the socket and the running app match."""
    import httpx

    from . import access, cli

    try:
        with access.client(cli.PORT, timeout=3) as client:
            info = client.get("/api/health").raise_for_status().json()
    except (FileNotFoundError, httpx.ConnectError):
        return False
    if not runtime_id() or info.get("runtime") != runtime_id():
        raise RuntimeError("本机服务使用了另一套环境。请先退出其他版本，再重试安装扩展")
    if not cli._stop_outdated_server(cli.PORT, expected=info):
        raise RuntimeError("本机服务正忙，已保留原环境，请稍后重试")
    result = subprocess.run(
        [
            python,
            "-I",
            "-B",
            "-c",
            "from agentreview.cli import ensure_server; ensure_server()",
        ],
        env={**os.environ, "AGENTREVIEW_APP": str(app)},
        capture_output=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("新服务未能启动，已保留原环境。请检查端口后重试")
    return True


def install_extensions(app: Path, extra: str, current: dict, uv: str | None):
    """Install into a new uv environment. Never write into the code-signed bundle."""
    if not uv:
        raise ValueError(
            "独立版只在安装扩展时需要 uv。安装 uv 后重试，截图和发送仍可使用。"
        )
    from .install import atomic_write

    keys = {extra, *(x for x in ("docs", "web") if current.get(x))}
    choice = "all" if "all" in keys or len(keys) > 1 else extra
    resources = app / "Contents/Resources/Runtime"
    lock = resources / f"{choice}.txt"
    (wheel,) = resources.glob("agentreview_local-*.whl")
    root = _extension_root(app)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (_private_dir(root.parent) and _private_dir(root)):
        raise ValueError("扩展目录权限不正确，请检查后重试")
    active = root / "active.json"
    if active.is_symlink():
        raise ValueError("扩展配置路径异常，已保留原环境")
    folder = root / uuid.uuid4().hex
    folder.mkdir(mode=0o700)
    python = str(folder / "bin/python")
    env = {
        **os.environ,
        "UV_PYTHON_INSTALL_DIR": str(root.parent / "python"),
        "AGENTREVIEW_APP": str(app),
    }
    env.pop("VIRTUAL_ENV", None)
    env.pop("PYTHONPATH", None)
    # Optional native extensions need their own interpreter outside the signed app.
    deadline = time.monotonic() + 900
    try:
        for cmd in (
            [
                uv,
                "venv",
                "--no-config",
                "--managed-python",
                "--python",
                "3.13",
                str(folder),
            ],
            [
                uv,
                "pip",
                "install",
                "--no-config",
                "--python",
                python,
                "--no-build",
                "--no-deps",
                "--require-hashes",
                "-r",
                str(lock),
            ],
            [
                uv,
                "pip",
                "install",
                "--no-config",
                "--python",
                python,
                "--no-deps",
                str(wheel),
            ],
        ):
            result = subprocess.run(
                cmd,
                env=env,
                cwd=root,
                capture_output=True,
                timeout=max(1, deadline - time.monotonic()),
                text=True,
                check=False,
            )
            if result.returncode:
                raise RuntimeError(
                    "安装扩展失败，已保留原环境。请检查网络和 uv 版本后重试"
                )
        code = "import json; from agentreview.install import extras_status; print(json.dumps(extras_status()))"
        probe = subprocess.run(
            [python, "-I", "-B", "-c", code],
            env=env,
            cwd=root,
            capture_output=True,
            timeout=18,
            check=True,
        )
        status = json.loads(probe.stdout)
        if not all(status.get(k) for k in ("docs", "web") if choice in ("all", k)):
            raise RuntimeError("扩展验证失败，已保留原环境")
        (folder / ".agentreview-extension").write_text(choice)
        previous = active.read_text() if active.exists() else None
        atomic_write(active, json.dumps({"env": folder.name, "build": build_id(app)}))
        try:
            if selected_python(app) != Path(python):
                raise RuntimeError("扩展环境不完整，已保留原环境")
            restarted = _reload_service(python, app)
        except BaseException:
            if previous is None:
                active.unlink(missing_ok=True)
            else:
                atomic_write(active, previous)
            raise
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise RuntimeError(
            "下载或验证扩展超时，已保留原环境。请检查网络后重试"
        ) from exc
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {
        "ok": True,
        "extra": extra,
        "extras": status,
        "already_installed": False,
        "service_restarted": restarted,
    }


def main():
    app = app_path()
    if not app or len(sys.argv) < 2 or sys.argv[1] not in ("cli", "desktop"):
        raise SystemExit("Invalid AgentReview launcher")
    module = "agentreview." + sys.argv.pop(1)
    if python := selected_python(app):
        os.environ["AGENTREVIEW_APP"] = str(app)
        os.execv(str(python), [str(python), "-I", "-B", "-m", module, *sys.argv[1:]])
    runpy.run_module(module, run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()

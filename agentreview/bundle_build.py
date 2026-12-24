"""Build-time only. Assemble the two relocatable CPython backends for the macOS DMG."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

PYTHON = "3.13.18"
BUILD = "20261215"
ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}


def _run(args, **kwargs):
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=600, check=False, **kwargs
    )
    if result.returncode:
        raise RuntimeError(
            f"{Path(args[0]).name} {args[1]} failed\n{result.stderr[-1600:]}"
        )
    return result.stdout


def _copy_python(src, prefix):
    """Omit compilers, test suites, Tk and package managers from the signed runtime."""
    if (src / "BUILD").read_text().strip() != BUILD:
        raise RuntimeError(
            f"需要 CPython {PYTHON} ({BUILD})，请使用发布流程指定的 uv 版本"
        )
    (prefix / "bin").mkdir(parents=True)
    shutil.copyfile(src / "bin/python3.13", prefix / "bin/python3")
    (prefix / "bin/python3").chmod(0o755)
    lib = prefix / "lib/python3.13"
    shutil.copytree(
        src / "lib/python3.13",
        lib,
        ignore=shutil.ignore_patterns(
            "__pycache__",
            "*.pyc",
            "idlelib",
            "tkinter",
            "turtledemo",
            "_tkinter.*",
            "ensurepip",
            "site-packages",
            "config-3.13-darwin",
            "_xxtest*",
            "xxsubtype*",
            "test",
            "tests",
            "EXTERNALLY-MANAGED",
        ),
    )
    # uv fills sysconfig with its installation prefix. Replace it with the live
    # location so moving the signed application cannot leak a builder's path.
    config = lib / "_sysconfigdata__darwin_darwin.py"
    data = config.read_text().replace(str(src), "@BUNDLE_PREFIX@")
    # CPython's upstream build variables can also refer to its temporary build
    # tree. No compiler or source tree is shipped in the standalone runtime.
    data = re.sub(
        r"/private/var/folders/[^/\s]+/[^/\s]+/T/[^/\s]+/Python-" + re.escape(PYTHON),
        "@BUNDLE_PREFIX@",
        data,
    )
    config.write_text(
        data
        + """
import sys
build_time_vars = {
    k: v.replace("@BUNDLE_PREFIX@", sys.prefix) if isinstance(v, str) else v
    for k, v in build_time_vars.items()
}
"""
    )
    (lib / "sitecustomize.py").write_text(
        "import sys\nsys.dont_write_bytecode = True\n"
    )
    return lib / "site-packages"


def _copy_wheel(wheel, site, prefix):
    with ZipFile(wheel) as z:
        for name in z.namelist():
            parts = Path(name).parts
            if (
                not parts
                or name.endswith("/")
                or ".." in parts
                or Path(name).is_absolute()
            ):
                continue
            if parts[0] == "agentreview" or parts[0].endswith(".dist-info"):
                dst = site / name
            elif parts[1:3] == ("data", "share"):
                dst = prefix.joinpath(*parts[2:])
            else:
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(z.read(name))
    if not (prefix / "share/agentreview/skills/agentreview/SKILL.md").is_file():
        raise RuntimeError("发布包缺少 AgentReview Skill")


def _sign(path, identity):
    cmd = ["/usr/bin/codesign", "--force", "-s", identity]
    if identity.startswith("Developer ID Application:"):
        cmd.extend(["--options", "runtime", "--timestamp"])
    subprocess.run([*cmd, str(path)], check=True, capture_output=True, timeout=25)


def embed(bundle: Path, *, universal: bool, identity: str, version: str):
    repo = Path(__file__).resolve().parent.parent
    uv = os.getenv("AGENTREVIEW_BUILD_UV") or shutil.which("uv")
    if not uv or not (repo / "uv.lock").is_file():
        raise ValueError("请在有 uv 和 uv.lock 的源码目录构建独立 DMG")
    if _run([uv, "--version"]).split()[:2] != ["uv", "0.14.0"]:
        raise ValueError(
            "独立包构建使用 uv 0.14.0，请设置 AGENTREVIEW_BUILD_UV 指向该版本"
        )
    arches = list(ARCH) if universal else [platform.machine()]
    runtime = bundle / "Contents/Resources/Runtime"
    runtime.mkdir(parents=True)
    helper = bundle / "Contents/Helpers/agentreview"
    helper.parent.mkdir()
    flags = [arg for arch in arches for arg in ("-arch", arch)]
    _run(
        [
            "/usr/bin/clang",
            "-Os",
            "-mmacosx-version-min=13.0",
            *flags,
            str(repo / "agentreview/Launcher.c"),
            "-o",
            str(helper),
        ]
    )
    pdf = helper.with_name("agentreview-pdf")
    _run(
        [
            "/usr/bin/clang",
            "-Os",
            "-fobjc-arc",
            "-mmacosx-version-min=13.0",
            *flags,
            "-framework",
            "PDFKit",
            "-framework",
            "ImageIO",
            "-framework",
            "CoreGraphics",
            "-framework",
            "Cocoa",
            str(repo / "agentreview/PDFProbe.m"),
            "-o",
            str(pdf),
        ]
    )
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        runtimes = Path(
            os.getenv("AGENTREVIEW_RUNTIME_CACHE") or work / "python"
        ).resolve()
        targets = {a: f"cpython-{PYTHON}-macos-{ARCH[a]}-none" for a in arches}
        env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(runtimes)}
        _run(
            [
                uv,
                "python",
                "install",
                "--no-bin",
                "--no-registry",
                "--install-dir",
                str(runtimes),
                *targets.values(),
            ],
            env=env,
            cwd=repo,
        )
        _run(
            [
                uv,
                "build",
                "--wheel",
                "--python",
                sys.executable,
                "--out-dir",
                str(work),
            ],
            cwd=repo,
            env=env,
        )
        (wheel,) = work.glob("agentreview_local-*.whl")
        if not wheel.name.startswith(f"agentreview_local-{version}-"):
            raise RuntimeError("后端 wheel 版本与应用不一致")
        shutil.copyfile(wheel, runtime / wheel.name)
        backend = hashlib.sha256(wheel.read_bytes())
        for key in ("core", "docs", "web", "all"):
            dest = (work if key == "core" else runtime) / f"{key}.txt"
            extras = [] if key == "core" else ["--extra", key]
            _run(
                [
                    uv,
                    "export",
                    "--frozen",
                    "--no-dev",
                    "--no-emit-project",
                    "--no-header",
                    *extras,
                    "-o",
                    str(dest),
                ],
                env=env,
                cwd=repo,
            )
            backend.update(dest.read_bytes())
        for arch, target in targets.items():
            prefix = runtime / arch
            site = _copy_python(runtimes / target, prefix)
            # Only the hash-pinned core wheels. No build scripts, host site packages or local .venv.
            _run(
                [
                    uv,
                    "pip",
                    "install",
                    "--no-config",
                    "--target",
                    str(site),
                    "--no-build",
                    "--no-deps",
                    "--require-hashes",
                    "--link-mode",
                    "copy",
                    "--python-platform",
                    ARCH[arch] + "-apple-darwin",
                    "--python-version",
                    PYTHON,
                    "-r",
                    str(work / "core.txt"),
                ],
                env=env,
                cwd=work,
            )
            shutil.rmtree(site / "bin", ignore_errors=True)
            (site / ".lock").unlink(missing_ok=True)
            _copy_wheel(wheel, site, prefix)
            for path in sorted(prefix.rglob("*")):
                if path.is_symlink():
                    raise RuntimeError(f"运行时中不允许链接到外部文件: {path.name}")
                if path.suffix in (".dylib", ".so"):
                    _sign(path, identity)
            _sign(prefix / "bin/python3", identity)
        _sign(helper, identity)
        _sign(pdf, identity)
    manifest = {
        "version": version,
        "python": PYTHON,
        "build": BUILD,
        "arches": arches,
        "backend": backend.hexdigest(),
    }
    (runtime / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))

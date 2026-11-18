"""macOS menu bar client. The native helper sends only confirmed selections via stdin."""

import base64
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw

from . import agents, live, messages
from .cli import ensure_server
from .server import Submission, submit


def send(data, tid):
    text = data["text"].strip()
    if not 0 < len(text) <= 4000:
        raise ValueError("请填写 1 至 4000 字批注")
    raw = base64.b64decode(data["png"], validate=True)
    with Image.open(io.BytesIO(raw)) as im:
        if im.format != "PNG" or im.width * im.height > 32_000_000:
            raise ValueError("请选择较小的截图")
        clean = io.BytesIO()
        im.convert("RGB").save(clean, "PNG")
    item = {
        k: data[k]
        for k in ("application", "window", "document", "screen_rect")
        if data.get(k)
    }
    item.update(type="desktop", box=[0, 0, 1, 1])
    rid = live.create_session("Desktop", tid, "desktop")
    live.annotate(rid, item, text, clean.getvalue())
    state = submit(rid, Submission(version=1, notify=bool(tid)))
    return {
        "id": rid,
        "delivery": state.get("delivery", "local"),
        "message": messages.desktop_message(rid, state["batch"]),
    }


def _render_app_icon(size: int) -> Image.Image:
    """Draw a crisp macOS squircle app icon matching the AgentReview brand."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    pad = int(size * 0.08)
    box = (pad, pad, size - pad, size - pad)
    radius = int((size - 2 * pad) * 0.225)

    draw.rounded_rectangle(box, radius=radius, fill=(20, 24, 38, 255))
    inset = max(1, size // 128)
    inner = (pad + inset, pad + inset, size - pad - inset, size - pad - inset)
    draw.rounded_rectangle(
        inner,
        radius=max(2, radius - 1),
        outline=(99, 130, 246, 70),
        width=max(1, size // 64),
    )

    d_l = int(size * 0.27)
    d_t = int(size * 0.22)
    d_r = int(size * 0.71)
    d_b = int(size * 0.78)
    draw.rounded_rectangle(
        (d_l, d_t, d_r, d_b),
        radius=max(3, int(size * 0.065)),
        fill=(255, 255, 255, 250),
    )

    lw = max(2, int(size * 0.042))
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.33), int(size * 0.62), int(size * 0.33) + lw),
        radius=lw // 2,
        fill=(24, 24, 27, 220),
    )
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.43), int(size * 0.56), int(size * 0.43) + lw),
        radius=lw // 2,
        fill=(148, 163, 184, 210),
    )
    bar_y = int(size * 0.69)
    bars = [
        (0.35, 0.56, (203, 213, 225, 255)),
        (0.45, 0.51, (37, 99, 235, 255)),
        (0.55, 0.59, (203, 213, 225, 255)),
    ]
    bw = max(2, int(size * 0.072))
    for bx_f, bt_f, col in bars:
        bx = int(size * bx_f)
        bt = int(size * bt_f)
        draw.rounded_rectangle(
            (bx, bt, bx + bw, bar_y), radius=max(1, bw // 4), fill=col
        )

    cx = int(size * 0.69)
    cy = int(size * 0.69)
    cr = int(size * 0.145)
    draw.ellipse(
        (cx - cr, cy - cr, cx + cr, cy + cr),
        fill=(37, 99, 235, 255),
        outline=(20, 24, 38, 255),
        width=max(2, size // 36),
    )
    ir = max(2, int(cr * 0.38))
    draw.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=(255, 255, 255, 255))
    return im


def _build_icns(dest_icns: Path):
    """Build macOS AppIcon.icns using iconutil."""
    dest_icns.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for s in (16, 32, 64, 128, 256, 512):
            _render_app_icon(s).save(iconset / f"icon_{s}x{s}.png", "PNG")
            _render_app_icon(s * 2).save(iconset / f"icon_{s}x{s}@2x.png", "PNG")
        subprocess.run(
            ["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(dest_icns)],
            check=True,
        )


def default_app_bundle() -> Path:
    apps = Path("/Applications")
    if apps.is_dir() and os.access(apps, os.W_OK):
        return apps / "AgentReview.app"
    user_apps = Path.home() / "Applications"
    user_apps.mkdir(parents=True, exist_ok=True)
    return user_apps / "AgentReview.app"


def build(app_dir: Path | None = None, *, force: bool = False):
    if sys.platform != "darwin":
        raise ValueError("桌面原型仅支持 macOS")
    bundle = app_dir or default_app_bundle()
    app = bundle / "Contents"
    binary = app / "MacOS/AgentReview"
    icns = app / "Resources/AppIcon.icns"
    src = Path(__file__).with_name("Desktop.m")
    binary.parent.mkdir(parents=True, exist_ok=True)
    need_build = (
        force
        or not binary.exists()
        or not icns.exists()
        or binary.stat().st_mtime_ns < src.stat().st_mtime_ns
    )
    if need_build:
        _build_icns(icns)
        (app / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleExecutable": "AgentReview",
                    "CFBundleIdentifier": "local.agentreview.desktop",
                    "CFBundleName": "AgentReview",
                    "CFBundleDisplayName": "AgentReview",
                    "CFBundleShortVersionString": "0.4.0",
                    "CFBundleVersion": "4",
                    "CFBundlePackageType": "APPL",
                    "CFBundleIconFile": "AppIcon",
                    "LSUIElement": True,
                    "NSHighResolutionCapable": True,
                    "ARPythonPath": sys.executable,
                }
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "AgentReview"
            subprocess.run(
                [
                    "/usr/bin/clang",
                    "-fobjc-arc",
                    "-framework",
                    "Cocoa",
                    "-framework",
                    "Carbon",
                    str(src),
                    "-o",
                    str(out),
                ],
                check=True,
            )
            shutil.copy2(out, binary)
            binary.chmod(0o755)
        subprocess.run(
            ["/usr/bin/codesign", "--force", "-s", "-", str(bundle)], check=True
        )
        lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        if Path(lsreg).is_file():
            subprocess.run(
                [lsreg, "-f", str(bundle)], check=False, capture_output=True
            )
    return binary


def build_dmg(output: Path | None = None) -> dict:
    """Package AgentReview.app into a standard macOS drag-to-Applications DMG."""
    if sys.platform != "darwin":
        raise ValueError("DMG 打包仅支持 macOS")
    out_path = (
        Path(output).expanduser().resolve()
        if output
        else (Path.cwd() / "dist/AgentReview-macOS.dmg").resolve()
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        app_bundle = stage / "AgentReview.app"
        build(app_dir=app_bundle, force=True)
        (stage / "Applications").symlink_to("/Applications")

        rw_dmg = Path(tmp) / "AgentReview-rw.dmg"
        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                "AgentReview",
                "-srcfolder",
                str(stage),
                "-ov",
                "-format",
                "UDRW",
                str(rw_dmg),
            ],
            check=True,
            capture_output=True,
        )

        mount_dir = Path(tmp) / "mnt"
        mount_dir.mkdir()
        attached = False
        try:
            subprocess.run(
                [
                    "/usr/bin/hdiutil",
                    "attach",
                    "-readwrite",
                    "-noverify",
                    "-noautoopen",
                    "-mountpoint",
                    str(mount_dir),
                    str(rw_dmg),
                ],
                check=True,
                capture_output=True,
            )
            attached = True
            icns_src = app_bundle / "Contents/Resources/AppIcon.icns"
            if icns_src.exists():
                shutil.copy2(icns_src, mount_dir / ".VolumeIcon.icns")
                subprocess.run(
                    [
                        "/usr/bin/SetFile",
                        "-c",
                        "icnC",
                        str(mount_dir / ".VolumeIcon.icns"),
                    ],
                    check=False,
                    capture_output=True,
                )
                subprocess.run(
                    ["/usr/bin/SetFile", "-a", "C", str(mount_dir)],
                    check=False,
                    capture_output=True,
                )
        finally:
            if attached:
                subprocess.run(
                    ["/usr/bin/hdiutil", "detach", str(mount_dir), "-quiet"],
                    check=False,
                    capture_output=True,
                )

        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "convert",
                str(rw_dmg),
                "-format",
                "UDZO",
                "-imagekey",
                "zlib-level=9",
                "-o",
                str(out_path),
            ],
            check=True,
            capture_output=True,
        )

    return {
        "dmg": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "app_bundle": "AgentReview.app",
    }


def _lock_held() -> bool:
    import fcntl

    lock_path = (
        Path.home() / "Library/Application Support/AgentReview/desktop.lock"
    )
    if not lock_path.exists():
        return False
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def launch(local=False, check=False):
    binary = build()
    bundle = binary.parents[2]
    if check:
        return json.loads(subprocess.check_output([binary, "--check"]))
    if _lock_held():
        raise ValueError("桌面批注已运行。切换会话前请从菜单栏退出 AgentReview。")
    env = dict(os.environ, AR_PYTHON=sys.executable)
    for key in ("AR_FIRST_RUN", "AR_MANUAL_ONLY"):
        env.pop(key, None)
    if local:
        env.pop("T3CODE_THREAD_ID", None)
    tid = agents.resolve(local)
    agents.check(tid)
    env["AR_TARGET"] = tid or ""
    env["AR_LABEL"] = agents.label(tid)
    if local:
        env["AR_MANUAL_ONLY"] = "1"
    elif not (agents.home() / "agent.json").exists():
        env["AR_FIRST_RUN"] = "1"
    ensure_server()
    with tempfile.TemporaryDirectory() as tmp:
        ready = Path(tmp) / "ready"
        # Launch via LaunchServices (`open`) so macOS TCC attributes Screen Recording
        # and Accessibility permissions to AgentReview.app itself, not the parent terminal/T3.
        cmd = ["/usr/bin/open", "-n", "-g", str(bundle)]
        for k in (
            "AR_PYTHON",
            "AR_TARGET",
            "AR_LABEL",
            "AR_FIRST_RUN",
            "AR_MANUAL_ONLY",
            "AGENTREVIEW_HOME",
            "AGENTREVIEW_PORT",
            "T3CODE_THREAD_ID",
        ):
            if k in env:
                cmd.extend(["--env", f"{k}={env[k]}"])
        cmd.extend(["--args", str(ready)])
        subprocess.run(cmd, check=True)
        for _ in range(100):
            if ready.exists():
                raw = ready.read_text(encoding="utf-8").strip()
                pid = int(raw) if raw.isdigit() else 0
                return {
                    "pid": pid,
                    "app": str(bundle),
                    "agent": agents.label(tid),
                    "linked": bool(tid),
                    "shortcut": "⌥⇧A",
                }
            time.sleep(0.05)
        if _lock_held():
            raise ValueError("桌面批注已运行。切换会话前请从菜单栏退出 AgentReview。")
        raise ValueError("桌面批注启动失败，检查是否已运行或 ⌥⇧A 被占用")


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        if data.get("configure"):
            cfg = agents.choose(gui=True)
            if cfg:
                target = agents.resolve(cfg=cfg)
                print(
                    json.dumps({"target": target or "", "label": agents.label(target)})
                )
            else:
                print("{}")
        elif data.get("bootstrap"):
            ensure_server()
            tid = None
            try:
                tid = agents.resolve()
            except ValueError:
                tid = None
            print(
                json.dumps(
                    {
                        "target": tid or "",
                        "label": agents.label(tid),
                        "first_run": not (agents.home() / "agent.json").exists(),
                    }
                )
            )
        elif data.get("reset_session"):
            sess = agents.reset_session()
            print(json.dumps({"reset": True, "session": sess}))
        else:
            ensure_server()
            print(
                json.dumps(
                    send(
                        data, data.get("target", os.getenv("T3CODE_THREAD_ID")) or None
                    )
                )
            )
    except Exception as exc:  # noqa: BLE001 - return an error to the native dialog
        print(json.dumps({"error": str(exc)[:300]}))

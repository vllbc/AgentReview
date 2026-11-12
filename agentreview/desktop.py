"""macOS menu bar client. The native helper sends only confirmed selections via stdin."""

import base64
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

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


def build():
    if sys.platform != "darwin":
        raise ValueError("桌面原型仅支持 macOS")
    root = Path.home() / "Library/Application Support/AgentReview"
    app = root / "AgentReview.app/Contents"
    binary = app / "MacOS/AgentReview"
    src = Path(__file__).with_name("Desktop.m")
    binary.parent.mkdir(parents=True, exist_ok=True)
    if not binary.exists() or binary.stat().st_mtime_ns < src.stat().st_mtime_ns:
        (app / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleExecutable": "AgentReview",
                    "CFBundleIdentifier": "local.agentreview.desktop",
                    "CFBundleName": "AgentReview",
                    "CFBundlePackageType": "APPL",
                    "LSUIElement": True,
                }
            )
        )
        with tempfile.TemporaryDirectory(dir=root) as tmp:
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
            out.replace(binary)
        subprocess.run(
            ["/usr/bin/codesign", "--force", "-s", "-", str(app.parent)], check=True
        )
    return binary


def launch(local=False, check=False):
    binary = build()
    if check:
        return json.loads(subprocess.check_output([binary, "--check"]))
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
        worker = subprocess.Popen(
            [binary, ready],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(100):
            if worker.poll() is not None:
                break
            if ready.exists():
                return {
                    "pid": worker.pid,
                    "agent": agents.label(tid),
                    "linked": bool(tid),
                    "shortcut": "⌥⇧A",
                }
            time.sleep(0.05)
        if worker.poll() is None:
            worker.terminate()
        if worker.returncode == 3:
            raise ValueError("桌面批注已运行或无法加锁。切换会话前请从菜单栏 AR 退出。")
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

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from . import access, agents, artifacts, deliverable, t3, updater, work
from . import install as installer

PORT = int(os.getenv("AGENTREVIEW_PORT", "7823"))
BASE = f"http://127.0.0.1:{PORT}"
API = BASE + "/api/reviews"


def valid(value):
    if not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid review/comment id")
    return value


def _stop_legacy_service(port: int) -> bool:
    # Before private sockets existed, our launcher used exactly this command.
    # Never guess ownership from a process name, or for a custom installation.
    if os.getenv("AGENTREVIEW_HOME") or os.getenv("AGENTREVIEW_CONFIG_HOME") or os.name!="posix":
        return False
    expected=f"{sys.executable} -m uvicorn agentreview.server:app --host 127.0.0.1 --port {port}"
    with suppress(OSError,subprocess.SubprocessError,ValueError):
        pid=int(subprocess.check_output(
            ["lsof","-nP",f"-tiTCP:{port}","-sTCP:LISTEN"],text=True,stderr=subprocess.DEVNULL,timeout=3))
        if pid<=1 or pid==os.getpid():
            return False
        cmd=subprocess.check_output(["ps","-ww","-p",str(pid),"-o","uid=","-o","command="],
            text=True,stderr=subprocess.DEVNULL,timeout=2).strip().split(None,1)
        if cmd==[str(os.getuid()),expected]:
            os.kill(pid,signal.SIGTERM)
            return True
    return False


def _stop_outdated_server(port: int, *, expected=None) -> bool:
    """Authorize via the private socket and compare instances before draining."""
    if os.name!="posix":
        return False
    try:
        path=access.socket_path(port)
    except FileNotFoundError:
        if expected and expected.get("rpc")==1:
            return _stop_legacy_service(port)
        return False
    with suppress(OSError,ValueError,httpx.HTTPError):
        with access.client(port,timeout=3) as client:
            info=client.get("/api/health").raise_for_status().json()
            if not info.get("instance") or (expected is not None and info!=expected):
                return False
            if client.post("/api/client/stop",json={"instance":info["instance"]}).status_code!=204:
                return False
        # Never delete an endpoint or data directory while shutdown is draining.
        for _ in range(60):
            try:
                if access.socket_path(port)!=path:
                    return True
            except FileNotFoundError:
                return True
            time.sleep(.05)
    return False


def ensure_server():
    """Start on first use, without inheriting the MCP stdio pipes."""
    from .standalone import runtime_id
    runtime = runtime_id()
    started = False
    upgraded = False
    with httpx.Client(trust_env=False, timeout=3) as client:
        for _ in range(80):
            try:
                response = client.get(BASE + "/api/health")
            except httpx.ConnectError:
                if not started:
                    started = True
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-I",
                            "-B",
                            "-m",
                            "agentreview.cli",
                            "serve",
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                        cwd=Path.home(),
                        env={
                            k: v
                            for k, v in os.environ.items()
                            if k != "T3CODE_THREAD_ID"
                        },
                    )
                time.sleep(0.1)
                continue
            try:
                body = response.json()
            except ValueError:
                body = None
            if (
                response.status_code != 200
                or not isinstance(body, dict)
                or body.get("agentreview") != 4
            ):
                raise ValueError(
                    f"{BASE} 端口被占用或服务版本过旧，请重启 AgentReview 或更换端口"
                )
            if os.name=="posix" and body.get("rpc")!=1:
                try:
                    access.socket_path(PORT)
                except (FileNotFoundError,PermissionError) as exc:
                    raise ValueError(f"{BASE} 正由其他用户或安装使用，请更换 AGENTREVIEW_PORT") from exc
            other = body.get("runtime")
            changed = (runtime and isinstance(other, dict) and runtime["app"] == other.get("app")
                       and runtime != other)
            if changed or body.get("rpc") != access.RPC_VERSION or body.get("version") != updater.current_version():
                if upgraded or not _stop_outdated_server(PORT,expected=body):
                    raise ValueError(f"{BASE} 的服务版本不兼容。请先退出旧版，或更换 AGENTREVIEW_PORT")
                upgraded = True
                started = False
                continue
            return
    raise ValueError("AgentReview 启动失败，请运行 agentreview serve 查看详情")


def upload(
    path,
    rid=None,
    version=None,
    batch=None,
    *,
    managed=True,
    ticket=None,
    allow_native_fallback=False,
    overwrite=False,
):
    file = Path(path).resolve(strict=True)
    ensure_server()
    url = API + ("/" + valid(rid) + "/revision" if rid else "")
    if overwrite and not rid:
        raise ValueError("覆盖需要已有审阅")
    form = (
        {
            "version": str(version),
            "source_path": str(file),
            "overwrite": str(overwrite),
            **({"allow_native_fallback": "true"} if allow_native_fallback else {}),
            **({"batch": batch} if batch else {}),
            **({"ticket": ticket} if ticket else {}),
        }
        if rid
        else {
            "managed": str(managed),
            "source_path": str(file),
            **({"allow_native_fallback": "true"} if allow_native_fallback else {}),
        }
    )
    with file.open("rb") as f, access.client(PORT, timeout=150) as client:
        res = client.post(url, files={"file": (file.name, f)}, data=form)
    if res.status_code == 409:
        raise ValueError(res.json()["detail"])
    res.raise_for_status()
    s = res.json()
    return {
        "id": s["id"],
        "url": BASE + "/#" + s["id"],
        "resume_url": "agentreview://resume/" + s["id"],
        "browser_command": "agentreview browser "+s["id"],
        "version": s["version"],
        "pages": s["versions"][-1]["pages"],
        "changes": s["versions"][-1]["changes"],
        "applied_to_source": bool(rid and s.get("file_policy", {}).get("disk") == s["version"]),
    }


def resume_review(rid, *, viewer="auto"):
    """Reopen an existing review natively and summon the floating dock (preserving history)."""
    rid = valid(rid)
    ensure_server()
    with access.client(PORT) as native:
        res = native.get(API + "/" + rid)
        if res.status_code == 404:
            raise ValueError("未找到审阅，请确认 ID 或查看历史")
        res.raise_for_status()
        s = res.json()
    # A resume link must keep the original binding. Only very old, unbound
    # records fall back to the current caller for backwards compatibility.
    tid = deliverable.binding_target(rid) or agents.resolve_caller()
    deliv = s.get("deliverable") if isinstance(s.get("deliverable"), dict) else {}
    kind = "web" if s.get("web") else "file"
    target_ref = ""
    if kind == "web":
        target_ref = deliv.get("url") or ""
        if urlsplit(target_ref).scheme not in ("http", "https"):
            target_ref = ""
    else:
        target_ref = deliverable.resolve_review_file(s)
        if not target_ref:
            with access.client(PORT) as native:
                fb = native.get(API + "/" + rid + "/feedback").raise_for_status().json()
                ep = fb.get("editable_path") or ""
                if ep and Path(ep).is_file():
                    target_ref = ep
    url = BASE + "/#" + rid
    if not target_ref:
        # No local file/URL available -> fall back cleanly to paired Web viewer.
        pair_url = url + "&pair=" + access.issue_pairing(rid)
        deliverable.open_deliverable(pair_url, kind="web", viewer="native")
        return {
            "id": rid,
            "url": url,
            "resume_url": "agentreview://resume/" + rid,
            "version": s.get("version", 1),
            "viewer_mode": "web",
            "opened_with": "web",
            "dock_summoned": False,
        }
    opened = deliverable.open_deliverable(
        target_ref,
        kind=kind,
        viewer=viewer,
        web_fallback_url=url + "&pair=" + access.issue_pairing(rid),
    )
    dock_summoned = False
    if opened["viewer_mode"] == "native":
        receiver_label = agents.target_display_label(tid) if tid else (s.get("agent") or "仅复制")
        deliverable.set_active_review(
            rid,
            name=s.get("name") or Path(target_ref).name,
            kind=kind,
            version=int(s.get("version") or 1),
            deliverable_path=target_ref if kind == "file" else None,
            snapshot_path=deliv.get("snapshot_path") or None,
            deliverable_url=target_ref if kind == "web" else None,
            target=tid or "",
            agent_label=receiver_label,
            linked=bool(s.get("linked") or tid),
            web_url=url,
            opened_with=opened["opened_with"],
        )
        dock_summoned = True
    return {
        "id": rid,
        "url": url,
        "resume_url": "agentreview://resume/" + rid,
        "version": int(s.get("version") or 1),
        "viewer_mode": opened["viewer_mode"],
        "opened_with": opened["opened_with"],
        "dock_summoned": dock_summoned,
    }


def open_artifact(path, *, viewer="auto"):
    """Register a local deliverable and open it natively on macOS (Web viewer fallback)."""
    file = Path(path).resolve(strict=True)
    prefer_native = viewer == "native" or (viewer == "auto" and sys.platform == "darwin")
    result = upload(file, allow_native_fallback=prefer_native)
    opened = deliverable.open_deliverable(
        str(file),
        kind="file",
        viewer=viewer,
        web_fallback_url=result["url"] + "&pair=" + access.issue_pairing(result["id"]),
    )
    dock_summoned = False
    if opened["viewer_mode"] == "native":
        deliverable.set_active_review(
            result["id"],
            name=file.name,
            kind="file",
            version=result["version"],
            deliverable_path=str(file),
            target="",
            agent_label="仅复制",
            linked=False,
            web_url=result["url"],
            opened_with=opened["opened_with"],
        )
        dock_summoned = True
    return {
        **result,
        "viewer_mode": opened["viewer_mode"],
        "opened_with": opened["opened_with"],
        "dock_summoned": dock_summoned,
    }


def present(path, open_browser=True, *, viewer="auto", use_default=False):
    """Bind deliverable to the calling conversation (or saved default if unidentifiable)."""
    file = Path(path).resolve(strict=True)
    prefer_native = viewer == "native" or (viewer == "auto" and sys.platform == "darwin")
    tid = agents.resolve_caller(use_configured=use_default)
    if not tid:
        result = upload(file, allow_native_fallback=prefer_native)
        opened = (
            deliverable.open_deliverable(
                str(file),
                kind="file",
                viewer=viewer,
                web_fallback_url=result["url"] + "&pair=" + access.issue_pairing(result["id"]),
            )
            if open_browser
            else {"viewer_mode": "web", "opened_with": "web", "opened": False}
        )
        dock_summoned = False
        if opened["viewer_mode"] == "native":
            deliverable.set_active_review(
                result["id"],
                name=file.name,
                kind="file",
                version=result["version"],
                deliverable_path=str(file),
                target="",
                agent_label="仅复制",
                linked=False,
                web_url=result["url"],
                opened_with=opened["opened_with"],
            )
            dock_summoned = True
        return {
            **result,
            "linked": False,
            "viewer_mode": opened["viewer_mode"],
            "opened_with": opened["opened_with"],
            "dock_summoned": dock_summoned,
            "next": (
                "Deliverable opened natively with the AgentReview floating dock. Wait with review_get_feedback(id, wait_seconds=45) or open browser_command for Web fallback."
                if dock_summoned
                else "Open this review locally with browser_command, then use review_get_feedback with wait_seconds=45. Resume by id after timeout."
            ),
        }
    agents.check(tid)
    result = upload(file, managed=False, allow_native_fallback=prefer_native)
    agents.bind(result["id"], file, tid)
    result["agent"] = agents.label(tid)
    receiver_label = agents.target_display_label(tid)
    result["receiver_label"] = receiver_label
    if not agents.is_cli(tid):
        result["thread_id"] = tid
    result["linked"] = True
    opened = {"viewer_mode": "web", "opened_with": "web", "opened": False}
    dock_summoned = False
    if open_browser:
        if prefer_native:
            opened = deliverable.open_deliverable(
                str(file),
                kind="file",
                viewer=viewer,
                web_fallback_url=result["url"] + "&pair=" + access.issue_pairing(result["id"]),
            )
            if opened["viewer_mode"] == "native":
                deliverable.set_active_review(
                    result["id"],
                    name=file.name,
                    kind="file",
                    version=result["version"],
                    deliverable_path=str(file),
                    target=tid,
                    agent_label=receiver_label or result["agent"],
                    linked=True,
                    web_url=result["url"],
                    opened_with=opened["opened_with"],
                )
                dock_summoned = True
        if not dock_summoned and not agents.is_cli(tid):
            try:
                t3.command(
                    "browser", "open", result["url"] + "&pair=" + access.issue_pairing(result["id"])
                )
            except (OSError, subprocess.SubprocessError):
                result["warning"] = "请在本机运行 " + result["browser_command"]
    result["viewer_mode"] = opened["viewer_mode"]
    result["opened_with"] = opened["opened_with"]
    result["dock_summoned"] = dock_summoned
    return result


def feedback(rid, wait=0, include_accepted=False, *, batch=None):
    if batch is not None:
        valid(batch)
    ensure_server()
    end = time.monotonic() + max(0, min(wait, 120))
    params = {"include_accepted": "1"} if include_accepted else {}
    with access.client(PORT) as client:
        while True:
            data = (
                client.get(
                    API + "/" + valid(rid) + "/feedback",
                    params=params,
                )
                .raise_for_status()
                .json()
            )
            if batch is not None and data.get("batch") != batch:
                raise ValueError("批次已更新，请停止处理旧通知")
            if (
                data["status"] == "approved"
                or any(c["status"] == "submitted" for c in data["comments"])
                or any(r["status"] == "submitted" for r in data.get("recordings", []))
                or time.monotonic() >= end
            ):
                break
            time.sleep(1)
    for c in data["comments"]:
        if c.get("crop") and (data.get("status") != "draft" or c["status"] == "submitted"):
            # Supply an actual local file for CLI agents. HTTP media requires authentication.
            crop_path = (
                artifacts.folder(valid(rid),"crops")
                / ("feedback-" + valid(c["id"]) + ".png")
            )
            crop_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with access.client(PORT) as reader:
                artifacts.write(crop_path,reader.get(c["crop"]).raise_for_status().content)
            c["crop_path"] = str(crop_path)
        for key in ("crop", "original_page", "current_crop"):
            if c.get(key):
                c[key] = BASE + c[key]
    for r in data.get("recordings", []):
        if r.get("url"):
            r["url"] = BASE + r["url"]
        r["keyframes"] = [BASE + u for u in r.get("keyframes", [])]
    if batch is not None:
        data["delivery"], data["cursor"] = work.acknowledge(rid, batch)
    return data


def launch_web(
    url, local=False, *, project=None, diagnostics=False, viewer="auto", use_default=False
):
    """Open a live web review: default browser + floating dock on macOS, or Playwright Web viewer."""
    import tempfile

    from . import live

    base_origin = live.origin(url)
    ensure_server()
    prefer_native = viewer == "native" or (viewer == "auto" and sys.platform == "darwin")
    if prefer_native and not diagnostics:
        tid = agents.resolve_caller(local=local, use_configured=use_default)
        if tid:
            agents.check(tid)
        rid = live.create_native_web(url, tid, project=project)
        opened = deliverable.open_deliverable(url, kind="web", viewer="native")
        name = base_origin.split("://", 1)[-1]
        review_url = BASE + "/#" + rid
        receiver_label = agents.target_display_label(tid) if tid else "仅复制"
        deliverable.set_active_review(
            rid,
            name=name,
            kind="web",
            version=1,
            deliverable_url=url,
            target=tid or "",
            agent_label=receiver_label,
            linked=bool(tid),
            web_url=review_url,
            opened_with=opened["opened_with"],
            project=str(project) if project else None,
        )
        return {
            "id": rid,
            "url": url,
            "resume_url": "agentreview://resume/" + rid,
            "review_url": review_url,
            "browser_command": "agentreview browser " + rid,
            "linked": bool(tid),
            "agent": agents.label(tid),
            "receiver_label": receiver_label,
            "viewer_mode": "native",
            "opened_with": opened["opened_with"],
            "dock_summoned": True,
        }
    with tempfile.TemporaryFile() as out:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "agentreview.cli",
                "web",
                url,
                "--viewer",
                "web",
                *(["--local"] if local else []),
                *(["--project",str(project)] if project else []),
                *(["--diagnostics"] if diagnostics else []),
            ],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(600):
            if worker.poll() is not None:
                raise ValueError(
                    "无法启动网页，请检查 Chrome、网络和 Agent 配置，或在终端运行 agentreview web URL"
                )
            if os.fstat(out.fileno()).st_size:
                out.seek(0)
                return json.loads(out.readline())
            time.sleep(0.1)
        worker.terminate()
        raise ValueError("网页启动超时")


def mcp_server():
    from mcp.server.fastmcp import FastMCP, Image

    m = FastMCP("AgentReview")

    @m.tool()
    def review_listen(
        name: str, wait_seconds: int = 45, receiver: str | None = None
    ) -> dict[str, Any]:
        """Wait in this exact conversation for one batch. Pick Online + name in the Mac menu. Pass the returned receiver to wait again. No auto-resend on timeout."""
        from .inbox import listen

        return listen(name, wait_seconds, receiver)

    @m.tool()
    def review_present(path: str, viewer: str = "auto") -> dict[str, Any]:
        """Open local slides, documents, HTML or images. Defaults to native app + floating dock on macOS (pass viewer='web' for Web fallback). If linked=false, wait with review_get_feedback(id, wait_seconds=45)."""
        return present(path, viewer=viewer)

    @m.tool()
    def review_open(path: str, viewer: str = "auto") -> dict[str, Any]:
        """Open a trusted local artifact with an absolute path (native app + floating dock on macOS by default; viewer='web' for Web fallback)."""
        return open_artifact(path, viewer=viewer)

    @m.tool()
    def review_get_feedback(
        id: str, wait_seconds: int = 0, include_accepted: bool = False, batch: str | None = None
    ) -> dict[str, Any]:
        """Pass the notification batch to confirm receipt and reject stale work. Without a batch this is a read-only fetch, optionally waiting up to 120 s."""
        return feedback(id, wait_seconds, include_accepted=include_accepted, batch=batch)

    @m.tool()
    def review_crop(id: str, comment_id: str, version: int | None = None) -> Image:
        """View the annotated region in the original or specified version."""
        ensure_server()
        with access.client(PORT) as reader:
            r = reader.get(
                f"{API}/{valid(id)}/crop/{valid(comment_id)}",
                params={} if version is None else {"version": version},
            )
        return Image(data=r.raise_for_status().content, format="png")

    @m.tool()
    def review_submit_revision(
        id: str, version: int, path: str, batch: str | None = None, ticket: str | None = None, overwrite: bool = False
    ) -> dict[str, Any]:
        """Only set overwrite with explicit user approval. Submit a new file for human review. Pass the batch from review_get_feedback when present and current base version."""
        return upload(path, id, version, batch, ticket=ticket, overwrite=overwrite, allow_native_fallback=(sys.platform == "darwin"))

    @m.tool()
    def review_web_open(url: str, project: str | None = None, viewer: str = "auto") -> dict[str, Any]:
        """Open an authorized HTTP(S) URL for review (system browser + floating dock on macOS by default; pass viewer='web' for Playwright DOM overlay)."""
        return launch_web(url, project=project, viewer=viewer)

    @m.tool()
    def review_claim(id: str, batch: str, worker: str, ttl: int = 900) -> dict[str, Any]:
        """Claim a submitted batch exclusively for 30–3600 seconds. Keep ticket private. Mark each item ready, then finish with this ticket."""
        return work.claim(valid(id),valid(batch),worker,ttl)

    @m.tool()
    def review_renew(id: str, batch: str, ticket: str, ttl: int = 900) -> dict[str, Any]:
        """Extend a live claim while still working. Stop on a stale receipt."""
        return work.renew(valid(id),valid(batch),ticket,ttl)

    @m.tool()
    def review_handback(id: str, batch: str, ticket: str, reason: str = "") -> dict[str, Any]:
        """Release a claim and leave a short handoff note for the next worker."""
        return work.handback(valid(id),valid(batch),ticket,reason)

    @m.tool()
    def review_activity(id: str, after: int = 0, wait_seconds: int = 0) -> dict[str, Any]:
        """Read recent events and replies for this review. Resume after cursor, optionally waiting up to 120 seconds."""
        return work.activity(valid(id),after,wait_seconds)

    @m.tool()
    def review_web_done(id: str, batch: str,ticket: str | None = None) -> dict[str, Any]:
        """Acknowledge completed web code changes after verification. Never submit a file revision for web feedback."""
        from .live import complete

        return complete(valid(id), batch,ticket=ticket)

    @m.tool()
    def review_progress(
        id: str, batch: str, comment_id: str, state: str, message: str = "", ticket: str | None = None
    ) -> dict[str, Any]:
        """Report received, working, question, failed or ready for one submitted item."""
        from .live import report_progress

        return report_progress(valid(id), batch, valid(comment_id), state, message,ticket=ticket)

    @m.tool()
    def review_desktop_done(id: str, batch: str, ticket: str | None = None) -> dict[str, Any]:
        """Acknowledge completed desktop annotation edits after verification. Never submit a file revision for desktop feedback."""
        from .live import complete

        return complete(valid(id), batch, "desktop",ticket=ticket)

    m.run()


def _maybe_prompt_install_extra(extra: str) -> bool:
    """In interactive terminals, offer a 1-keypress install when an optional extra is missing."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    desc = "PDF / PPTX / DOCX 文档审阅" if extra == "docs" else "静态 HTML 与动态网页批注"
    try:
        ans = input(
            f"缺少可选扩展 [{extra}]（{desc}），是否立即一键安装？[Y/n] "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    if ans not in ("", "y", "yes"):
        return False
    print(f"正在安装可选扩展 [{extra}]…", flush=True)
    res = installer.install_extras(extra)
    if res.get("ok"):
        print(f"✓ 可选扩展 [{extra}] 已就绪", flush=True)
        return True
    return False


def main():
    p = argparse.ArgumentParser(prog="agentreview")
    p.add_argument("--version", action="version", version=updater.current_version())
    cmd = p.add_subparsers(required=True, dest="cmd")
    for name,desc in (("claim","Claim an exclusive batch"), ("renew","Extend an active claim"),
                      ("handback","Hand a batch back to the user")):
        action=cmd.add_parser(name,help=desc)
        action.add_argument("id")
        action.add_argument("batch")
        if name=="claim":
            action.add_argument("--worker",required=True)
        else:
            action.add_argument("--ticket",required=True)
        if name=="handback":
            action.add_argument("--reason",default="")
        else:
            action.add_argument("--ttl",type=int,default=900)
    activity=cmd.add_parser("activity", help="Read events and replies for one review")
    activity.add_argument("id")
    activity.add_argument("--after",type=int,default=0)
    activity.add_argument("--wait",type=int,default=0)
    progress = cmd.add_parser("progress", help="Report one annotation's progress")
    for arg in ("id", "batch", "comment_id", "state"):
        progress.add_argument(arg)
    progress.add_argument("--message", default="")
    browser = cmd.add_parser("browser", help="Open a paired local review window")
    view=browser.add_mutually_exclusive_group()
    view.add_argument("id", nargs="?",help="Limit access to this one review")
    view.add_argument("--list",dest="list_tabs",action="store_true",help="Show active browser windows")
    view.add_argument("--revoke",metavar="CHANNEL",help="Disconnect a window by the ID shown by --list")
    view.add_argument("--revoke-all",action="store_true",help="Disconnect all open browser windows")
    listener = cmd.add_parser(
        "listen", help="Receive the next annotation in this conversation"
    )
    listener.add_argument("--name", required=True)
    listener.add_argument("--receiver")
    listener.add_argument("--wait", type=int, default=120)
    scan = cmd.add_parser(
        "agents", help="List local receivers or their recent conversations"
    )
    scan.add_argument(
        "--sessions",
        choices=["claude", "codex", "opencode", "pi", "agy", "gemini", "t3"],
    )
    scan.add_argument("--project")
    init = cmd.add_parser("init", help="Choose the default agent")
    init.add_argument("--agent", choices=agents.LABELS)
    init.add_argument("--project")
    init.add_argument("--session-id")
    init.add_argument("--new-session", action="store_true")
    init.add_argument("--show", action="store_true")
    desk = cmd.add_parser("desktop", help="macOS floating annotations")
    desk.add_argument("--local", action="store_true")
    desk.add_argument("--check", action="store_true")
    dmg = cmd.add_parser("build-dmg", help="Build drag-to-Applications macOS DMG")
    dmg.add_argument("--output", help="Output .dmg path")
    cmd.add_parser(
        "setup-signing",
        help="Create a persistent local macOS code-signing cert so updates keep permissions",
    )
    upd = cmd.add_parser("update", help="Check for or apply an AgentReview update")
    upd.add_argument("--check", action="store_true", help="Only check for updates")
    upd.add_argument("--force", action="store_true", help="Bypass local update cache")
    prn = cmd.add_parser("prune", help="Delete expired review records and reclaim disk space")
    prn.add_argument("--dry-run",action="store_true",help="Count eligible and protected records without deleting anything")
    prn.add_argument("--project", help="Limit deletion to this exact desktop project")
    prn.add_argument("--days", type=int, help="Override retention days (default: saved setting)")
    prn.add_argument(
        "--all", action="store_true", dest="clear_all", help="Delete all review history"
    )
    finish = cmd.add_parser("desktop-done")
    finish.add_argument("id")
    finish.add_argument("batch")
    web = cmd.add_parser("web")
    web.add_argument("url")
    web.add_argument("--local", action="store_true")
    web.add_argument("--detach", action="store_true")
    web.add_argument("--viewer", choices=["auto", "native", "web"], default="auto")
    web.add_argument("--use-default", action="store_true", help="Use saved agent.json receiver instead of the calling thread")
    web.add_argument("--project",help="Check React source locations inside this local project")
    web.add_argument("--diagnostics",action="store_true",help="Attach redacted console errors and failed request paths")
    done = cmd.add_parser("web-done")
    done.add_argument("id")
    done.add_argument("batch")
    cmd.add_parser("serve")
    cmd.add_parser("mcp")
    cmd.add_parser("status")
    doc = cmd.add_parser("doctor", help="Diagnose local AgentReview environment")
    doc.add_argument("--json", action="store_true", dest="as_json")
    doc.add_argument("--fix", action="store_true",
                     help="Start or restart this installation's local service before checking")
    inst = cmd.add_parser("install")
    inst.add_argument(
        "--target",
        choices=[
            "auto",
            "skill",
            "claude",
            "codex",
            "cursor",
            "gemini",
            "windsurf",
            "opencode",
            "all",
        ],
        default="auto",
    )
    inst.add_argument("--dry-run", action="store_true")
    ie = cmd.add_parser(
        "install-extras", help="Install optional extensions (docs / web / all)"
    )
    ie.add_argument("extra", choices=["docs", "web", "all"])
    uninst = cmd.add_parser(
        "uninstall", help="Remove AgentReview MCP/Skill integrations and app bundle"
    )
    uninst.add_argument(
        "--purge", action="store_true", help="Also delete local review database and crops"
    )
    uninst.add_argument("--keep-app", action="store_true", help="Keep the desktop app and system preferences")
    uninst.add_argument("--reset-permissions", action="store_true", help="Reset only AgentReview macOS permissions")
    uninst.add_argument("--remove-signing", action="store_true", help="Delete the AgentReview local signing identity from the login keychain")
    uninst.add_argument("--dry-run", action="store_true")
    pres = cmd.add_parser("present")
    pres.add_argument("path")
    pres.add_argument("--viewer", choices=["auto", "native", "web"], default="auto")
    pres.add_argument("--use-default", action="store_true", help="Use saved agent.json receiver instead of the calling thread")
    opn = cmd.add_parser("open")
    opn.add_argument("path")
    opn.add_argument("--viewer", choices=["auto", "native", "web"], default="auto")
    rsm = cmd.add_parser("resume", help="Reopen an existing review natively with the floating dock")
    rsm.add_argument("id")
    rsm.add_argument("--viewer", choices=["auto", "native", "web"], default="auto")
    f = cmd.add_parser("feedback")
    f.add_argument("id")
    f.add_argument("--batch", help="Confirm receipt only if this submitted batch is still current")
    f.add_argument("--wait", type=int, default=0)
    f.add_argument("--all", action="store_true", dest="include_accepted")
    r = cmd.add_parser("revision")
    r.add_argument("id")
    r.add_argument("version", type=int)
    r.add_argument("path")
    r.add_argument("--batch")
    r.add_argument("--overwrite", action="store_true", help="用已验证的独立修订稿替换上一轮交付文件，默认保留原稿")
    for command in (r,progress,finish,done):
        command.add_argument("--ticket")
    a = p.parse_args()
    if a.cmd == "serve":
        access.serve(PORT)
        return
    if a.cmd == "mcp":
        return mcp_server()
    try:
        if a.cmd in ("claim","renew","handback","activity"):
            rid=valid(a.id)
            if a.cmd=="claim":
                result=work.claim(rid,valid(a.batch),a.worker,a.ttl)
            elif a.cmd=="renew":
                result=work.renew(rid,valid(a.batch),a.ticket,a.ttl)
            elif a.cmd=="handback":
                result=work.handback(rid,valid(a.batch),a.ticket,a.reason)
            else:
                result=work.activity(rid,a.after,a.wait)
            print(json.dumps(result,ensure_ascii=False))
            return
        if a.cmd == "progress":
            from .live import report_progress

            print(
                json.dumps(
                    report_progress(
                        valid(a.id), a.batch, valid(a.comment_id), a.state, a.message,ticket=a.ticket
                    )
                )
            )
            return
        if a.cmd == "browser":
            import webbrowser

            ensure_server()
            if a.list_tabs or a.revoke is not None or a.revoke_all:
                operation="browser_sessions" if a.list_tabs else "revoke_browser"
                payload={"client":operation,"id":valid(a.revoke) if a.revoke is not None else None,"all":a.revoke_all}
                with access.client(PORT) as native:
                    result=native.post("/api/client/rpc",json=payload).raise_for_status().json()
                if result.get("error"):
                    raise ValueError(result["error"])
                print(json.dumps(result,ensure_ascii=False,indent=2))
                return
            if a.id:
                with access.client(PORT) as native:
                    response=native.get(API+"/"+valid(a.id))
                    if response.status_code==404:
                        raise ValueError("未找到审阅，请确认 ID 或查看历史")
                    response.raise_for_status()
            url = (
                BASE
                + "/#"
                + (valid(a.id) + "&" if a.id else "")
                + "pair="
                + access.issue_pairing(a.id)
            )
            if not webbrowser.open(url):
                print(url)
            return
        if a.cmd == "listen":
            from .inbox import listen

            print(json.dumps(listen(a.name, a.wait, a.receiver), ensure_ascii=False))
            return
        if a.cmd == "agents":
            from . import discovery

            result = (
                discovery.recent(a.sessions, a.project)
                if a.sessions
                else discovery.scan()
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if a.cmd == "init":
            if a.show:
                cfg = agents.settings()
                result = {
                    "configured": cfg,
                    "session": agents.get_session(cfg),
                    "installed": agents.available(),
                }
            elif a.new_session and not a.agent:
                result = {"session": agents.reset_session()}
            elif a.agent:
                result = agents.configure(
                    a.agent,
                    a.project,
                    session_id=a.session_id,
                    reset=a.new_session,
                )
            else:
                result = agents.choose() or {"cancelled": True}
            print(json.dumps(result, ensure_ascii=False))
            return
        if a.cmd == "doctor":
            if a.fix:
                try:
                    ensure_server()
                except (OSError, RuntimeError, ValueError, httpx.HTTPError, subprocess.SubprocessError) as exc:
                    if a.as_json:
                        print(json.dumps({"ok": False, "fix_error": str(exc)}, ensure_ascii=False))
                        raise SystemExit(1)
                    print(f"AgentReview · 自动修复失败：{exc}")
                    raise SystemExit(1)
            report = installer.doctor(PORT)
            if a.as_json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print("AgentReview · 已就绪" if report["ok"] else "AgentReview · 需要处理")
                print("可选功能可在需要时开启。\n")
                for c in report["checks"]:
                    mark = {"ready":"✓","error":"!","optional":"可选","idle":"待机"}[c["level"]]
                    print(f"  [{mark}] {c['name']:16s} {c['detail']}")
                    if c.get("fix"):
                        print(f"      -> 修复建议: {c['fix']}")
            if not report["ok"]:
                raise SystemExit(1)
            return
        if a.cmd == "desktop":
            from .desktop import launch

            print(json.dumps(launch(a.local, a.check), ensure_ascii=False))
            return
        if a.cmd == "build-dmg":
            from .desktop import build_dmg

            print(
                json.dumps(
                    build_dmg(Path(a.output) if a.output else None), ensure_ascii=False
                )
            )
            return
        if a.cmd == "setup-signing":
            from .desktop import setup_local_signing

            print(json.dumps(setup_local_signing(), ensure_ascii=False, indent=2))
            return
        if a.cmd == "install-extras":
            print(
                json.dumps(
                    installer.install_extras(a.extra),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if a.cmd == "uninstall":
            print(
                json.dumps(
                    installer.uninstall(remove_app=not a.keep_app,purge=a.purge,dry_run=a.dry_run,reset_permissions=a.reset_permissions,remove_signing=a.remove_signing),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if a.cmd == "prune":
            from .server import prune_expired

            print(
                json.dumps(
                    prune_expired(
                        days=a.days,
                        clear_all=a.clear_all,dry_run=a.dry_run,
                        vacuum=True,
                        project=a.project,
                    ),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if a.cmd == "update":
            res = (
                updater.check_update(force=True if a.check else a.force)
                if a.check
                else updater.apply_update()
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        if a.cmd == "desktop-done":
            from .live import complete

            print(json.dumps(complete(valid(a.id), a.batch, "desktop",ticket=a.ticket)))
            return
        if a.cmd in ("web", "web-done"):
            from .live import complete, run

            if a.cmd == "web":
                use_native_web = (
                    a.viewer == "native" or (a.viewer == "auto" and sys.platform == "darwin")
                ) and not a.diagnostics
                if use_native_web:
                    print(
                        json.dumps(
                            launch_web(
                                a.url,
                                a.local,
                                project=a.project,
                                diagnostics=a.diagnostics,
                                viewer=a.viewer,
                                use_default=a.use_default,
                            ),
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
                    return
                if not installer.extras_status()["web"]:
                    _maybe_prompt_install_extra("web")
                if a.detach:
                    print(json.dumps(launch_web(a.url, a.local,project=a.project,diagnostics=a.diagnostics,viewer="web")))
                    return
                ensure_server()
                return run(a.url, a.local,project=a.project,diagnostics=a.diagnostics)
            print(json.dumps(complete(valid(a.id), a.batch,ticket=a.ticket)))
            return
        if a.cmd in ("open", "present"):
            suf = Path(a.path).suffix.lower()
            need_web_reader = a.viewer == "web" or sys.platform != "darwin"
            if need_web_reader:
                from . import native_pdf
                if (suf in (".pdf", ".pptx", ".docx", ".doc") and not installer.extras_status()["docs"]
                        and not native_pdf.helper()):
                    _maybe_prompt_install_extra("docs")
                elif suf in (".html", ".htm") and not installer.extras_status()["web"]:
                    _maybe_prompt_install_extra("web")
        result = (
            installer.status(PORT)
            if a.cmd == "status"
            else installer.install(target=a.target, dry_run=a.dry_run)
            if a.cmd == "install"
            else present(a.path, viewer=a.viewer, use_default=a.use_default)
            if a.cmd == "present"
            else feedback(a.id, a.wait, include_accepted=a.include_accepted, batch=a.batch)
            if a.cmd == "feedback"
            else open_artifact(a.path, viewer=a.viewer)
            if a.cmd == "open"
            else resume_review(a.id, viewer=a.viewer)
            if a.cmd == "resume"
            else upload(
                a.path,
                a.id,
                a.version,
                a.batch,
                ticket=a.ticket,
                allow_native_fallback=(sys.platform == "darwin"),
                overwrite=a.overwrite,
            )
        )
    except HTTPException as exc:
        p.error(str(exc.detail))
    except (httpx.HTTPError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as e:
        p.error(str(e))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

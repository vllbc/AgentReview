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

import httpx

from . import agents, t3, updater
from . import install as installer

PORT = int(os.getenv("AGENTREVIEW_PORT", "7823"))
BASE = f"http://127.0.0.1:{PORT}"
API = BASE + "/api/reviews"


def valid(value):
    if not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid review/comment id")
    return value


def _stop_outdated_server(port: int) -> None:
    """Terminate an outdated local AgentReview server listening on `port`."""
    try:
        out = subprocess.check_output(
            ["lsof", "-nP", f"-tiTCP:{port}", "-sTCP:LISTEN"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return
    for raw in out.splitlines():
        if not raw.strip().isdigit():
            continue
        pid = int(raw.strip())
        if pid == os.getpid():
            continue
        with suppress(OSError, subprocess.SubprocessError):
            cmd = subprocess.check_output(
                ["ps", "-ww", "-p", str(pid), "-o", "command="],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if "agentreview" in cmd.lower():
                os.kill(pid, signal.SIGTERM)


def ensure_server():
    """Start on first use, without inheriting the MCP stdio pipes."""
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
                            "-m",
                            "uvicorn",
                            "agentreview.server:app",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            str(PORT),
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
            if (body.get("rpc") != 1 or body.get("version") != updater.current_version()) and not upgraded:
                upgraded = True
                _stop_outdated_server(PORT)
                time.sleep(0.3)
                continue
            return
    raise ValueError("AgentReview 启动失败，请运行 agentreview serve 查看详情")


def upload(path, rid=None, version=None, batch=None, *, managed=True):
    file = Path(path).resolve(strict=True)
    ensure_server()
    url = API + ("/" + valid(rid) + "/revision" if rid else "")
    with file.open("rb") as f:
        res = httpx.post(
            url,
            files={"file": (file.name, f)},
            data={"version": str(version), **({"batch": batch} if batch else {})}
            if rid
            else {"managed": str(managed)},
            headers={"X-Review": "1"},
            timeout=150,
            trust_env=False,
        )
    if res.status_code == 409:
        raise ValueError(res.json()["detail"])
    res.raise_for_status()
    s = res.json()
    return {
        "id": s["id"],
        "url": BASE + "/#" + s["id"],
        "version": s["version"],
        "pages": s["versions"][-1]["pages"],
        "changes": s["versions"][-1]["changes"],
    }


def present(path, open_browser=True):
    """Explicit opt-in. Never guess a thread from history or current focus."""
    tid = agents.resolve()
    if not tid:
        return {
            **upload(path),
            "linked": False,
            "next": "Show url, then use review_get_feedback with wait_seconds=45. Resume by id after timeout.",
        }
    agents.check(tid)
    result = upload(path, managed=False)
    agents.bind(result["id"], path, tid)
    result["agent"] = agents.label(tid)
    result["linked"] = True
    if open_browser and not agents.is_cli(tid):
        try:
            t3.command("browser", "open", result["url"])
        except (OSError, subprocess.SubprocessError):
            result["warning"] = "请在 T3 内打开返回的 URL"
    return result


def feedback(rid, wait=0, include_accepted=False):
    ensure_server()
    end = time.monotonic() + max(0, min(wait, 120))
    params = {"include_accepted": "1"} if include_accepted else {}
    with httpx.Client(trust_env=False, timeout=15) as client:
        while True:
            data = (
                client.get(
                    API + "/" + valid(rid) + "/feedback",
                    params=params,
                )
                .raise_for_status()
                .json()
            )
            if (
                data["status"] == "approved"
                or any(c["status"] == "submitted" for c in data["comments"])
                or any(r["status"] == "submitted" for r in data.get("recordings", []))
                or time.monotonic() >= end
            ):
                break
            time.sleep(1)
    for c in data["comments"]:
        for key in ("crop", "original_page", "current_crop"):
            if c.get(key):
                c[key] = BASE + c[key]
    for r in data.get("recordings", []):
        if r.get("url"):
            r["url"] = BASE + r["url"]
        r["keyframes"] = [BASE + u for u in r.get("keyframes", [])]
    return data


def launch_web(url, local=False):
    """Start a GUI worker and detach its pipes from the caller's MCP transport."""
    import tempfile

    from .live import origin

    origin(url)
    ensure_server()
    with tempfile.TemporaryFile() as out:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agentreview.cli",
                "web",
                url,
                *(["--local"] if local else []),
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
    def review_present(path: str) -> dict[str, Any]:
        """Open local slides, documents, HTML or images. Show url. The configured agent receives submitted feedback. If linked=false, wait with review_get_feedback(id, wait_seconds=45); resume by id after timeout."""
        return present(path)

    @m.tool()
    def review_open(path: str) -> dict[str, Any]:
        """Open a trusted local artifact with an absolute path. Show the returned URL."""
        return upload(path)

    @m.tool()
    def review_get_feedback(
        id: str, wait_seconds: int = 0, include_accepted: bool = False
    ) -> dict[str, Any]:
        """Fetch feedback (unresolved by default, or all when include_accepted=True), optionally waiting for submission for up to 120 s."""
        return feedback(id, wait_seconds, include_accepted=include_accepted)

    @m.tool()
    def review_crop(id: str, comment_id: str, version: int | None = None) -> Image:
        """View the annotated region in the original or specified version."""
        ensure_server()
        r = httpx.get(
            f"{API}/{valid(id)}/crop/{valid(comment_id)}",
            params={} if version is None else {"version": version},
            trust_env=False,
        )
        return Image(data=r.raise_for_status().content, format="png")

    @m.tool()
    def review_submit_revision(
        id: str, version: int, path: str, batch: str | None = None
    ) -> dict[str, Any]:
        """Submit a new file for human review. Pass the batch from review_get_feedback when present and current base version."""
        return upload(path, id, version, batch)

    @m.tool()
    def review_web_open(url: str) -> dict[str, Any]:
        """Launch a visible interactive review browser on this computer for an authorized HTTP(S) URL. Return review ID. Wait for submitted feedback if unlinked."""
        return launch_web(url)

    @m.tool()
    def review_web_done(id: str, batch: str) -> dict[str, Any]:
        """Acknowledge completed web code changes after verification. Never submit a file revision for web feedback."""
        from .live import complete

        return complete(valid(id), batch)

    @m.tool()
    def review_desktop_done(id: str, batch: str) -> dict[str, Any]:
        """Acknowledge completed desktop annotation edits after verification. Never submit a file revision for desktop feedback."""
        from .live import complete

        return complete(valid(id), batch, "desktop")

    m.run()


def main():
    p = argparse.ArgumentParser()
    cmd = p.add_subparsers(required=True, dest="cmd")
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
        "--sessions", choices=["codex", "claude", "pi", "agy", "t3", "gemini"]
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
    done = cmd.add_parser("web-done")
    done.add_argument("id")
    done.add_argument("batch")
    cmd.add_parser("serve")
    cmd.add_parser("mcp")
    cmd.add_parser("status")
    doc = cmd.add_parser("doctor", help="Diagnose local AgentReview environment")
    doc.add_argument("--json", action="store_true", dest="as_json")
    inst = cmd.add_parser("install")
    inst.add_argument(
        "--target",
        choices=["auto", "skill", "claude", "codex", "cursor", "gemini", "all"],
        default="auto",
    )
    inst.add_argument("--dry-run", action="store_true")
    uninst = cmd.add_parser(
        "uninstall", help="Remove AgentReview MCP/Skill integrations and app bundle"
    )
    uninst.add_argument(
        "--purge", action="store_true", help="Also delete local review database and crops"
    )
    uninst.add_argument("--dry-run", action="store_true")
    cmd.add_parser("present").add_argument("path")
    cmd.add_parser("open").add_argument("path")
    f = cmd.add_parser("feedback")
    f.add_argument("id")
    f.add_argument("--wait", type=int, default=0)
    f.add_argument("--all", action="store_true", dest="include_accepted")
    r = cmd.add_parser("revision")
    r.add_argument("id")
    r.add_argument("version", type=int)
    r.add_argument("path")
    r.add_argument("--batch")
    a = p.parse_args()
    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("agentreview.server:app", host="127.0.0.1", port=PORT)
        return
    if a.cmd == "mcp":
        return mcp_server()
    try:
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
            report = installer.doctor(PORT)
            if a.as_json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print(f"AgentReview Doctor ({report['passed']}/{report['total']} 通过)\n")
                for c in report["checks"]:
                    mark = "✓" if c["ok"] else "!"
                    print(f"  [{mark}] {c['name']:16s} {c['detail']}")
                    if c.get("fix"):
                        print(f"      -> 修复建议: {c['fix']}")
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
        if a.cmd == "uninstall":
            print(
                json.dumps(
                    installer.uninstall(purge=a.purge, dry_run=a.dry_run),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if a.cmd == "prune":
            from .server import prune_expired

            print(
                json.dumps(
                    prune_expired(days=a.days, clear_all=a.clear_all, vacuum=True),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        if a.cmd == "update":
            from . import updater

            res = (
                updater.check_update(force=True if a.check else a.force)
                if a.check
                else updater.apply_update()
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        if a.cmd == "desktop-done":
            from .live import complete

            print(json.dumps(complete(valid(a.id), a.batch, "desktop")))
            return
        if a.cmd in ("web", "web-done"):
            from .live import complete, run

            if a.cmd == "web":
                if a.detach:
                    print(json.dumps(launch_web(a.url, a.local)))
                    return
                ensure_server()
                return run(a.url, a.local)
            print(json.dumps(complete(valid(a.id), a.batch)))
            return
        result = (
            installer.status(PORT)
            if a.cmd == "status"
            else installer.install(target=a.target, dry_run=a.dry_run)
            if a.cmd == "install"
            else present(a.path)
            if a.cmd == "present"
            else feedback(a.id, a.wait, include_accepted=a.include_accepted)
            if a.cmd == "feedback"
            else upload(a.path)
            if a.cmd == "open"
            else upload(a.path, a.id, a.version, a.batch)
        )
    except (httpx.HTTPError, ValueError, OSError, subprocess.SubprocessError) as e:
        p.error(str(e))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

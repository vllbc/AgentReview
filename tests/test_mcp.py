import asyncio
import os
import socket
import subprocess
import sys
import time

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from agentreview import access


def test_mcp(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, AGENTREVIEW_PORT=str(port), AGENTREVIEW_HOME=str(tmp_path))
    env.pop("T3CODE_THREAD_ID", None)
    base = f"http://127.0.0.1:{port}/api/reviews"
    path = tmp_path / "demo.png"
    Image.new("RGB", (64, 64), "white").save(path)

    async def run():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from agentreview.cli import mcp_server;mcp_server()"],
            env=env,
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()

            async def call(tool, **kw):
                res = await session.call_tool("review_" + tool, kw)
                assert not res.isError, res.content
                return res

            if os.name == "posix":
                from agentreview import inbox

                waiter = asyncio.create_task(
                    call("listen", name="MCP smoke", wait_seconds=5)
                )
                for _ in range(100):
                    if rows := inbox.available():
                        break
                    await asyncio.sleep(0.02)
                assert rows
                assert (
                    await asyncio.to_thread(
                        inbox.send, rows[0]["session_id"], "test batch"
                    )
                    == "sent"
                )
                assert (await waiter).structuredContent["message"] == "test batch"

            assert (await call("open", path=str(path))).structuredContent[
                "version"
            ] == 1
            info = (await call("present", path=str(path))).structuredContent
            assert info["linked"] is False
            rid = info["id"]
            with access.client(port) as c:
                c.post(
                    base + "/" + rid + "/comments",
                    json={
                        "version": 1,
                        "page": 1,
                        "box": [0.1, 0.1, 0.3, 0.3],
                        "text": "change",
                    },
                ).raise_for_status()
                c.post(
                    base + "/" + rid + "/submit", json={"version": 1}
                ).raise_for_status()
            feedback = (
                await call("get_feedback", id=rid, wait_seconds=1)
            ).structuredContent
            from pathlib import Path

            note = feedback["comments"][0]
            assert Path(feedback["editable_path"]).read_bytes() == path.read_bytes()
            assert feedback["batch"]
            job={"id":rid,"batch":feedback["batch"]}
            stale_read = await session.call_tool("review_get_feedback", {"id":rid, "batch":"0" * 32})
            assert stale_read.isError
            exact = (await call("get_feedback", **job)).structuredContent
            assert exact["batch"] == job["batch"] and exact["comments"][0]["id"] == note["id"]
            ticket=(await call("claim",worker="MCP test",**job)).structuredContent["ticket"]
            assert (await call("renew",ticket=ticket,**job)).structuredContent["worker"]=="MCP test"
            await call("handback",ticket=ticket,reason="handover",**job)
            events=(await call("activity",id=rid)).structuredContent["events"]
            assert events[-1]["action"]=="handback"
            ticket=(await call("claim",worker="Replacement",**job)).structuredContent["ticket"]
            await call("progress",comment_id=note["id"],state="ready",ticket=ticket,**job)
            stale = await session.call_tool(
                "review_submit_revision",
                {"id": rid, "version": 1, "path": str(path), "batch": "stale"},
            )
            assert stale.isError
            assert (await call("crop", id=rid, comment_id=note["id"])).content[
                0
            ].type == "image"
            assert (
                await call(
                    "submit_revision",
                    id=rid,
                    version=1,
                    path=str(path),
                    batch=feedback["batch"],ticket=ticket,
                )
            ).structuredContent["version"] == 2
            with access.client(port) as c:
                c.post(
                    base + "/" + rid + "/comments/" + note["id"],
                    json={"version": 2, "status": "accepted", "reply": "done"},
                ).raise_for_status()
            unresolved = (
                await call("get_feedback", id=rid, wait_seconds=0)
            ).structuredContent
            assert unresolved["comments"] == []
            all_fb = (
                await call(
                    "get_feedback", id=rid, wait_seconds=0, include_accepted=True
                )
            ).structuredContent
            assert len(all_fb["comments"]) == 1
            assert all_fb["comments"][0]["replies"] == ["done"]

    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agentreview.cli",
            "serve",
        ],
        env=env,
    )
    try:
        for _ in range(100):
            try:
                if (
                    httpx.get(
                        f"http://127.0.0.1:{port}/api/health", trust_env=False
                    ).status_code
                    == 200
                ):
                    break
            except httpx.ConnectError:
                time.sleep(0.1)
        asyncio.run(run())
    finally:
        server.terminate()
        server.wait(timeout=10)

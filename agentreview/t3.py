"""Local T3 bridge. Only the trusted CLI/MCP process chooses the destination."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def command(*args, timeout=12):
    binary = (
        os.environ.get("AGENTREVIEW_T3")
        or shutil.which("t3")
        or str(Path.home() / ".local/bin/t3")
    )
    return subprocess.run(
        [binary, *args], check=True, capture_output=True, text=True, timeout=timeout
    ).stdout


def inspect_thread(tid):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_.%-]{0,511}", tid):
        raise ValueError("请在 T3 原会话终端内运行 present")
    info = json.loads(command("thread", "show", tid, "--messages", "0", "--json"))[
        "thread"
    ]
    if info["threadId"] != tid or info.get("archived") or info.get("settled"):
        raise ValueError("T3 原会话已关闭或不匹配")
    return info


def bind(rid, path, tid):
    from .agents import bind as bind_agent

    return bind_agent(rid, path, tid)


def deliver_web(tid, rid, version, batch):
    return deliver(tid, rid, version, batch, web=True)


def deliver_desktop(tid, rid, version, batch):
    return deliver(tid, rid, version, batch, desktop=True)


def deliver(tid, rid, version, batch, web=False, desktop=False):
    try:
        t = inspect_thread(tid)
        if t.get("pendingRequestCount") != 0:
            return "blocked"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return "blocked"
    from .messages import message

    msg = message(
        rid,
        version,
        batch,
        web,
        desktop,
        "agentreview" if web or desktop else "~/.local/bin/agentreview",
    )
    try:
        command("thread", "send", tid, msg, "--json", timeout=25)
    except (OSError, subprocess.SubprocessError):
        return "uncertain"
    return "sent"

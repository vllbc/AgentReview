"""Private request handlers for the macOS settings window."""

import json
import os
from pathlib import Path

from . import agents, discovery, inbox


def catalog(target):
    rows = []
    for item in inbox.available():
        rows.append(
            {
                "id": "online:" + item["session_id"],
                "name": item["name"],
                "mode": "在线接收",
            }
        )
    copies = []
    for item in discovery.scan():
        if item["mode"] == "复制":
            copies.append(item["name"])
        else:
            rows.append({k: item[k] for k in ("id", "name", "mode")})
    rows.append(
        {
            "id": "manual",
            "name": "手动复制",
            "mode": "、".join(copies) or "任意本机 Agent",
        }
    )
    active = "manual"
    sid = project = ""
    if agents.is_cli(target):
        cfg = json.loads(target)
        sid = cfg.get("session_id", "")
        project = cfg.get("project", "")
        active = "online:" + sid if cfg["agent"] == "inbox" else cfg["agent"]
    elif target:
        active = "t3"
        sid = target
    return {"agents": rows, "active": active, "session": sid, "project": project}


def request(data):
    op = data["client"]
    if op == "catalog":
        return catalog(data.get("target"))
    name = data["agent"]
    folder = data.get("folder") or None
    if op == "sessions":
        if name == "t3":
            rows = discovery.t3_sessions(folder, history=True)
        elif name == "agy":
            hosted = [
                r
                for r in discovery.t3_sessions(folder, history=True)
                if r["provider"].lower().startswith("antigravity")
            ]
            rows = hosted + discovery.recent(name, folder)
        else:
            rows = discovery.recent(name, folder)
        tid = os.getenv("T3CODE_THREAD_ID")
        if name == "t3" and tid and not folder:
            current = next((r for r in rows if r["id"] == tid), None)
            first = current or {
                "id": tid,
                "title": "启动 AgentReview 的 T3 对话",
                "project": "",
            }
            rows = [first, *(r for r in rows if r["id"] != tid)]
        return {"sessions": rows}
    if op != "bind":
        raise ValueError("未知操作")
    sid = data.get("session") or None
    if name.startswith("online:"):
        cfg = next(
            (i for i in inbox.available() if "online:" + i["session_id"] == name), None
        )
        if not cfg:
            raise ValueError("接收已超时，请在原对话重新等待后刷新")
    elif name == "manual":
        cfg = agents.configure(name)
    elif name == "t3" and sid:
        cfg = agents.configure(name, session_id=sid)
    elif name in agents.CLIENTS and folder and Path(folder).is_absolute():
        cfg = agents.configure(name, folder, session_id=sid, reset=not sid)
    else:
        raise ValueError("请选择会话或项目目录")
    target = agents.resolve(cfg=cfg)
    return {"target": target or "", "label": agents.desktop_label(target)}

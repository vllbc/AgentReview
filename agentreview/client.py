"""Private request handlers for the macOS settings window."""

import json
import os
import shutil
import time
from contextlib import suppress
from pathlib import Path

from . import agents, desktop, discovery, inbox, messages, server, updater
from . import install as installer


def catalog(target):
    rows = []
    now = time.time()
    for item in inbox.available():
        ttl = max(0, int(float(item.get("until", 0)) - now))
        rows.append(
            {
                "id": "online:" + item["session_id"],
                "name": item["name"],
                "mode": f"在线接收 · 剩余 {ttl}s",
                "until": float(item.get("until", 0)),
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
    return {
        "agents": rows,
        "active": active,
        "session": sid,
        "project": project,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "version": updater.current_version(),
        "integrations": installer.integration_status(),
        "signing_stable": desktop.has_stable_signing(),
        "storage": server.storage_stats(),
    }


def _materialize_crop(con, rid: str, comment: dict, existing_path: str = "") -> str:
    """Return an on-disk PNG path for a comment, lazily extracting from SQLite images if needed."""
    if existing_path and Path(existing_path).is_file():
        return existing_path
    v = int(comment.get("version") or 1)
    p = int(comment.get("page") or 1)
    cid = str(comment.get("id") or f"{v}-{p}")
    safe_cid = "".join(ch for ch in cid if ch.isalnum() or ch in "-_")[:32] or f"{v}-{p}"
    out = agents.home() / "artifacts" / rid / "crops" / f"history-v{v}-p{p}-{safe_cid}.png"
    if out.is_file():
        return str(out)
    row = con.execute(
        "SELECT data FROM images WHERE id=? AND v=? AND p=?", (rid, v, p)
    ).fetchone()
    if not row or not row[0]:
        return ""
    raw_bytes = bytes(row[0])
    box = comment.get("box")
    if (
        isinstance(box, (list, tuple))
        and len(box) == 4
        and not (box[0] <= 0.01 and box[1] <= 0.01 and box[2] >= 0.99 and box[3] >= 0.99)
    ):
        with suppress(OSError, ValueError):
            import io

            from PIL import Image

            im = Image.open(io.BytesIO(raw_bytes))
            iw, ih = im.size
            x, y, w, h = (float(n) for n in box)
            pad_x, pad_y = max(0.04, w * 0.12), max(0.04, h * 0.12)
            left = max(0, int((x - pad_x) * iw))
            top = max(0, int((y - pad_y) * ih))
            right = min(iw, int((x + w + pad_x) * iw))
            bottom = min(ih, int((y + h + pad_y) * ih))
            if right - left >= 8 and bottom - top >= 8:
                buf = io.BytesIO()
                im.crop((left, top, right, bottom)).save(buf, format="PNG")
                raw_bytes = buf.getvalue()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw_bytes)
    return str(out)


def history(limit: int = 30):
    from .server import db, page_elements

    items = []
    with db() as con:
        rows = con.execute(
            "SELECT data FROM reviews ORDER BY rowid DESC LIMIT ?", (int(limit),)
        ).fetchall()
        for (raw,) in rows:
            s = json.loads(raw)
            rid = s["id"]
            comments = s.get("comments") or []
            recs = s.get("recordings") or []
            times = [float(x.get("created") or 0) for x in comments + recs]
            first_text = ""
            if comments:
                first_text = comments[0].get("text", "")
            elif recs:
                first_text = recs[0].get("note", "")
            batch = s.get("batch") or s.get("completed") or ""
            if not batch:
                continue
            kind = (
                "desktop"
                if s.get("desktop")
                else ("web" if s.get("web") else "document")
            )
            msg = (
                messages.desktop_message(rid, batch)
                if kind == "desktop" and batch
                else messages.message(
                    rid, s.get("version", 1), batch, web=(kind == "web")
                )
                if batch
                else ""
            )
            md = ""
            detail_entries: list[dict] = []
            if kind == "desktop" and batch:
                entries = []
                for c in comments:
                    elems = page_elements(con, rid, c.get("version", 1), c.get("page", 1))
                    el = elems[0] if elems else {}
                    crop_p = _materialize_crop(con, rid, c, el.get("crop_path") or "")
                    entries.append(
                        {
                            "text": c.get("text", ""),
                            "application": el.get("application"),
                            "window": el.get("window"),
                            "document": el.get("document"),
                            "url": el.get("url"),
                            "element": el.get("element"),
                            "ocr_text": el.get("ocr_text"),
                            "relative_box": el.get("relative_box"),
                            "crop_path": crop_p or None,
                        }
                    )
                    ctx_parts = [
                        x
                        for x in (
                            el.get("application"),
                            el.get("url")
                            or (
                                Path(el["document"]).name
                                if el.get("document")
                                else el.get("window")
                            ),
                        )
                        if x
                    ]
                    detail_entries.append(
                        {
                            "type": "comment",
                            "text": c.get("text", ""),
                            "context": " · ".join(ctx_parts),
                            "crop_path": crop_p,
                            "ocr_text": (el.get("ocr_text") or "")[:240],
                            "created": float(c.get("created") or 0),
                        }
                    )
                for r in recs:
                    vp = r.get("path") or ""
                    if vp and not Path(vp).is_file():
                        vp = ""
                    kfs = [k for k in (r.get("keyframe_paths") or []) if Path(k).is_file()]
                    entries.append(
                        {
                            "text": r.get("note", ""),
                            "video_file_path": vp or None,
                            "keyframe_paths": kfs,
                        }
                    )
                    detail_entries.append(
                        {
                            "type": "recording",
                            "text": r.get("note", ""),
                            "duration_ms": int(r.get("duration_ms") or 0),
                            "video_path": vp,
                            "keyframe_paths": kfs,
                            "created": float(r.get("created") or 0),
                        }
                    )
                md = messages.desktop_markdown(rid, batch, entries)
            else:
                for c in comments:
                    crop_p = _materialize_crop(con, rid, c)
                    detail_entries.append(
                        {
                            "type": "comment",
                            "text": c.get("text", ""),
                            "context": f"Page {c.get('page', 1)}",
                            "crop_path": crop_p,
                            "ocr_text": "",
                            "created": float(c.get("created") or 0),
                        }
                    )
                for r in recs:
                    vp = r.get("path") or ""
                    if vp and not Path(vp).is_file():
                        vp = ""
                    kfs = [k for k in (r.get("keyframe_paths") or []) if Path(k).is_file()]
                    detail_entries.append(
                        {
                            "type": "recording",
                            "text": r.get("note", ""),
                            "duration_ms": int(r.get("duration_ms") or 0),
                            "video_path": vp,
                            "keyframe_paths": kfs,
                            "created": float(r.get("created") or 0),
                        }
                    )
            thumb_path = ""
            for de in detail_entries:
                if de["type"] == "comment" and de.get("crop_path"):
                    thumb_path = de["crop_path"]
                    break
                if de["type"] == "recording" and de.get("keyframe_paths"):
                    thumb_path = de["keyframe_paths"][0]
                    break
            items.append(
                {
                    "id": rid,
                    "name": s.get("name", "未命名"),
                    "kind": kind,
                    "status": s.get("status", "draft"),
                    "delivery": s.get("delivery") or ("local" if not s.get("linked") else ""),
                    "delivery_error": s.get("delivery_error") or "",
                    "completed": bool(s.get("completed")),
                    "agent": s.get("agent") or "手动复制",
                    "count": len(comments) + len(recs),
                    "shot_count": len(comments),
                    "rec_count": len(recs),
                    "thumb_path": thumb_path,
                    "entries": detail_entries,
                    "created": max(times) if times else 0,
                    "preview": " ".join(first_text.split())[:100],
                    "message": msg,
                    "markdown": md or msg,
                }
            )
    return {"items": items}


def request(data):
    op = data["client"]
    if op == "catalog":
        return catalog(data.get("target"))
    if op == "history":
        return history(int(data.get("limit") or 30))
    if op == "check_update":
        return updater.check_update(force=bool(data.get("force")))
    if op == "apply_update":
        return updater.apply_update(data.get("tag") or None)
    if op == "connect_agent":
        t = str(data.get("target") or "skill")
        if t not in ("claude", "codex", "cursor", "gemini", "skill", "auto"):
            raise ValueError(f"不支持的接入目标: {t}")
        res = installer.install(target=t)
        res["integrations"] = installer.integration_status()
        return res
    if op == "disconnect_agent":
        t = str(data.get("target") or "")
        if t not in ("claude", "codex", "cursor", "gemini", "skill"):
            raise ValueError(f"不支持的解绑目标: {t}")
        return installer.disconnect(target=t)
    if op == "setup_signing":
        return desktop.setup_local_signing()
    if op == "set_retention":
        return server.set_retention_days(int(data.get("days", 30)))
    if op == "prune_history":
        return server.prune_expired(clear_all=bool(data.get("clear_all")), vacuum=True)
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
            rows = hosted + discovery.recent(name, folder, include_meta=True)
        else:
            rows = discovery.recent(name, folder, include_meta=True)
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

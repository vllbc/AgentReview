"""Private request handlers for the macOS settings window."""

import json
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

from . import (
    agents,
    desktop,
    discovery,
    inbox,
    locate,
    messages,
    server,
    updater,
    verify,
    vision_opt,
)
from . import install as installer

_CACHE_LOCK = threading.Lock()
_SESSIONS_CACHE: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}
_REFRESHING: set[tuple[str, str, str]] = set()
_SIGNING_CACHE: tuple[float, bool] | None = None
_STORAGE_CACHE: dict[str, tuple[float, dict]] = {}
_SCAN_CACHE: tuple[float, list[dict]] | None = None
_FRESH_TTL = 15.0
_STALE_TTL = 300.0


def invalidate_caches(*, signing: bool = False, storage: bool = False, sessions: bool = False) -> None:
    global _SIGNING_CACHE, _SCAN_CACHE
    with _CACHE_LOCK:
        if signing:
            _SIGNING_CACHE = None
        if storage:
            _STORAGE_CACHE.clear()
        if sessions:
            _SESSIONS_CACHE.clear()
            _SCAN_CACHE = None


def _cached_signing_stable() -> bool:
    global _SIGNING_CACHE
    now = time.monotonic()
    with _CACHE_LOCK:
        if _SIGNING_CACHE and (now - _SIGNING_CACHE[0]) < 60.0:
            return _SIGNING_CACHE[1]
    val = desktop.has_stable_signing()
    with _CACHE_LOCK:
        _SIGNING_CACHE = (now, val)
    return val


def _cached_storage_stats() -> dict:
    home_key = str(agents.home())
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _STORAGE_CACHE.get(home_key)
        if hit and (now - hit[0]) < 10.0:
            return hit[1]
    val = server.storage_stats()
    with _CACHE_LOCK:
        _STORAGE_CACHE[home_key] = (now, val)
    return val


def _fetch_sessions_raw(name: str, folder: str | None) -> list[dict]:
    if name == "t3":
        rows = discovery.t3_sessions(folder, history=True)
    elif name == "agy":
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_t3 = pool.submit(discovery.t3_sessions, folder, history=True)
            f_agy = pool.submit(discovery.recent, name, folder, include_meta=True)
            hosted = [
                r
                for r in f_t3.result()
                if r["provider"].lower().startswith("antigravity")
            ]
            rows = hosted + f_agy.result()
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
    return rows


def _merge_live_sessions(name: str, folder: str | None, rows: list[dict]) -> list[dict]:
    """Always overlay ~0.7ms live running TUI sessions so newly opened/closed tabs reflect instantly."""
    if name in ("t3", "agy", "manual") or name.startswith("online:"):
        return rows
    from . import terminal_bridge

    live_rows = terminal_bridge.list_live_sessions(name, folder)
    if not live_rows:
        return rows
    return [*live_rows, *rows]


def _sessions_swr(name: str, folder: str | None, *, force: bool = False) -> list[dict]:
    key = (str(agents.home()), name, folder or "")
    now = time.monotonic()
    if not force:
        with _CACHE_LOCK:
            hit = _SESSIONS_CACHE.get(key)
        if hit:
            age = now - hit[0]
            if age < _FRESH_TTL:
                return _merge_live_sessions(name, folder, hit[1])
            if age < _STALE_TTL:
                _refresh_sessions_bg(key, name, folder)
                return _merge_live_sessions(name, folder, hit[1])
    rows = _fetch_sessions_raw(name, folder)
    with _CACHE_LOCK:
        _SESSIONS_CACHE[key] = (time.monotonic(), rows)
    return _merge_live_sessions(name, folder, rows)


def _refresh_sessions_bg(key: tuple[str, str, str], name: str, folder: str | None) -> None:
    with _CACHE_LOCK:
        if key in _REFRESHING:
            return
        _REFRESHING.add(key)

    def _worker():
        try:
            with suppress(Exception):
                rows = _fetch_sessions_raw(name, folder)
                with _CACHE_LOCK:
                    _SESSIONS_CACHE[key] = (time.monotonic(), rows)
        finally:
            with _CACHE_LOCK:
                _REFRESHING.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


def prewarm_async() -> None:
    """Warm slow session sources in background right after app startup so clicks are instant."""
    home_key = str(agents.home())
    for name in ("t3", "codex", "claude", "agy"):
        key = (home_key, name, "")
        with _CACHE_LOCK:
            hit = _SESSIONS_CACHE.get(key)
            if hit and (time.monotonic() - hit[0]) < _FRESH_TTL:
                continue
        _refresh_sessions_bg(key, name, None)


def catalog(target, *, force: bool = False):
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
    global _SCAN_CACHE
    now = time.monotonic()
    scanned = None
    if not force:
        with _CACHE_LOCK:
            if _SCAN_CACHE and (now - _SCAN_CACHE[0]) < 30.0:
                scanned = _SCAN_CACHE[1]
    if scanned is None:
        scanned = discovery.scan()
        with _CACHE_LOCK:
            _SCAN_CACHE = (now, scanned)
    for item in scanned:
        if item["mode"] == "复制":
            copies.append(item["name"])
        else:
            row = {k: item[k] for k in ("id", "name", "mode")}
            if item.get("app"):
                row["app"] = item["app"]
            rows.append(row)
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
        project = resolve_active_project() or ""
    return {
        "agents": rows,
        "active": active,
        "session": sid,
        "project": project,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "version": updater.current_version(),
        "integrations": installer.integration_status(),
        "signing_stable": _cached_signing_stable(),
        "storage": _cached_storage_stats(),
        "token_savings": vision_opt.token_savings_stats(),
    }


def _git_root_for(path_str: str | None) -> str | None:
    if not path_str or not isinstance(path_str, str):
        return None
    with suppress(OSError, ValueError):
        p = Path(path_str).expanduser().resolve()
        cur = p if p.is_dir() else p.parent
        home_dir = Path.home().resolve()
        for _ in range(8):
            if (cur / ".git").exists():
                return str(cur)
            if cur == cur.parent or cur == home_dir:
                break
            cur = cur.parent
    return None


def resolve_active_project(
    explicit: str | None = None, *, document: str | None = None
) -> str | None:
    """Resolve the active local project directory cleanly (zero subprocesses)."""
    if explicit and isinstance(explicit, str) and Path(explicit).expanduser().is_dir():
        return str(Path(explicit).expanduser().resolve())
    with suppress(OSError, ValueError):
        cfg = agents.settings()
        proj = cfg.get("project")
        if proj and Path(proj).is_dir():
            return str(Path(proj).resolve())
        # Check in-memory T3 sessions cache (0 ms, never spawns external CLI subprocesses)
        tid = cfg.get("session_id") or os.environ.get("T3CODE_THREAD_ID") or ""
        if tid and cfg.get("agent") in ("t3", "auto"):
            home_key = str(agents.home())
            with _CACHE_LOCK:
                hit = _SESSIONS_CACHE.get((home_key, "t3", ""))
            if hit:
                for row in hit[1]:
                    if row.get("id") == tid and row.get("project") and Path(row["project"]).is_dir():
                        return str(Path(row["project"]).resolve())
    doc_root = _git_root_for(document)
    if doc_root:
        return doc_root
    return None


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


_HISTORY_CACHE: dict[tuple, tuple[tuple, dict]] = {}


def _db_signature() -> tuple:
    db_file = agents.home() / "review.db"
    wal_file = agents.home() / "review.db-wal"
    sig = []
    for p in (db_file, wal_file):
        try:
            st = p.stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((0, 0))
    return tuple(sig)


def _history_files_present(result: dict) -> bool:
    for item in result.get("items") or ():
        tp = item.get("thumb_path")
        if tp and not Path(tp).is_file():
            return False
        for ent in item.get("entries") or ():
            cp = ent.get("crop_path")
            if cp and not Path(cp).is_file():
                return False
            vp = ent.get("video_path")
            if vp and not Path(vp).is_file():
                return False
    return True


def history(limit: int = 30):
    from .server import db, page_elements

    cache_key = (str(agents.home()), int(limit))
    sig = _db_signature()
    with _CACHE_LOCK:
        cached = _HISTORY_CACHE.get(cache_key)
        if cached and cached[0] == sig and _history_files_present(cached[1]):
            return cached[1]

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
            first_screen_rect = None
            if kind == "desktop" and batch:
                entries = []
                for idx_c, c in enumerate(comments):
                    elems = page_elements(con, rid, c.get("version", 1), c.get("page", 1))
                    el = elems[0] if elems else {}
                    if idx_c == 0 and isinstance(el.get("screen_rect"), list) and len(el["screen_rect"]) == 4:
                        first_screen_rect = el["screen_rect"]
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
                            "size_pt": el.get("size_pt"),
                            "scale": el.get("scale"),
                            "appearance": el.get("appearance"),
                            "source_candidates": el.get("source_candidates"),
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
                    "verification": s.get("verification"),
                    "can_verify": bool(first_screen_rect),
                    "screen_rect": first_screen_rect,
                    "created": max(times) if times else 0,
                    "preview": " ".join(first_text.split())[:100],
                    "message": msg,
                    "markdown": md or msg,
                }
            )
    result = {"items": items}
    with _CACHE_LOCK:
        _HISTORY_CACHE[cache_key] = (_db_signature(), result)
    return result


def request(data):
    op = data["client"]
    if op == "catalog":
        return catalog(data.get("target"), force=bool(data.get("force")))
    if op == "history":
        return history(int(data.get("limit") or 30))
    if op == "check_update":
        return updater.check_update(force=bool(data.get("force")))
    if op == "apply_update":
        return updater.apply_update(data.get("tag") or None)
    if op == "connect_agent":
        t = str(data.get("target") or "skill")
        if t not in ("claude", "codex", "cursor", "gemini", "windsurf", "opencode", "skill", "auto"):
            raise ValueError(f"不支持的接入目标: {t}")
        res = installer.install(target=t)
        res["integrations"] = installer.integration_status()
        return res
    if op == "disconnect_agent":
        t = str(data.get("target") or "")
        if t not in ("claude", "codex", "cursor", "gemini", "windsurf", "opencode", "skill"):
            raise ValueError(f"不支持的解绑目标: {t}")
        return installer.disconnect(target=t)
    if op == "delete_history":
        rid = str(data.get("id") or "")
        res = server.delete_review(rid)
        invalidate_caches(storage=True)
        return res
    if op == "resend_history":
        rid = str(data.get("id") or "")
        tid = data.get("target") or None
        if not tid:
            raise ValueError("当前未绑定接收者，请先选择目标 Agent 会话")
        if agents.is_cli(tid):
            cfg = json.loads(tid)
            if cfg.get("agent") != "inbox":
                agents.validate(cfg)
        with server.db(True) as con:
            s = server.get(con, rid)
            comments = s.get("comments") or []
            recs = s.get("recordings") or []
            if not comments and not recs:
                raise ValueError("该历史记录没有可重发的批注内容")
            batch = s.get("batch") or s.get("completed") or uuid.uuid4().hex
            for c in comments:
                c["status"] = "submitted"
            for r in recs:
                r["status"] = "submitted"
            s["status"] = "submitted"
            s["pending_verify"] = False
            s["linked"] = True
            s["agent"] = agents.label(tid)
            s["batch"] = batch
            s["delivery"] = "sending"
            s["sending_at"] = time.time()
            s.pop("delivery_error", None)
            server.save(con, s)
            con.execute(
                "INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)",
                (rid, tid, s.get("version", 1), ""),
            )
            snapshot_s = dict(s)
        delivery, err = agents.deliver_with_reason(tid, snapshot_s, batch)
        with server.db(True) as con:
            s = server.get(con, rid)
            if s.get("batch") == batch:
                s.pop("sending_at", None)
                s["delivery"] = delivery
                if err:
                    s["delivery_error"] = err
                else:
                    s.pop("delivery_error", None)
                server.save(con, s)
        out = {
            "ok": delivery in ("sent", "launched"),
            "delivery": delivery,
            "agent": agents.label(tid),
        }
        if err:
            out["delivery_error"] = err
        return out
    if op == "setup_signing":
        res = desktop.setup_local_signing()
        invalidate_caches(signing=True)
        return res
    if op == "set_retention":
        res = server.set_retention_days(int(data.get("days", 30)))
        invalidate_caches(storage=True)
        return res
    if op == "prune_history":
        res = server.prune_expired(clear_all=bool(data.get("clear_all")), vacuum=True)
        invalidate_caches(storage=True)
        return res
    if op == "locate":
        proj = resolve_active_project(
            data.get("project"), document=data.get("document")
        )
        cands = locate.locate_source(
            proj,
            url=data.get("url"),
            element=data.get("element") if isinstance(data.get("element"), dict) else None,
            ocr_text=data.get("ocr_text"),
            document=data.get("document"),
            limit=3,
        )
        return {"candidates": cands, "project": proj or ""}
    if op == "set_vision_mode":
        return vision_opt.set_vision_mode(str(data.get("mode") or "balanced"))
    if op == "pending_verify":
        return {"pending": verify.pending_verification()}
    if op == "verify_capture":
        import base64

        rid = str(data.get("id") or "")
        raw_png = base64.b64decode(str(data.get("png") or ""), validate=True)
        res = verify.verify_desktop_capture(rid, raw_png)
        invalidate_caches(storage=True)
        return res
    if op == "accept_verify":
        return verify.accept_verification(str(data.get("id") or ""))
    if op == "reject_verify":
        res = verify.reject_verification(
            str(data.get("id") or ""),
            str(data.get("reason") or ""),
            data.get("target") or None,
        )
        invalidate_caches(storage=True)
        return res
    name = data.get("agent")
    folder = data.get("folder") or None
    if op == "sessions":
        if not isinstance(name, str) or not name:
            raise ValueError("缺少 Agent 名称")
        rows = _sessions_swr(name, folder, force=bool(data.get("force")))
        return {"sessions": rows}
    if op != "bind":
        raise ValueError("未知操作")
    if not isinstance(name, str) or not name:
        raise ValueError("缺少 Agent 名称")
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
        t3_proj = folder
        if not t3_proj:
            home_key = str(agents.home())
            with _CACHE_LOCK:
                hit = _SESSIONS_CACHE.get((home_key, "t3", ""))
            if hit:
                for row in hit[1]:
                    if row.get("id") == sid and row.get("project"):
                        t3_proj = row["project"]
                        break
        cfg = agents.configure(name, project=t3_proj, session_id=sid)
    elif name in agents.CLIENTS and folder and Path(folder).is_absolute():
        cfg = agents.configure(name, folder, session_id=sid, reset=not sid)
    else:
        raise ValueError("请选择会话或项目目录")
    target = agents.resolve(cfg=cfg)
    return {"target": target or "", "label": agents.desktop_label(target)}

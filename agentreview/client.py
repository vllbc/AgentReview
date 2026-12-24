"""Private request handlers for the macOS settings window."""

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path

from . import (
    agents,
    artifacts,
    desktop,
    discovery,
    inbox,
    locate,
    messages,
    privacy,
    providers,
    server,
    updater,
    verify,
    vision_opt,
    work,
)
from . import install as installer
from .tool_paths import find_tool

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
            _HISTORY_CACHE.clear()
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


def _cached_or_fetch_t3(folder: str | None) -> list[dict]:
    """Reuse fresh T3 sessions cache; 0ms no-op when optional T3 host is absent."""
    if not providers.t3_available():
        return []
    t3_key = (str(agents.home()), "t3", folder or "")
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _SESSIONS_CACHE.get(t3_key)
    if hit and (now - hit[0]) < _FRESH_TTL:
        return hit[1]
    rows = discovery.t3_sessions(folder, history=True)
    with _CACHE_LOCK:
        _SESSIONS_CACHE[t3_key] = (time.monotonic(), rows)
    return rows


def _fetch_sessions_raw(name: str, folder: str | None) -> list[dict]:
    prefixes = providers.hosted_provider_prefixes(name)
    if name == "t3":
        rows = discovery.t3_sessions(folder, history=True) if providers.t3_available() else []
    elif prefixes and providers.t3_available():
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_t3 = pool.submit(_cached_or_fetch_t3, folder)
            f_local = pool.submit(discovery.recent, name, folder, include_meta=True)
            hosted = [
                r
                for r in f_t3.result()
                if str(r.get("provider") or "").lower().startswith(prefixes)
            ]
            local_rows = f_local.result()
            rows = [*hosted, *local_rows]
        if len(rows) > 1 and any(r.get("updated_at") for r in rows):
            rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
    else:
        rows = discovery.recent(name, folder, include_meta=True)
    tid = os.getenv("T3CODE_THREAD_ID")
    if name == "t3" and tid and not folder and providers.t3_available():
        current = next((r for r in rows if r["id"] == tid), None)
        first = current or {
            "id": tid,
            "title": "启动 AgentReview 的当前对话",
            "project": "",
            "source": "t3",
            "surface": "gui_t3",
        }
        rows = [first, *(r for r in rows if r["id"] != tid)]
    return [providers.enrich_session_row(r, name) for r in rows]


def _merge_live_sessions(name: str, folder: str | None, rows: list[dict]) -> list[dict]:
    """Always overlay ~0.7ms live running TUI sessions & OpenCode GUI HTTP sessions."""
    if not providers.capabilities_for(name).get("supports_live_tui") or name.startswith("online:"):
        return rows
    from . import terminal_bridge

    live_rows = terminal_bridge.list_live_sessions(name, folder)
    extra_live: list[dict] = []
    if name == "opencode":
        extra_live = discovery.opencode_live_http_sessions(folder)
    combined_live = [providers.enrich_session_row(r, name) for r in (*live_rows, *extra_live)]
    return providers.unify_sessions(name, [*combined_live, *rows])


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
    """Warm only actually-installed session sources in background right after startup."""
    home_key = str(agents.home())
    installed_map = agents.available()
    warm_list = [k for k in ("claude", "codex", "opencode", "agy") if installed_map.get(k)]
    if providers.t3_available():
        warm_list.insert(0, "t3")
    for name in warm_list:
        key = (home_key, name, "")
        with _CACHE_LOCK:
            hit = _SESSIONS_CACHE.get(key)
            if hit and (time.monotonic() - hit[0]) < _FRESH_TTL:
                continue
        _refresh_sessions_bg(key, name, None)


def catalog(target, *, force: bool = False, manual_only: bool = False):
    if manual_only:
        target=None
    rows = []
    now = time.time()
    for item in (inbox.available() if not manual_only else ()):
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
    scanned = [] if manual_only else None
    if not force and not manual_only:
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
            row.update(providers.capabilities_for(row["id"]))
            rows.append(row)
    rows.append(
        {
            "id": "manual",
            "name": "手动复制",
            "mode": "、".join(copies) or "任意本机 Agent",
            **providers.capabilities_for("manual"),
        }
    )
    active = agents.target_agent(target)
    sid = project = ""
    if agents.is_cli(target):
        cfg = json.loads(target)
        sid = cfg.get("session_id", "")
        project = cfg.get("project", "")
    elif target:
        sid = target
        project = resolve_active_project() or ""
    return {
        "agents": rows,
        "active": active,
        "session": sid,
        "project": project,
        "ffmpeg": bool(find_tool("ffmpeg")),
        "version": updater.current_version(),
        "integrations": installer.integration_status(),
        "extras": installer.extras_status(),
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


def project_for_target(target,explicit=None,*,document=None):
    """Never resolve a previously queued recipient from another active session."""
    if agents.is_cli(target):
        cfg=json.loads(target)
        root=locate.project_root(cfg.get("project"))
        return str(root) if root else None
    if target:
        cfg=agents.settings()
        if cfg.get("agent") not in ("auto","t3") or (cfg.get("session_id") or os.environ.get("T3CODE_THREAD_ID"))!=target:
            return None
    # An explicit local folder is also used by the CLI for project-scoped retention.
    return resolve_active_project(explicit, document=document) if not explicit else explicit


def _materialize_crop(con, rid: str, comment: dict, existing_path: str = "") -> str:
    """Return an on-disk PNG path for a comment, lazily extracting from SQLite images if needed."""
    if artifacts.trusted_file(rid,existing_path,"crops"):
        return existing_path
    if isinstance(comment.get("desktop_capture"), dict):
        return ""
    v = int(comment.get("version") or 1)
    p = int(comment.get("page") or 1)
    cid = str(comment.get("id") or f"{v}-{p}")
    safe_cid = "".join(ch for ch in cid if ch.isalnum() or ch in "-_")[:32] or f"{v}-{p}"
    out = artifacts.folder(rid,"crops") / f"history-v{v}-p{p}-{safe_cid}.png"
    if artifacts.trusted_file(rid,out,"crops"):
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
    artifacts.write(out,raw_bytes)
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
        rid=item["id"]
        if item.get("lease") and item["lease"]["expires"]<=work._now():
            return False
        if item.get("delivery")=="sending" or item.get("attachment_missing"):
            return False
        tp = item.get("thumb_path")
        if tp and not any(artifacts.trusted_file(rid,tp,d) for d in ("crops","recordings")):
            return False
        for ent in item.get("entries") or ():
            cp = ent.get("crop_path")
            if cp and not artifacts.trusted_file(rid,cp,"crops"):
                return False
            if any(not artifacts.trusted_file(rid,p,"recordings") for p in ent.get("keyframe_paths",())):
                return False
            vp = ent.get("video_path")
            if vp and not artifacts.trusted_file(rid,vp,"recordings"):
                return False
    return True


def _receipt_entries(state, receipt_id):
    """A restored copy action must not collect notes from other requests."""
    comments = state.get("comments") or []
    recs = state.get("recordings") or []
    if not receipt_id or state.get("request_id") == receipt_id:
        return comments, recs
    receipt = state.get("request_receipts", {}).get(receipt_id) or {}
    cids = set(receipt.get("comment_ids", ()))
    rids = set(receipt.get("recording_ids", ()))
    comments = [c for c in comments if c["id"] in cids]
    recs = [r for r in recs if r["id"] in rids]
    if (not (cids or rids) or len(comments) != len(cids) or len(recs) != len(rids)
            or receipt.get("batch") != state.get("batch")
            or any(x.get("status") != "submitted" for x in comments + recs)):
        raise ValueError("原批注已更新，请从历史中重新复制")
    return comments, recs


def history(limit: int = 30, *, review_id=None, receipt_id=None):
    from .server import db, page_elements

    if receipt_id and not review_id:
        raise ValueError("恢复批注时需要原审阅编号")
    cache_key = (str(agents.home()), int(limit))
    retention_days=server.retention_config()["days"]
    sig = (_db_signature(),retention_days)
    with _CACHE_LOCK:
        cached = _HISTORY_CACHE.get(cache_key) if review_id is None else None
        if cached and cached[0] == sig and _history_files_present(cached[1]):
            return cached[1]

    items = []
    with db() as con:
        if review_id is not None:
            rows=con.execute("SELECT data FROM reviews WHERE id=?",(review_id,)).fetchall()
        else:
            rows=con.execute("SELECT data FROM reviews ORDER BY rowid DESC LIMIT ?",(int(limit),)).fetchall()
        for (raw,) in rows:
            s = json.loads(raw)
            if s.get("lease") and not work.current(s):
                s=work.expire(s["id"])
                raw=json.dumps(s)
            if s.get("delivery")=="sending" and time.time()-s.get("sending_at",0)>90:
                s["delivery"]="uncertain"
            rid = s["id"]
            comments, recs = _receipt_entries(s, receipt_id)
            times = [float(x.get("created") or 0) for x in comments + recs]
            first_text = ""
            if comments:
                first_text = comments[0].get("text", "")
            elif recs:
                first_text = recs[0].get("note", "")
            batch = s.get("batch") or s.get("completed") or s.get("receipt") or ""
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
            first_cid = None
            if kind == "desktop" and batch:
                entries = []
                for idx_c, c in enumerate(comments):
                    elems = page_elements(con, rid, c.get("version", 1), c.get("page", 1))
                    el = elems[0] if elems else {}
                    if (
                        not first_cid
                        and c["status"] != "accepted"
                        and not c.get("follow_up")
                        and isinstance(el.get("screen_rect"), list)
                        and len(el["screen_rect"]) == 4
                    ):
                        first_screen_rect = verify.anchor_info(el,c)["screen_rect"]
                        first_cid = c["id"]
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
                            "comment_id": c["id"],
                            "status": c["status"],
                            "screen_rect": [],
                            **verify.anchor_info(el,c),
                            "follow_up": c.get("follow_up", ""),
                            "progress": c.get("progress", ""),
                            "reply": c.get("reply", ""),
                            "text": c.get("text", ""),
                            "context": " · ".join(ctx_parts),
                            "source_label":messages.source_label(el),
                            "crop_path": crop_p,
                            "ocr_text": (el.get("ocr_text") or "")[:240],
                            "created": float(c.get("created") or 0),
                        }
                    )
                for r in recs:
                    vp = r.get("path") or ""
                    if vp and not artifacts.trusted_file(rid,vp,"recordings"):
                        vp = ""
                    kfs = [k for k in (r.get("keyframe_paths") or []) if artifacts.trusted_file(rid,k,"recordings")]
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
                            "comment_id": r["id"],
                            "status": r["status"],
                            "progress": r.get("progress", ""),
                            "reply": r.get("reply", ""),
                            "text": r.get("note", ""),
                            "duration_ms": int(r.get("duration_ms") or 0),
                            "video_path": vp,
                            "keyframe_paths": kfs,
                            "created": float(r.get("created") or 0),
                        }
                    )
                md = messages.desktop_markdown(rid, batch, entries)
            else:
                web_entries=[]
                dock_entries=[]
                for c in comments:
                    cap = c.get("desktop_capture") if isinstance(c.get("desktop_capture"), dict) else None
                    crop_p = _materialize_crop(con, rid, c, cap.get("crop_path") if cap else "")
                    element = cap or {}
                    if cap:
                        if (
                            not first_cid
                            and c["status"] != "accepted"
                            and not c.get("follow_up")
                            and isinstance(cap.get("screen_rect"), list)
                            and len(cap["screen_rect"]) == 4
                        ):
                            first_screen_rect = verify.anchor_info(cap, c)["screen_rect"]
                            first_cid = c["id"]
                        dock_entries.append({**cap, "text": c.get("text", ""), "crop_path": crop_p or None})
                        dm = cap.get("document_match") if isinstance(cap.get("document_match"), dict) else None
                        ctx_text = (
                            dm.get("reason")
                            if dm and dm.get("reason")
                            else (cap.get("deliverable_url") or cap.get("deliverable_name") or f"v{s.get('version', 1)}")
                        )
                        detail_entries.append(
                            {
                                "type": "comment",
                                "comment_id": c["id"],
                                "status": c["status"],
                                "screen_rect": [],
                                **verify.anchor_info(cap, c),
                                "follow_up": c.get("follow_up", ""),
                                "text": c.get("text", ""),
                                "context": ctx_text,
                                "source_label": (dm.get("match_label") or "") if dm else messages.source_label(cap),
                                "crop_path": crop_p,
                                "ocr_text": (cap.get("ocr_text") or "")[:240],
                                "created": float(c.get("created") or 0),
                            }
                        )
                        continue
                    if kind=="web":
                        elements=page_elements(con,rid,c.get("version",1),c.get("page",1))
                        element=elements[0] if elements else {}
                        web_entries.append({**element,"text":c.get("text",""),"crop_path":crop_p})
                    detail_entries.append(
                        {
                            "type": "comment",
                            "text": c.get("text", ""),
                            "context": element.get("url") or f"Page {c.get('page', 1)}",
                            "source_label":messages.source_label(element) if kind=="web" else "",
                            "crop_path": crop_p,
                            "ocr_text": "",
                            "created": float(c.get("created") or 0),
                        }
                    )
                for r in recs:
                    vp = r.get("path") or ""
                    if vp and not artifacts.trusted_file(rid,vp,"recordings"):
                        vp = ""
                    kfs = [k for k in (r.get("keyframe_paths") or []) if artifacts.trusted_file(rid,k,"recordings")]
                    if dock_entries or receipt_id:
                        dock_entries.append({"text": r.get("note", ""), "video_file_path": vp or None, "keyframe_paths": kfs})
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
                if dock_entries:
                    md = messages.desktop_markdown(
                        rid,
                        batch,
                        dock_entries,
                        deliverable_kind="web" if kind == "web" else "file",
                        version=s.get("version", 1),
                    )
                elif kind=="web":
                    safe_recs=[{"note":entry["text"],"path":entry["video_path"],"keyframe_paths":entry["keyframe_paths"]} for entry in detail_entries if entry["type"]=="recording"]
                    md=messages.web_markdown(rid,batch,web_entries,safe_recs)
            for entry,record in zip(detail_entries, comments + recs):
                report = record.get("verification") or {}
                if (not s.get("file_policy", {}).get("restored") and report.get("comparison_scope") == "page" and report.get("to_version") == s["version"]
                        and record.get("status") == "review"
                        and all(artifacts.trusted_file(rid, report.get(k), "verify", record["id"])
                                for k in ("before_path", "after_path", "diff_path"))):
                    entry["auto_report"] = {**report, "id": rid, "ok": True, "note": record.get("text", "")}
                entry.update(comment_id=record["id"],progress=record.get("progress",""),reply=record.get("reply",""),
                             status=record.get("status",""),thread=record.get("thread",[]))
            thumb_path = ""
            for de in detail_entries:
                if de["type"] == "comment" and de.get("crop_path"):
                    thumb_path = de["crop_path"]
                    break
                if de["type"] == "recording" and de.get("keyframe_paths"):
                    thumb_path = de["keyframe_paths"][0]
                    break
            row=con.execute("SELECT thread FROM bindings WHERE id=?",(rid,)).fetchone()
            target=(row[0] if row else None) or ""
            receiver=s.get("agent") or "手动复制"
            with suppress(ValueError,TypeError,KeyError):
                if target:
                    receiver=agents.desktop_label(target)
            items.append(
                {
                    "id": rid,
                    "receiver_hash":hashlib.sha256(target.encode()).hexdigest(),
                    "receiver_label":privacy.clean(receiver),
                    "name": s.get("name", "未命名"),
                    "kind": kind,
                    "version": s.get("version", 1),
                    "batch":s.get("batch",""),
                    "lease":work.current(s) or {},
                    "tracked":bool(s.get("tracked_batch")),
                    "activity":s.get("activity",[])[-50:],
                    "status": s.get("status", "draft"),
                    "delivery": s.get("delivery")
                    or ("local" if not s.get("linked") else ""),
                    "delivery_error": s.get("delivery_error") or "",
                    "completed": bool(s.get("completed")),
                    "agent": s.get("agent") or "手动复制",
                    "count": len(comments) + len(recs),
                    "shot_count": len(comments),
                    "rec_count": len(recs),
                    "thumb_path": thumb_path,
                    "entries": detail_entries,
                    "verification": s.get("verification"),
                    "project":s.get("project") or "",
                    "retention":server.retention_state(s,retention_days),
                    "revision":server.row_revision(raw),
                    "comment_id": first_cid or "",
                    "remaining": len(verify._waiting(s)),
                    "attachment_missing": any(
                        artifacts.attachment_missing(rid, row)
                        for row in (verify._waiting(s) or comments + recs)
                    ),
                    "can_verify": bool(first_screen_rect or verify.batch_items(s)),
                    "verify_count": len(verify.batch_items(s)),
                    "screen_rect": first_screen_rect,
                    "created": max(times) if times else 0,
                    "preview": " ".join(first_text.split())[:100],
                    "message": "" if s.get("status") in ("transferred","returned") else msg,
                    "markdown": "" if s.get("status") in ("transferred","returned") else (md or msg),
                }
            )
    result = {"items": items}
    with _CACHE_LOCK:
        if review_id is None:
            _HISTORY_CACHE[cache_key] = (sig, result)
    return result


def request(data):
    op = data["client"]
    if op in ("browser_sessions","revoke_browser"):
        from . import browser_sessions
        if op=="browser_sessions":
            return browser_sessions.listing()
        return browser_sessions.revoke(data.get("id"),all_tabs=data.get("all") is True, ids=data.get("ids"))
    if op=="bind_recent":
        cfg=agents.restore_receiver(data.get("target"),data.get("folder"))
        target=agents.resolve(cfg=cfg)
        return {"target":target or "","label":agents.desktop_label(target),
                "session":cfg.get("session_id",""),"agent":cfg["agent"],"folder":cfg.get("project","")}
    if op=="preview_evidence":
        from .evidence import preview
        return preview(data)
    if op=="receipts":
        return desktop.receipts(data["batches"])
    if op=="prepare_recording":
        from .media import prepare
        return prepare(data["entry"])
    if op == "catalog":
        return catalog(data.get("target"), force=bool(data.get("force")),manual_only=bool(data.get("manual_only")))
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
    if op == "install_extras":
        ext = str(data.get("extra") or "")
        return installer.install_extras(ext)
    if op == "delete_history":
        rid = str(data.get("id") or "")
        res = server.delete_review(rid,revision=data.get("revision"))
        invalidate_caches(storage=True)
        return res
    if op == "release_work":
        return work.handback(data.get("id"),data.get("batch"),None,by_user=True,claim_id=data.get("claim_id") or None)
    if op == "retry_delivery":
        from .handoff import retry_delivery
        if data.get("manual_only"):
            raise ValueError("仅复制模式下不能重试投递")
        result = retry_delivery(data["id"], data.get("batch"), data.get("revision"),
                                confirmed=data.get("confirmed"))
        invalidate_caches(storage=True)
        return result
    if op == "resend_history":
        from .handoff import resend
        result=resend(data.get("id"),data.get("target"),data.get("revision"))
        invalidate_caches(storage=True)
        return result
    if op == "setup_signing":
        res = desktop.setup_local_signing()
        invalidate_caches(signing=True)
        return res
    if op in ("set_retention","prune_history"):
        confirm={"dry_run":bool(data.get("dry_run")),"snapshot":data.get("snapshot")}
        if op=="set_retention":
            res=server.set_retention_days(int(data.get("days",30)),**confirm)
        else:
            res=server.prune_expired(clear_all=bool(data.get("clear_all")),
                project=data.get("project") or None,**confirm)
        if not confirm["dry_run"]:
            invalidate_caches(storage=True)
            pending=data.get("pending_id")
            if pending:
                with server.db() as con:
                    if not con.execute("SELECT 1 FROM reviews WHERE id=?",(pending,)).fetchone():
                        res["removed_pending"]=pending
        return res
    if op == "locate":
        proj=project_for_target(data.get("target") or None,data.get("project"),document=data.get("document"))
        cands = locate.locate_source(
            proj,
            url=data.get("url"),
            element=data.get("element") if isinstance(data.get("element"), dict) else None,
            ocr_text=data.get("ocr_text"),
            document=data.get("document"),
            limit=3,
        )
        return {"candidates": privacy.clean(cands), "project": proj or ""}
    if op == "set_vision_mode":
        return vision_opt.set_vision_mode(str(data.get("mode") or "balanced"))
    if op == "verify_list":
        return verify.verification_list(data["id"])
    if op == "accept_batch":
        result = verify.accept_batch(data["id"], data["revision"], data["items"])
        invalidate_caches(storage=True)
        return result
    if op == "pending_verify":
        return {"pending": verify.pending_verification(review_id=data.get("review_id") or None)}
    if op == "active_review":
        from . import deliverable

        return {"active": deliverable.get_active_review()}
    if op == "exit_review":
        from . import deliverable

        return deliverable.clear_active_review(data.get("id") or None)
    if op == "register_file":
        from . import revisions
        return revisions.register(data["id"],data["version"],data["path"])
    if op == "file_policy":
        from . import revisions
        return revisions.change(data["id"], data["version"], data["action"], data["expected"])
    if op == "reopen_review":
        from . import deliverable

        if data.get("version"):
            return deliverable.open_review_file(data["id"],data["version"])
        return deliverable.reopen_active_review(data.get("id") or None)
    if op == "open_review_web":
        from . import access, deliverable

        state = deliverable.get_active_review()
        rid = str(data.get("id") or (state or {}).get("review_id") or "").strip()
        if not rid:
            raise ValueError("当前没有正在审阅的交付物")
        port = int(os.getenv("AGENTREVIEW_PORT", "7823"))
        pair_url = f"http://127.0.0.1:{port}/#{rid}&pair={access.issue_pairing(rid)}"
        res = deliverable.open_deliverable(pair_url, kind="web", viewer="native")
        return {"ok": True, "id": rid, "url": f"http://127.0.0.1:{port}/#{rid}", **res}
    if op == "resume_link":
        from . import deliverable

        return deliverable.resume_link(str(data.get("id") or "").strip())
    if op in ("verify_capture","verify_ignore"):
        import base64

        rid = str(data.get("id") or "")
        raw_png = None if op=="verify_ignore" else base64.b64decode(str(data.get("png") or ""), validate=True)
        res = verify.verify_desktop_capture(rid, raw_png, data.get("comment_id"),
                expected=data.get("report_id"),ignore_regions=data.get("ignore_regions"),anchor=data.get("anchor"))
        invalidate_caches(storage=True)
        return res
    if op == "answer_question":
        rid = str(data.get("id") or "")
        return work.answer(rid,data.get("comment_id"),data.get("answer"),data.get("expected"))
    if op == "verify_page":
        return verify.select_document_page(data["id"],data["comment_id"],data["report_id"],int(data["page"]),data.get("before"))
    if op == "accept_verify":
        res = verify.accept_verification(
            str(data.get("id") or ""), data.get("comment_id"),expected=data.get("report_id"),version=data.get("version"),revision=data.get("revision")
        )
        invalidate_caches(storage=True)
        return res
    if op == "reject_verify":
        res = verify.reject_verification(
            str(data.get("id") or ""),
            str(data.get("reason") or ""),
            data.get("target") or None,
            data.get("comment_id"),expected=data.get("report_id")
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
        cfg = agents.configure(
            name,
            folder,
            session_id=sid,
            reset=not sid,
            surface=data.get("surface") or None,
            surface_label=data.get("surface_label") or None,
            server_url=data.get("server_url") or None,
        )
    else:
        raise ValueError("请选择会话或项目目录")
    target = agents.resolve(cfg=cfg)
    return {"target": target or "", "label": agents.desktop_label(target)}

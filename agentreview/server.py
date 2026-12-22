import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agents, structure, updater
from .render import compare, coords, png, render_document

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
)
R = "/api/reviews"
S = R + "/{rid}"
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none">'
    '<rect width="20" height="20" rx="5" fill="#18181b"/>'
    '<rect x="4" y="3.5" width="12" height="13" rx="2" stroke="#fff" stroke-width="1.6"/>'
    '<path d="M6.8 7.5h6.4M6.8 10.5h4" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>'
    '<circle cx="13" cy="13" r="1.8" fill="#10b981"/>'
    "</svg>"
)


@app.get("/api/health")
def health():
    return {"agentreview": 4, "rpc": 1, "version": updater.current_version()}


@app.get("/favicon.ico")
def favicon():
    return Response(
        FAVICON_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.middleware("http")
async def local(request, call_next):
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        host = request.headers.get("host")
        if request.headers.get("x-review") != "1" or (
            origin and (not host or origin != "http://" + host)
        ):
            return Response(status_code=403)
    response = await call_next(request)
    if "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


_INIT_DBS: set[str] = set()


@contextmanager
def db(write=False):
    folder = Path(os.environ.get("AGENTREVIEW_HOME", Path.home() / ".agentreview"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_file = (folder / "review.db").resolve()
    key = str(db_file)
    need_init = key not in _INIT_DBS or not db_file.exists()
    con = sqlite3.connect(db_file, timeout=100)
    try:
        if need_init:
            with suppress(sqlite3.Error):
                con.execute("PRAGMA journal_mode=WAL")
            with con:
                con.execute(
                    "CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,data TEXT)"
                )
                con.execute(
                    "CREATE TABLE IF NOT EXISTS images(id TEXT,v INTEGER,p INTEGER,data BLOB,PRIMARY KEY(id,v,p))"
                )
                con.execute(
                    "CREATE TABLE IF NOT EXISTS bindings(id TEXT PRIMARY KEY,thread TEXT,v INTEGER,path TEXT)"
                )
                con.execute(
                    "CREATE TABLE IF NOT EXISTS structures(id TEXT,v INTEGER,p INTEGER,data TEXT,PRIMARY KEY(id,v,p))"
                )
            _INIT_DBS.add(key)
        with suppress(sqlite3.Error):
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("PRAGMA mmap_size=67108864")
        with con:
            if write:
                con.execute("BEGIN IMMEDIATE")
            yield con
    finally:
        con.close()


def get(con, rid, version=None):
    row = con.execute("SELECT data FROM reviews WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "找不到审阅")
    s = json.loads(row[0])
    # The two T3 commands time out after 12s and 25s. A crash in between
    # leaves the outcome unknown. Never resend automatically.
    if s.get("delivery") == "sending" and time.time() - s.get("sending_at", 0) > 90:
        s["delivery"] = "uncertain"
        s.pop("sending_at", None)
    if version is not None and version != s["version"]:
        raise HTTPException(409, "版本已更新，请刷新")
    return s


def save(con, s):
    con.execute("INSERT OR REPLACE INTO reviews VALUES(?,?)", (s["id"], json.dumps(s)))
    return s


def image(con, rid, v, p):
    row = con.execute(
        "SELECT data FROM images WHERE id=? AND v=? AND p=?", (rid, v, p)
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到页面")
    return row[0]


def comment(s, cid):
    for c in s["comments"]:
        if c["id"] == cid:
            return c
    raise HTTPException(404, "找不到批注")


def recording_item(s, rec_id):
    for r in s.get("recordings", []):
        if r["id"] == rec_id:
            return r
    raise HTTPException(404, "找不到录制")


def page_elements(con, rid, v, p):
    row = con.execute(
        "SELECT data FROM structures WHERE id=? AND v=? AND p=?", (rid, v, p)
    ).fetchone()
    if row:
        try:
            return json.loads(row[0])
        except ValueError:
            return []
    # Lazy backfill for pre-existing artifacts (e.g. uploaded before structures table existed)
    with suppress(OSError, ValueError, KeyError, TypeError):
        db_path = Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
        art_dir = db_path / "artifacts" / rid
        matches = sorted(art_dir.glob(f"v{v}.*")) if art_dir.exists() else []
        for candidate in matches:
            if candidate.suffix.lower() == ".pptx":
                pages = structure.extract_pptx(candidate.read_bytes())
                return pages.get(p, [])
    return []


def recompute_status(s):
    statuses = {c["status"] for c in s["comments"]} | {
        r["status"] for r in s.get("recordings", [])
    }
    if not statuses:
        s["status"] = "review" if s["version"] > 1 else "draft"
    elif statuses == {"accepted"}:
        s["status"] = "approved"
    elif "open" in statuses:
        s["status"] = "draft"
    elif "submitted" in statuses:
        s["status"] = "submitted"
    else:
        s["status"] = "review"
    if "submitted" not in statuses:
        s.pop("batch", None)
        s.pop("delivery", None)
        s.pop("sending_at", None)


@app.get(R)
def listing(all: bool = False):
    with db() as con:
        items = []
        for row in con.execute("SELECT data FROM reviews ORDER BY rowid DESC"):
            s = json.loads(row[0])
            if not all and (s.get("web") or s.get("desktop")):
                continue
            item = {k: s[k] for k in ("id", "name", "version")}
            if all:
                times = [
                    float(x.get("created") or 0)
                    for x in s.get("comments", []) + s.get("recordings", [])
                ]
                item.update(
                    kind="desktop"
                    if s.get("desktop")
                    else ("web" if s.get("web") else "document"),
                    status=s.get("status", "draft"),
                    delivery=s.get("delivery"),
                    batch=s.get("batch"),
                    agent=s.get("agent"),
                    linked=bool(s.get("linked")),
                    count=len(s.get("comments", [])) + len(s.get("recordings", [])),
                    created=max(times) if times else 0,
                )
            items.append(item)
        return items


class AgentConfigRequest(BaseModel):
    agent: str | None = None
    project: str | None = None
    session_id: str | None = None
    continue_existing: bool = True
    reset_session: bool = False


class WebOpenRequest(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    local: bool = False


def _agent_payload():
    try:
        cfg = agents.settings()
    except ValueError:
        cfg = {"agent": "auto"}
    return {
        "configured": cfg,
        "session": agents.get_session(cfg),
        "installed": agents.available(),
        "labels": agents.LABELS,
        "clients": agents.CLIENTS,
        "has_t3": bool(os.getenv("T3CODE_THREAD_ID")),
        "can_pick_folder": sys.platform == "darwin",
    }


@app.get("/api/agent")
def get_agent_config():
    return _agent_payload()


@app.post("/api/agent")
def set_agent_config(req: AgentConfigRequest):
    try:
        if req.reset_session and not req.agent:
            agents.reset_session()
        elif req.agent:
            agents.configure(
                req.agent,
                req.project,
                continue_existing=req.continue_existing,
                session_id=req.session_id,
                reset=req.reset_session,
            )
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _agent_payload()


@app.post("/api/agent/pick-folder")
def pick_agent_folder():
    try:
        path = agents.pick_folder_gui()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"path": path}


@app.post("/api/web/open")
def open_web_review(req: WebOpenRequest):
    from .cli import launch_web

    try:
        return launch_web(req.url.strip(), local=req.local)
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get(S)
def review(rid: str):
    with db() as con:
        return get(con, rid)


@app.get(S + "/pages/{v}/{p}")
def page(rid: str, v: int, p: int):
    with db() as con:
        return Response(
            image(con, rid, v, p),
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=3600, immutable"},
        )


@app.get(S + "/elements/{v}/{p}")
def elements(rid: str, v: int, p: int):
    with db() as con:
        get(con, rid)
        items = page_elements(con, rid, v, p)
    return Response(
        json.dumps(items, ensure_ascii=False),
        media_type="application/json",
        headers={"Cache-Control": "private, max-age=3600, immutable"},
    )


def _check_revision(s, batch):
    if s.get("desktop"):
        raise HTTPException(409, "桌面批注请使用 desktop-done")
    if s.get("web"):
        raise HTTPException(409, "网页请使用 web-done 确认完成")
    if batch != s.get("batch"):
        raise HTTPException(409, "批注批次已变更，请重新读取反馈再回传")
    pending = any(c["status"] == "submitted" for c in s["comments"]) or any(
        r["status"] == "submitted" for r in s.get("recordings", [])
    )
    if batch and not pending:
        raise HTTPException(409, "本批次已无待修改的批注，请重新确认")
    return pending


def add(file, rid=None, version=None, batch=None, managed=False, target=None):
    data = file.file.read(50 * 1024 * 1024 + 1)
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "文件上限 50 MB")
    name = Path(file.filename or "").name

    # Validate before rendering so bad revisions fail fast without invoking LibreOffice.
    if rid:
        with db() as con:
            _check_revision(get(con, rid, version), batch)

    # Render outside the SQLite write lock so concurrent desktop/web requests never stall.
    try:
        rendered_pages, structs = render_document(name, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            422, "无法渲染，请检查文件格式、加密或 LibreOffice"
        ) from exc

    encoded_pages = [png(im) for im in rendered_pages]

    with db(True) as con:
        s = (
            get(con, rid, version)
            if rid
            else {
                "id": uuid.uuid4().hex,
                "name": name,
                "version": 0,
                "versions": [],
                "comments": [],
                "status": "draft",
            }
        )
        pending = _check_revision(s, batch)
        v = s["version"] + 1
        old = s["versions"][-1]["pages"] if rid else 0
        changes = []
        n = 0
        for n, (im, raw_png) in enumerate(zip(rendered_pages, encoded_pages), 1):
            if rid:
                prior = (
                    Image.open(io.BytesIO(image(con, rid, v - 1, n)))
                    if n <= old
                    else None
                )
                boxes = [
                    c["box"]
                    for c in s["comments"]
                    if c["page"] == n
                    and (
                        c["status"] == "submitted"
                        if pending
                        else c["status"] != "accepted"
                    )
                ]
                changes.extend(compare(prior, im, boxes, n))
            con.execute(
                "INSERT INTO images VALUES(?,?,?,?)", (s["id"], v, n, raw_png)
            )
            con.execute(
                "INSERT OR REPLACE INTO structures VALUES(?,?,?,?)",
                (s["id"], v, n, json.dumps(structs.get(n, []), ensure_ascii=False)),
            )
        for p in range(n + 1, old + 1):
            changes.append({"page": p, "box": [0, 0, 1, 1], "unexpected": True})
        s["versions"].append(
            {"version": v, "name": name, "pages": n, "changes": changes}
        )
        s["version"] = v
        if managed:
            s["managed"] = True
        if target:
            s.update(linked=True, agent=agents.label(target))
        if managed or s.get("linked") or s.get("managed"):
            rid_key = s["id"]
            s.pop("batch", None)
            s.pop("delivery", None)
            s.pop("sending_at", None)
            # Keep an editable copy for the agent, including revisions uploaded via UI.
            folder = (
                Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
                / "artifacts"
                / rid_key
            )
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            original = folder / (f"v{v}" + Path(name).suffix.lower())
            original.write_bytes(data)
            if managed or target:
                con.execute(
                    "INSERT INTO bindings VALUES(?,?,?,?)",
                    (rid_key, target, v, str(original)),
                )
            else:
                con.execute(
                    "UPDATE bindings SET v=?,path=? WHERE id=?", (v, str(original), rid)
                )
        if rid:
            s["status"] = "review"
            for c in s["comments"]:
                if c["status"] == "open" and pending:
                    s["status"] = "draft"
                elif c["status"] != "accepted":
                    c["status"] = "review"
            for r in s.get("recordings", []):
                if r["status"] == "open" and pending:
                    s["status"] = "draft"
                elif r["status"] != "accepted":
                    r["status"] = "review"
        return save(con, s)


@app.post(R)
def create(
    file: UploadFile, managed: bool = Form(False), use_default: bool = Form(False)
):
    target = None
    if use_default:
        try:
            cfg = agents.settings()
            if cfg["agent"] in agents.CLIENTS:
                target = agents.resolve(cfg=cfg)
        except (ValueError, OSError) as e:
            raise HTTPException(409, str(e)) from e
    return add(file, managed=managed and not target, target=target)


@app.post(S + "/revision")
def revision(
    rid: str, file: UploadFile, version: int = Form(...), batch: str | None = Form(None)
):
    return add(file, rid, version, batch)


class Version(BaseModel):
    version: int


class Note(Version):
    page: int
    text: str = Field(min_length=1, max_length=8000)
    box: tuple[float, float, float, float]


class Decision(Version):
    status: Literal["open", "accepted"]
    reply: str = Field("", max_length=8000)


@app.post(S + "/comments")
def annotate(rid: str, note: Note):
    with db(True) as con:
        s = get(con, rid, note.version)
        x, y, w, h = note.box
        if not (
            note.text.strip()
            and 1 <= note.page <= s["versions"][-1]["pages"]
            and 0 <= x < x + w <= 1.000001
            and 0 <= y < y + h <= 1.000001
        ):
            raise HTTPException(422, "请选择页内区域并填写批注")
        s["comments"].append(
            dict(**note.model_dump(), id=uuid.uuid4().hex, status="open", replies=[])
        )
        s["status"] = "draft"
        return save(con, s)


@app.post(S + "/comments/{cid}")
def decide(rid: str, cid: str, d: Decision):
    with db(True) as con:
        s = get(con, rid, d.version)
        c = comment(s, cid)
        if d.reply.strip():
            c["replies"].append(d.reply.strip())
        c["status"] = d.status
        recompute_status(s)
        return save(con, s)


@app.delete(S + "/comments/{cid}")
def delete_comment(rid: str, cid: str):
    with db(True) as con:
        s = get(con, rid)
        c = comment(s, cid)
        if c["status"] != "open":
            raise HTTPException(409, "只能删除尚未发送的批注")
        s["comments"] = [item for item in s["comments"] if item["id"] != cid]
        recompute_status(s)
        return save(con, s)


@app.post(S + "/recordings")
def add_recording(
    rid: str,
    file: Annotated[UploadFile, File()],
    version: int = Form(...),
    page: int = Form(1),
    duration_ms: int = Form(0),
    note: str = Form(""),
    transcript: str = Form(""),
    keyframes: Annotated[list[UploadFile], File()] = (),
):
    video_bytes = file.file.read(50 * 1024 * 1024 + 1)
    if not video_bytes or len(video_bytes) > 50 * 1024 * 1024:
        raise HTTPException(413, "录制文件为空或超过 50 MB 上限")
    mime = (file.content_type or "video/webm").split(";")[0].strip()
    ext = ".mp4" if "mp4" in mime else (".mov" if "quicktime" in mime else ".webm")
    with db(True) as con:
        s = get(con, rid, version)
        rec_id = uuid.uuid4().hex
        rec_dir = (
            Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
            / "artifacts"
            / rid
            / "recordings"
        )
        rec_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        video_path = rec_dir / f"{rec_id}{ext}"
        video_path.write_bytes(video_bytes)
        kf_paths = []
        for idx, kf in enumerate(keyframes[:8]):
            kb = kf.file.read(8 * 1024 * 1024 + 1)
            if kb and len(kb) <= 8 * 1024 * 1024:
                kf_path = rec_dir / f"{rec_id}-kf-{idx}.png"
                kf_path.write_bytes(kb)
                kf_paths.append(str(kf_path))
        s.setdefault("recordings", []).append(
            {
                "id": rec_id,
                "created": time.time(),
                "version": version,
                "page": max(1, min(page, max(1, s["versions"][-1]["pages"]))),
                "duration_ms": max(0, int(duration_ms)),
                "note": note.strip()[:8000],
                "transcript": transcript.strip()[:8000],
                "mime_type": mime,
                "path": str(video_path),
                "keyframe_paths": kf_paths,
                "status": "open",
            }
        )
        s["status"] = "draft"
        return save(con, s)


@app.get(S + "/recordings/{rec_id}")
def get_recording(rid: str, rec_id: str):
    with db() as con:
        rec = recording_item(get(con, rid), rec_id)
    path = Path(rec["path"])
    if not path.exists():
        raise HTTPException(404, "录制文件不存在")
    return Response(
        path.read_bytes(),
        media_type=rec.get("mime_type", "video/webm"),
        headers={"Cache-Control": "private, max-age=3600, immutable"},
    )


@app.get(S + "/recordings/{rec_id}/keyframes/{idx}")
def get_recording_keyframe(rid: str, rec_id: str, idx: int):
    with db() as con:
        rec = recording_item(get(con, rid), rec_id)
    paths = rec.get("keyframe_paths") or []
    if not (0 <= idx < len(paths)):
        raise HTTPException(404, "关键帧不存在")
    path = Path(paths[idx])
    if not path.exists():
        raise HTTPException(404, "关键帧不存在")
    return Response(
        path.read_bytes(),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600, immutable"},
    )


@app.delete(S + "/recordings/{rec_id}")
def delete_recording(rid: str, rec_id: str):
    with db(True) as con:
        s = get(con, rid)
        rec = recording_item(s, rec_id)
        if rec["status"] != "open":
            raise HTTPException(409, "只能删除尚未发送的录制")
        s["recordings"] = [r for r in s.get("recordings", []) if r["id"] != rec_id]
        recompute_status(s)
        saved = save(con, s)
    for fp in [rec.get("path"), *(rec.get("keyframe_paths") or [])]:
        if fp:
            with suppress(OSError):
                Path(fp).unlink(missing_ok=True)
    return saved


class Submission(Version):
    notify: bool = False
    retry: str | None = None


@app.post(S + "/submit")
def submit(rid: str, d: Submission):
    with db(True) as con:
        s = get(con, rid, d.version)
        if s.get("linked") and not d.notify:
            raise HTTPException(409, "此稿已连接 Agent，请刷新后确认发送")
        if d.retry:
            if (
                not s.get("linked")
                or s.get("batch") != d.retry
                or s.get("delivery") not in ("blocked", "uncertain")
                or s["status"] != "submitted"
            ):
                raise HTTPException(409, "批次已变化，请刷新")
        else:
            has_open = any(c["status"] == "open" for c in s["comments"]) or any(
                r["status"] == "open" for r in s.get("recordings", [])
            )
            if not has_open:
                raise HTTPException(409, "没有新批注")
            for c in s["comments"]:
                if c["status"] == "open":
                    c["status"] = "submitted"
            for r in s.get("recordings", []):
                if r["status"] == "open":
                    r["status"] = "submitted"
            s["status"] = "submitted"
        if not s.get("linked"):
            if s.get("managed"):
                s["batch"] = uuid.uuid4().hex
            return save(con, s)
        tid = con.execute("SELECT thread FROM bindings WHERE id=?", (rid,)).fetchone()[
            0
        ]
        batch = d.retry or uuid.uuid4().hex
        if s.get("delivery") == "sending":
            raise HTTPException(409, "上一批正在发送，请稍后再试")
        s.update(batch=batch, delivery="sending", sending_at=time.time())
        save(con, s)
    # Commit before waking the agent so it can immediately read the batch.
    result, error_reason = agents.deliver_with_reason(tid, s, batch)
    with db(True) as con:
        s = get(con, rid)
        if s.get("batch") == batch:
            s.pop("sending_at", None)
            s["delivery"] = result
            if error_reason:
                s["delivery_error"] = error_reason
            else:
                s.pop("delivery_error", None)
            save(con, s)
        return s


@app.get(S + "/feedback")
def feedback(rid: str, include_accepted: bool = False):
    with db() as con:
        s = get(con, rid)
        comments_out = []
        for c in s["comments"]:
            if not include_accepted and c["status"] == "accepted":
                continue
            elems = page_elements(con, rid, c["version"], c["page"])
            matched = structure.match_elements(elems, c["box"])
            matched_text = " | ".join(
                dict.fromkeys(m["text"] for m in matched if m.get("text"))
            )
            if s.get("desktop"):
                # Token-compact desktop feedback: strip redundant fields & hoisted source_candidates
                compact_matched = [
                    {
                        k: v
                        for k, v in m.items()
                        if k not in ("source_candidates", "box", "overlap", "type")
                    }
                    for m in matched
                ]
                item = {
                    "id": c["id"],
                    "status": c["status"],
                    "text": c["text"],
                    "crop": f"/api/reviews/{rid}/crop/{c['id']}",
                    "matched_elements": compact_matched,
                }
                if c.get("replies"):
                    item["replies"] = c["replies"]
                if elems and elems[0].get("source_candidates"):
                    item["source_candidates"] = elems[0]["source_candidates"]
            else:
                item = {
                    **c,
                    "crop": f"/api/reviews/{rid}/crop/{c['id']}",
                    "current_crop": f"/api/reviews/{rid}/crop/{c['id']}?version={s['version']}"
                    if c["page"] <= s["versions"][-1]["pages"]
                    else None,
                    "original_page": f"/api/reviews/{rid}/pages/{c['version']}/{c['page']}",
                    "matched_elements": matched,
                }
            if matched_text:
                item["matched_text"] = matched_text
            comments_out.append(item)
        recordings_out = [
            {
                "id": r["id"],
                "version": r["version"],
                "page": r["page"],
                "duration_ms": r["duration_ms"],
                "note": r.get("note", ""),
                **({"transcript": r["transcript"]} if r.get("transcript") else {}),
                "status": r["status"],
                "url": f"/api/reviews/{rid}/recordings/{r['id']}",
                "file_path": r["path"],
                "keyframes": [
                    f"/api/reviews/{rid}/recordings/{r['id']}/keyframes/{i}"
                    for i in range(len(r.get("keyframe_paths") or []))
                ],
                "keyframe_paths": r.get("keyframe_paths") or [],
            }
            for r in s.get("recordings", [])
            if include_accepted or r["status"] != "accepted"
        ]
        editable_path = None
        if s.get("batch") and not s.get("web") and not s.get("desktop"):
            row = con.execute(
                "SELECT path FROM bindings WHERE id=? AND v=?", (rid, s["version"])
            ).fetchone()
            if row:
                editable_path = row[0]
    out = {
        "id": rid,
        "version": s["version"],
        "name": s["versions"][-1]["name"],
        "batch": s.get("batch"),
        "delivery": s.get("delivery"),
        "status": s["status"],
        "include_accepted": include_accepted,
        "web": s.get("web", False),
        "desktop": s.get("desktop", False),
        "comments": comments_out,
        "recordings": recordings_out,
    }
    if editable_path:
        out["editable_path"] = editable_path
    return out


@app.get(S + "/crop/{cid}")
def crop(rid: str, cid: str, version: int | None = None):
    with db() as con:
        c = comment(get(con, rid), cid)
        im = Image.open(
            io.BytesIO(
                image(con, rid, c["version"] if version is None else version, c["page"])
            )
        )
        return Response(
            png(im.crop(coords(c["box"], *im.size))), media_type="image/png"
        )


@app.post("/api/client/rpc")
def client_rpc(
    data: dict,
    x_review: Annotated[str | None, Header(alias="X-Review")] = None,
):
    """Fast loopback RPC for native macOS client (avoids 240ms cold Python spawn per click)."""
    if x_review != "1":
        raise HTTPException(403, "missing X-Review header")
    try:
        if data.get("prewarm"):
            from . import client as client_mod

            client_mod.prewarm_async()
            return {"ok": True}
        if data.get("client"):
            from . import client as client_mod

            return client_mod.request(data)
        if data.get("bootstrap"):
            from . import client as client_mod

            maybe_auto_prune()
            client_mod.prewarm_async()
            tid = None
            with suppress(ValueError):
                tid = agents.resolve()
            return {
                "target": tid or "",
                "label": agents.desktop_label(tid),
                "first_run": not (agents.home() / "agent.json").exists(),
            }
        from . import client as client_mod
        from . import desktop as desktop_mod

        maybe_auto_prune()
        res = desktop_mod.send(
            data, data.get("target", os.getenv("T3CODE_THREAD_ID")) or None
        )
        client_mod.invalidate_caches(storage=True)
        return res
    except Exception as exc:  # noqa: BLE001 - return clean error JSON to native client
        return {"error": str(exc)[:300]}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))


DEFAULT_RETENTION_DAYS = 30
_AUTO_PRUNE_INTERVAL = 6 * 3600


def _retention_path() -> Path:
    return agents.home() / "retention.json"


def retention_config() -> dict:
    p = _retention_path()
    days = DEFAULT_RETENTION_DAYS
    last_prune = 0.0
    if p.is_file():
        with suppress(OSError, ValueError, TypeError):
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw_days = int(data.get("days", DEFAULT_RETENTION_DAYS))
                if 0 <= raw_days <= 3650:
                    days = raw_days
                last_prune = float(data.get("last_prune") or 0.0)
    return {"days": days, "last_prune": last_prune}


def _save_retention_config(days: int, last_prune: float) -> None:
    p = _retention_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"days": int(days), "last_prune": float(last_prune)}),
        encoding="utf-8",
    )


def _format_bytes(num: int) -> str:
    n = float(max(0, int(num)))
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "0 B"


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            with suppress(OSError):
                total += (Path(root) / fn).stat().st_size
    return total


def storage_stats() -> dict:
    """Return local review count, disk usage (DB + crops/recordings), and retention setting."""
    home = agents.home()
    cfg = retention_config()
    total = 0
    db_file = home / "review.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_file}{suffix}")
        if p.is_file():
            with suppress(OSError):
                total += p.stat().st_size
    total += _dir_bytes(home / "artifacts")
    count = 0
    if db_file.is_file():
        with suppress(sqlite3.Error), db() as con:
            count = int(con.execute("SELECT count(*) FROM reviews").fetchone()[0])
    return {
        "retention_days": cfg["days"],
        "review_count": count,
        "total_bytes": total,
        "formatted_size": _format_bytes(total),
    }


def _review_timestamp(s: dict, rid: str) -> float:
    times = [
        float(x.get("created") or 0)
        for x in (s.get("comments") or []) + (s.get("recordings") or [])
    ]
    if s.get("created"):
        times.append(float(s["created"]))
    latest = max(times) if times else 0.0
    if latest > 0:
        return latest
    art = agents.home() / "artifacts" / rid
    if art.exists():
        with suppress(OSError):
            return art.stat().st_mtime
    return 0.0


def prune_expired(
    days: int | None = None,
    *,
    clear_all: bool = False,
    vacuum: bool = True,
    min_orphan_age: float = 0.0,
) -> dict:
    """Delete expired (or all) reviews along with their SQLite blobs and on-disk artifacts."""
    cfg = retention_config()
    target_days = cfg["days"] if days is None else int(days)
    if target_days < 0 or target_days > 3650:
        raise ValueError("保留天数必须在 0 到 3650 之间")

    before = storage_stats()["total_bytes"]
    if not clear_all and target_days == 0:
        return {
            "ok": True,
            "deleted": 0,
            "orphans_deleted": 0,
            "freed_bytes": 0,
            "freed_formatted": "0 B",
            **storage_stats(),
        }

    cutoff = time.time() - target_days * 86400
    home = agents.home()
    db_file = home / "review.db"
    deleted_ids: list[str] = []
    live_ids: set[str] = set()

    if db_file.is_file():
        with db(True) as con:
            rows = con.execute("SELECT id, data FROM reviews").fetchall()
            for rid, raw in rows:
                try:
                    s = json.loads(raw)
                except ValueError:
                    s = {}
                ts = _review_timestamp(s, rid)
                if clear_all or (ts > 0 and ts < cutoff):
                    deleted_ids.append(rid)
                else:
                    live_ids.add(rid)
            for rid in deleted_ids:
                for table in ("reviews", "images", "bindings", "structures"):
                    con.execute(f"DELETE FROM {table} WHERE id=?", (rid,))

    art_root = home / "artifacts"
    orphans = 0
    for rid in deleted_ids:
        target_dir = art_root / rid
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
    if art_root.is_dir():
        now = time.time()
        for child in list(art_root.iterdir()):
            if child.is_dir() and child.name not in live_ids:
                if not clear_all and min_orphan_age > 0:
                    with suppress(OSError):
                        if now - child.stat().st_mtime < min_orphan_age:
                            continue
                shutil.rmtree(child, ignore_errors=True)
                orphans += 1

    if vacuum and db_file.is_file() and (deleted_ids or clear_all):
        with suppress(sqlite3.Error):
            con = sqlite3.connect(db_file, timeout=10)
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("VACUUM")
            finally:
                con.close()

    if not clear_all:
        with suppress(OSError):
            _save_retention_config(cfg["days"], time.time())

    after_stats = storage_stats()
    freed = max(0, before - after_stats["total_bytes"])
    return {
        "ok": True,
        "deleted": len(deleted_ids),
        "orphans_deleted": orphans,
        "freed_bytes": freed,
        "freed_formatted": _format_bytes(freed),
        **after_stats,
    }


def set_retention_days(days: int) -> dict:
    """Persist auto-cleanup retention days (0 = never) and immediately prune if > 0."""
    days = int(days)
    if days < 0 or days > 3650:
        raise ValueError("保留天数必须在 0 到 3650 之间")
    cfg = retention_config()
    _save_retention_config(days, cfg["last_prune"])
    if days > 0:
        return prune_expired(days=days, vacuum=True)
    return {"ok": True, "deleted": 0, "freed_bytes": 0, "freed_formatted": "0 B", **storage_stats()}


_AUTO_PRUNE_LOCK = threading.Lock()
_AUTO_PRUNE_RUNNING = False


def maybe_auto_prune() -> None:
    """Throttled non-blocking cleanup invoked on app launch / send (at most once per 6h)."""
    global _AUTO_PRUNE_RUNNING
    cfg = retention_config()
    if cfg["days"] <= 0:
        return
    if (time.time() - cfg["last_prune"]) < _AUTO_PRUNE_INTERVAL:
        return
    with _AUTO_PRUNE_LOCK:
        if _AUTO_PRUNE_RUNNING:
            return
        _AUTO_PRUNE_RUNNING = True

    def _run():
        global _AUTO_PRUNE_RUNNING
        try:
            with suppress(OSError, ValueError, sqlite3.Error):
                prune_expired(days=cfg["days"], vacuum=True, min_orphan_age=300.0)
        finally:
            with _AUTO_PRUNE_LOCK:
                _AUTO_PRUNE_RUNNING = False

    threading.Thread(target=_run, daemon=True).start()


def delete_review(rid: str) -> dict:
    """Delete a single review record and its artifact directory."""
    if not rid or not isinstance(rid, str) or len(rid) > 64 or "/" in rid or "\\" in rid or ".." in rid:
        raise ValueError("无效的记录 ID")
    home = agents.home()
    deleted = 0
    if (home / "review.db").is_file():
        with db(True) as con:
            cur = con.execute("DELETE FROM reviews WHERE id=?", (rid,))
            deleted = cur.rowcount
            for table in ("images", "bindings", "structures"):
                con.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    art_dir = home / "artifacts" / rid
    if art_dir.exists():
        shutil.rmtree(art_dir, ignore_errors=True)
    return {"ok": True, "deleted": deleted, **storage_stats()}

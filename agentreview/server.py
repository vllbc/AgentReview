import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import (
    access,
    agents,
    artifacts,
    browser_sessions,
    deliverable,
    messages,
    privacy,
    standalone,
    structure,
    updater,
    work,
)
from .render import compare, coords, png, render_document


class _ReviewRoute(APIRoute):
    """Use the same reduced JSON view for paired reads and write responses."""
    def get_route_handler(self):
        handle=super().get_route_handler()
        async def handler(request):
            response=await handle(request)
            if (getattr(request.state,"paired_review",False)
                    and response.media_type=="application/json"):
                data=privacy.browser_view(json.loads(response.body),prefix=request.state.browser_prefix)
                headers={k:v for k,v in response.headers.items()
                      if k.lower() not in ("content-length","content-type")}
                return JSONResponse(data,status_code=response.status_code,headers=headers,
                                    background=response.background)
            return response
        return handler


# Freeze the loaded code version. A running process can outlive a package update.
_SERVER_VERSION = updater.current_version()
_SERVICE_INSTANCE = secrets.token_hex(16)
_SERVICE_RUNTIME = standalone.runtime_id()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.router.route_class=_ReviewRoute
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
    access.token()
    return {"agentreview": 4, "rpc": access.RPC_VERSION, "version": _SERVER_VERSION,
            "instance": _SERVICE_INSTANCE, "runtime": _SERVICE_RUNTIME}


@app.post("/api/client/stop")
async def stop_local_service(request:Request,data:dict):
    """Gracefully stop this exact private service after draining in-flight requests."""
    service=getattr(app.state,"service",None)
    path=getattr(app.state,"private_transport",None)
    if not service or not path or request.scope.get("server")!=(path,None):
        raise HTTPException(403,"只能由同一安装的本地客户端停止服务")
    if data.get("instance")!=_SERVICE_INSTANCE:
        raise HTTPException(409,"服务已重启，无需再停止")
    service.should_exit=True
    return Response(status_code=204)


@app.get("/favicon.ico")
def favicon():
    return Response(
        FAVICON_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


_BROWSER_ROUTE=re.compile(r"/api/view/([a-f0-9]{32})(/.*)")


@app.post("/api/pair")
async def pair(request: Request, data: dict):
    scope = access.consume(str(data.get("code", "")))
    if not scope:
        raise HTTPException(403, "请重新运行 agentreview browser")
    channel,secret=browser_sessions.create(scope,request.headers.get("user-agent",""))
    response = Response(status_code=204,headers={"X-AgentReview-Channel":channel})
    response.set_cookie(
        "ar_session",secret,httponly=True,samesite="strict",path="/api/view/"+channel,
        max_age=browser_sessions.LIFETIME
    )
    return response


@app.post("/api/logout")
async def logout(request: Request):
    channel=getattr(request.state,"browser_channel",None)
    if not channel:
        raise HTTPException(403,"请选择浏览器连接")
    browser_sessions.revoke(channel)
    response = Response(status_code=204)
    response.delete_cookie("ar_session", path="/api/view/"+channel)
    return response


@app.get("/api/session")
async def session_scope(request: Request):
    return {"review_id": getattr(request.state, "review_id", None)}


@app.middleware("http")
async def local(request, call_next):
    path=request.url.path
    if path.startswith("/api/"):
        origin=request.headers.get("origin")
        host=request.headers.get("host")
        if ((origin and (not host or origin!="http://"+host)) or
            request.headers.get("sec-fetch-site") in ("cross-site","same-site") or
            (request.method not in ("GET","HEAD") and request.headers.get("x-review")!="1")):
            return Response(status_code=403)
    if path.startswith("/api/") and path not in ("/api/health","/api/pair"):
        key=request.headers.get("x-agentreview-key","")
        transport=getattr(app.state,"private_transport",None)
        private=not transport or request.scope.get("server")== (transport,None)
        native=bool(key) and private and not origin and secrets.compare_digest(key.encode(),access.token().encode())
        match=_BROWSER_ROUTE.fullmatch(path)
        if match:
            channel,suffix=match.groups()
            scope=browser_sessions.scope(channel,request.cookies.get("ar_session"))
            if not scope:
                return Response(status_code=403)
            # Authorize the canonical path before dispatching it to a route.
            path="/api"+suffix
            review_route=path==R or path.startswith(R+"/")
            if path not in ("/api/session","/api/logout"):
                if not review_route and not (scope=="*" and path in (
                        "/api/agent","/api/agent/pick-folder","/api/web/open")):
                    return Response(status_code=403)
                if scope!="*":
                    prefix=f"{R}/{scope}"
                    if not ((path==R and request.method=="GET") or path==prefix or path.startswith(prefix+"/")):
                        return Response(status_code=403)
            request.state.paired_review=review_route
            request.state.browser_channel=channel
            request.state.browser_prefix="/api/view/"+channel
            if scope!="*":
                request.state.review_id=scope
            request.scope["path"]=path
            request.scope["raw_path"]=path.encode("utf-8")
        elif not native:
            return Response(status_code=403)
    response = await call_next(request)
    if path.startswith("/api/") or "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:"
    )
    response.headers["Cross-Origin-Resource-Policy"]="same-origin"
    response.headers["Cross-Origin-Opener-Policy"]="same-origin"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


_INIT_DBS: set[tuple[str, int, int]] = set()
_DB_LOCAL = threading.local()


def _close_cached_db():
    cached = getattr(_DB_LOCAL, "cached", None)
    if cached is not None:
        _DB_LOCAL.cached = None
        with suppress(sqlite3.Error):
            cached[3].close()


@contextmanager
def db(write=False):
    folder = agents.home()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_file = folder / "review.db"
    st = None
    try:
        st = os.lstat(db_file)
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("数据库不能使用符号链接")
    except FileNotFoundError:
        st = None
    key = str(db_file)
    cached = getattr(_DB_LOCAL, "cached", None)
    reused = False
    con = None
    if cached is not None:
        if st is not None and cached[0] == key and cached[1] == st.st_dev and cached[2] == st.st_ino:
            _DB_LOCAL.cached = None
            con = cached[3]
            reused = True
        else:
            _close_cached_db()
    if con is None:
        con = sqlite3.connect(db_file, timeout=100)
        try:
            st = os.lstat(db_file)
            sig = (key, st.st_dev, st.st_ino)
            if sig not in _INIT_DBS:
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
                    con.execute("CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY,ticket TEXT NOT NULL)")
                _INIT_DBS.add(sig)
            with suppress(sqlite3.Error):
                con.execute("PRAGMA synchronous=NORMAL")
                con.execute("PRAGMA temp_store=MEMORY")
                con.execute("PRAGMA mmap_size=67108864")
        except Exception:
            with suppress(sqlite3.Error):
                con.close()
            raise
    broken = False
    try:
        with con:
            if write:
                con.execute("BEGIN IMMEDIATE")
            yield con
    except BaseException:
        broken = True
        raise
    finally:
        if not broken and st is not None and getattr(_DB_LOCAL, "cached", None) is None and not con.in_transaction:
            _DB_LOCAL.cached = (key, st.st_dev, st.st_ino, con)
        elif reused or not broken:
            with suppress(sqlite3.Error):
                con.close()
        else:
            with suppress(sqlite3.Error):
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
    if version is not None and s.get("status")=="transferred":
        raise HTTPException(409,"已转交的历史记录为只读，请查看新批次")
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
        art_dir = artifacts.folder(rid)
        matches = sorted(art_dir.glob(f"v{v}.*")) if art_dir.exists() else []
        for candidate in matches:
            if candidate.suffix.lower() == ".pptx" and artifacts.trusted_file(rid,candidate):
                pages = structure.extract_pptx(candidate.read_bytes())
                return pages.get(p, [])
    return []


def recompute_status(s):
    # A returned item belongs to a later review. Keep its original discussion
    # available without keeping a claimable task alive in the old batch.
    if s.get("status")=="transferred":
        return
    items=s["comments"]+s.get("recordings",[])
    statuses = {c["status"] for c in items if not c.get("follow_up")}
    if items and not statuses:
        s["status"]="returned"
    elif not statuses:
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
        archived=s.pop("batch", None)
        if archived:
            s.setdefault("receipt",archived)
        s.pop("delivery", None)
        s.pop("delivery_error", None)
        s.pop("sending_at", None)


@app.get(R)
def listing(request: Request, all: bool = False):
    scope = getattr(request.state, "review_id", None)
    with db() as con:
        items = []
        for row in con.execute("SELECT data FROM reviews ORDER BY rowid DESC"):
            s = json.loads(row[0])
            if scope and scope != s["id"]:
                continue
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
        s=get(con,rid)
        if "lease" in s and not work.current(s):
            s=work.expire(rid)
        return s


@app.get(S + "/pages/{v}/{p}")
def page(rid: str, v: int, p: int):
    with db() as con:
        return Response(
            image(con, rid, v, p),
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )


@app.get(S + "/elements/{v}/{p}")
def elements(rid: str, v: int, p: int):
    with db() as con:
        get(con, rid)
        items = page_elements(con, rid, v, p)
    return Response(
        json.dumps(items, ensure_ascii=False),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _check_revision(con, s, batch, ticket=None):
    if s.get("status")=="transferred":
        raise HTTPException(409,"已转交的历史记录为只读，请查看新批次")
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
    if batch:
        try:
            work.check(con,s,batch,ticket,finishing=True)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
    return pending


def add(
    file,
    rid=None,
    version=None,
    batch=None,
    managed=False,
    target=None,
    ticket=None,
    source_path=None,
    allow_native_fallback=False,
    local=False, overwrite=False,
):
    from . import revisions
    data = file.file.read(50 * 1024 * 1024 + 1)
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "文件上限 50 MB")
    name = Path(file.filename or "").name

    # Validate before rendering so bad revisions fail fast without invoking LibreOffice.
    if rid:
        with db() as con:
            base = get(con, rid, version)
            _check_revision(con,base, batch,ticket)
            if local and (overwrite or base.get("file_policy", {}).get("auto")):
                try:
                    revisions.preflight(base, source_path, data)
                except (ValueError, OSError) as exc:
                    raise HTTPException(409, str(exc)) from exc

    # Render outside the SQLite write lock so concurrent desktop/web requests never stall.
    native_only = False
    try:
        rendered_pages, structs = render_document(name, data)
    except ValueError as exc:
        if not allow_native_fallback:
            raise HTTPException(422, str(exc)) from exc
        rendered_pages = []
        structs = structure.extract_document_structure_light(name, data)
        native_only = True
    except Exception as exc:
        if not allow_native_fallback:
            raise HTTPException(
                422, "无法渲染，请检查文件格式、加密或 LibreOffice"
            ) from exc
        rendered_pages = []
        structs = structure.extract_document_structure_light(name, data)
        native_only = True

    encoded_pages = [png(im) for im in rendered_pages]

    original = None
    with revisions.transaction() as (con, undo):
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
        pending = _check_revision(con,s, batch,ticket)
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
                    and not c.get("desktop_capture")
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
        if native_only and structs:
            for page_num, elems in sorted(structs.items()):
                con.execute(
                    "INSERT OR REPLACE INTO structures VALUES(?,?,?,?)",
                    (s["id"], v, int(page_num), json.dumps(elems, ensure_ascii=False)),
                )
        for p in range(n + 1, old + 1):
            changes.append({"page": p, "box": [0, 0, 1, 1], "unexpected": True})
        ver_meta = {"version": v, "name": name, "pages": n, "changes": changes}
        if source_path:
            ver_meta["source_path"] = str(source_path)
            ver_meta["local_source"] = local
        ver_meta["snapshot_digest"] = revisions.digest(data)
        if native_only:
            ver_meta["native_only"] = True
        s["versions"].append(ver_meta)
        s["version"] = v
        if native_only:
            s["native_only"] = True
        else:
            s.pop("native_only", None)
        if managed:
            s["managed"] = True
        if target:
            s.update(linked=True, agent=agents.label(target))
        if managed or s.get("linked") or s.get("managed"):
            rid_key = s["id"]
            if rid and batch:
                work.close(con,s,"revision")
                s["completed"]=batch
            s.pop("batch", None)
            s.pop("delivery", None)
            s.pop("delivery_error", None)
            s.pop("sending_at", None)
            # Keep an editable copy for the agent, including revisions uploaded via UI.
            folder = artifacts.folder(rid_key)
            original = folder / (f"v{v}" + Path(name).suffix.lower())
            artifacts.write(original, data)
            if managed or target:
                con.execute(
                    "INSERT INTO bindings VALUES(?,?,?,?)",
                    (rid_key, target, v, str(original)),
                )
            else:
                con.execute(
                    "UPDATE bindings SET v=?,path=? WHERE id=?", (v, str(original), rid)
                )
        prev_deliv = s.get("deliverable") if isinstance(s.get("deliverable"), dict) else {}
        s["deliverable"] = {
            **prev_deliv,
            "kind": "file",
            "name": name,
            "version": v,
            "path": str(source_path) if source_path else (str(original) if original else prev_deliv.get("path", "")),
            "snapshot_path": str(original) if original else prev_deliv.get("snapshot_path", ""),
        }
        revisions.submit(s, source_path, overwrite, undo, local)
        if rid:
            s.pop("verification", None)
            s.pop("pending_verify", None)
            for item in s["comments"]:
                if item["status"] != "accepted" and not item.get("follow_up"):
                    item.pop("verification", None)
            s["status"] = "review"
            for c in s["comments"]:
                if c["status"] == "open" and pending:
                    s["status"] = "draft"
                elif c["status"] != "accepted" and not c.get("follow_up"):
                    c["status"] = "review"
            for r in s.get("recordings", []):
                if r["status"] == "open" and pending:
                    s["status"] = "draft"
                elif r["status"] != "accepted" and not r.get("follow_up"):
                    r["status"] = "review"
            has_verify_anchor = any(
                c["status"] == "review"
                and not c.get("follow_up")
                and isinstance(c.get("desktop_capture"), dict)
                for c in s["comments"]
            )
            if has_verify_anchor or any(r["status"] == "review" and not r.get("follow_up") for r in s.get("recordings", [])):
                s["pending_verify"] = True
                s["completed_at"] = time.time()
            from . import verify as verify_mod

            verify_mod.auto_verify_document_revision(con, s)
        source_path = s["deliverable"]["path"]
        saved = save(con, s)
    if rid:
        work.notify_activity()
        deliverable.notify_revision(
            saved,
            deliverable_path=str(source_path) if source_path else None,
            snapshot_path=str(original) if original else None,
            kind="revision",
        )
    return saved


@app.post(R)
def create(
    request: Request,
    file: UploadFile,
    managed: bool = Form(False),
    use_default: bool = Form(False),
    source_path: str | None = Form(None),
    allow_native_fallback: bool = Form(False),
):
    target = None
    if use_default:
        try:
            cfg = agents.settings()
            if cfg["agent"] in agents.CLIENTS:
                target = agents.resolve(cfg=cfg)
        except (ValueError, OSError) as e:
            raise HTTPException(409, str(e)) from e
    return add(
        file,
        managed=managed and not target,
        target=target,
        source_path=None if getattr(request.state,"browser_channel",None) else source_path,
        local=not getattr(request.state,"browser_channel",None),
        allow_native_fallback=allow_native_fallback,
    )


@app.post(S + "/revision")
def revision(
    request: Request,
    rid: str,
    file: UploadFile,
    overwrite: bool = Form(False),
    version: int = Form(...),
    batch: str | None = Form(None),
    ticket: str | None = Form(None),
    source_path: str | None = Form(None),
    allow_native_fallback: bool = Form(False),
):
    if overwrite and getattr(request.state,"browser_channel",None):
        raise HTTPException(403, "只能在本机覆盖原稿")
    return add(
        file,
        rid,
        version,
        batch,
        overwrite=overwrite,
        ticket=ticket,
        source_path=None if getattr(request.state,"browser_channel",None) else source_path,
        local=not getattr(request.state,"browser_channel",None),
        allow_native_fallback=allow_native_fallback,
    )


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
            dict(**privacy.clean(note.model_dump()), id=uuid.uuid4().hex, status="open", replies=[],created=time.time())
        )
        s["status"] = "draft"
        return save(con, s)


@app.post(S + "/comments/{cid}")
def decide(rid: str, cid: str, d: Decision):
    with db(True) as con:
        s = get(con, rid, d.version)
        c = comment(s, cid)
        if work.rejecting(s) or c.get("follow_up"):
            raise HTTPException(409,"本条已打回，请刷新")
        if s.get("tracked_batch") and c.get("status")=="submitted":
            raise HTTPException(409,"该批次正在处理，请在收到修订后验收")
        work.event(s,"accepted" if d.status=="accepted" else "reopened",item=c,actor="用户",text=d.reply.strip())
        if d.reply.strip():
            c["replies"].append(messages.redact_secrets(d.reply.strip()))
        c["status"] = d.status
        recompute_status(s)
        return save(con, s)


class Answer(BaseModel):
    message: str = Field(min_length=1,max_length=2000)
    expected: int | None = None


@app.post(S + "/answers/{cid}")
def answer_question(rid: str,cid: str,payload: Answer):
    try:
        return work.answer(rid,cid,payload.message,payload.expected)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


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
    with db(True) as con:
        s = get(con, rid, version)
        page = max(1, min(page, s["versions"][-1]["pages"]))
        rec = store_recording(rid, file, version, page, duration_ms, note, transcript, keyframes)
        s.setdefault("recordings", []).append(rec)
        s["status"] = "draft"
        return save(con, s)


def store_recording(rid, file, version, page, duration_ms, note, transcript, keyframes):
    """Write a private attachment. The caller publishes its metadata with the batch."""
    video_bytes = file.file.read(50 * 1024 * 1024 + 1)
    if not video_bytes or len(video_bytes) > 50 * 1024 * 1024:
        raise HTTPException(413, "录制文件为空或超过 50 MB 上限")
    mime = (file.content_type or "video/webm").split(";")[0].strip()
    if mime not in ("video/mp4", "video/webm", "video/quicktime"):
        raise HTTPException(415, "仅支持 MP4、WebM 和 MOV")
    ext = ".mp4" if "mp4" in mime else (".mov" if "quicktime" in mime else ".webm")
    rec_id = uuid.uuid4().hex
    rec_dir = artifacts.folder(rid, "recordings")
    video_path = rec_dir / f"{rec_id}{ext}"
    kf_paths = []
    try:
        artifacts.write(video_path, video_bytes)
        for idx, kf in enumerate(keyframes[:8]):
            kb = kf.file.read(8 * 1024 * 1024 + 1)
            if kb and len(kb) <= 8 * 1024 * 1024:
                kf_path = rec_dir / f"{rec_id}-kf-{idx}.png"
                artifacts.write(kf_path, kb)
                kf_paths.append(str(kf_path))
        return {
            "id": rec_id, "created": time.time(), "version": version, "page": page,
            "duration_ms": max(0, int(duration_ms)),
            "note": messages.redact_secrets(note.strip())[:8000],
            "transcript": messages.redact_secrets(transcript.strip())[:8000],
            "mime_type": mime, "path": str(video_path), "keyframe_paths": kf_paths,
            "status": "open",
        }
    except Exception:
        for path in [video_path, *kf_paths]:
            with suppress(OSError):
                Path(path).unlink(missing_ok=True)
        raise


@app.get(S + "/recordings/{rec_id}")
def get_recording(rid: str, rec_id: str):
    with db() as con:
        rec = recording_item(get(con, rid), rec_id)
    path = Path(rec["path"])
    if not artifacts.trusted_file(rid,path,"recordings"):
        raise HTTPException(404, "录制文件不存在")
    return Response(
        path.read_bytes(),
        media_type=rec.get("mime_type", "video/webm"),
        headers={"Cache-Control": "no-store"},
    )


@app.get(S + "/recordings/{rec_id}/keyframes/{idx}")
def get_recording_keyframe(rid: str, rec_id: str, idx: int):
    with db() as con:
        rec = recording_item(get(con, rid), rec_id)
    paths = rec.get("keyframe_paths") or []
    if not (0 <= idx < len(paths)):
        raise HTTPException(404, "关键帧不存在")
    path = Path(paths[idx])
    if not artifacts.trusted_file(rid,path,"recordings"):
        raise HTTPException(404, "关键帧不存在")
    return Response(
        path.read_bytes(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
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
        if artifacts.trusted_file(rid,fp,"recordings"):
            with suppress(OSError):
                Path(fp).unlink(missing_ok=True)
    return saved


class Submission(Version):
    notify: bool = False
    retry: str | None = None


@dataclass
class NativeBatch:
    """Private prepared items, never populated from the public submission endpoint."""
    target: str | None
    previous_batch: str | None
    request_id: str | None
    fingerprint: str | None
    comments: list[dict]
    recordings: list[dict]


def commit_submission(rid: str, d: Submission, *, rejecting_cid=None, native: NativeBatch | None = None):
    """Publish only the confirmed items and their receipt in a single transaction."""
    with db(True) as con:
        s = get(con, rid, d.version)
        if work.rejecting(s, ignore_cid=rejecting_cid) or work.current(s) or (s.get("batch") and s.get("tracked_batch")==s.get("batch")):
            raise HTTPException(409, "已有领取记录，请先完成本批次或在历史中重新分派")
        if s.get("delivery") == "sending":
            raise HTTPException(409, "上一批正在发送，请稍后再试")
        tid = None
        if s.get("linked"):
            binding = con.execute("SELECT thread FROM bindings WHERE id=?", (rid,)).fetchone()
            if not d.notify or not binding or not binding[0]:
                raise HTTPException(409, "此稿已连接 Agent，请刷新后确认发送")
            tid = binding[0]
        if d.retry:
            if not tid or s.get("batch") != d.retry or s.get("delivery") not in ("blocked", "uncertain") or s["status"] != "submitted":
                raise HTTPException(409, "批次已变化，请刷新")
            if any(artifacts.attachment_missing(rid, item)
                   for item in s["comments"] + s.get("recordings", []) if item["status"] == "submitted"):
                raise HTTPException(409, "截图或录屏附件已移除，请核对文件并重新批注")
        else:
            if native:
                if (s.get("file_policy", {}).get("restored") or tid != native.target
                        or native.previous_batch != s.get("batch")):
                    raise HTTPException(409, "原稿、批次或接收者已变化，请先核对再发送")
                pending = native.comments + native.recordings
                s["comments"].extend(native.comments)
                if native.recordings:
                    s.setdefault("recordings", []).extend(native.recordings)
            else:
                pending = [i for i in s["comments"] + s.get("recordings", []) if i["status"] == "open"]
            if not pending:
                raise HTTPException(409, "没有新批注")
            for item in pending:
                item["status"] = "submitted"
            recompute_status(s)
            s.pop("completed", None)
        s.pop("preparing_until", None)
        if tid or s.get("managed"):
            s["batch"] = d.retry or uuid.uuid4().hex
            if s.get("request_id"):
                s["receipt"] = s["batch"]
        if tid:
            s.pop("delivery_error", None)
            s.update(delivery="sending", sending_at=time.time())
        if native and native.request_id:
            s.setdefault("request_receipts", {})[native.request_id] = {
                "submission_digest": native.fingerprint, "batch": s["batch"],
                "version": d.version,
                "delivery": s.get("delivery", "local"),
                "comment_ids": [c["id"] for c in native.comments],
                "recording_ids": [r["id"] for r in native.recordings],
            }
        work.event(s, "retry" if d.retry else "submitted", actor="用户")
        return tid, save(con, s)


def submit_review(rid: str, d: Submission, *, rejecting_cid: str | None = None):
    tid, s = commit_submission(rid, d, rejecting_cid=rejecting_cid)
    return deliver_submitted(tid, s) if tid else s


def deliver_submitted(tid, submitted):
    """Dispatch after commit. A response from the consumer outranks the transport."""
    rid, batch = submitted["id"], submitted["batch"]
    try:
        result, reason = agents.deliver_with_reason(tid, submitted, batch)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        result, reason = "uncertain", "目标未返回结果，请核对原会话后决定是否重试"
    with db(True) as con:
        s = get(con, rid)
        if s.get("batch") == batch:
            # A late response from an earlier attempt must not replace a
            # newer retry or a receipt that arrived while sending.
            if s.get("delivery") == "sending" and s.get("sending_at") == submitted["sending_at"]:
                work.set_delivery(s, result, reason)
                save(con, s)
            return s
        if s.get("completed") == batch:
            return {**s, "delivery": "received"}
        # A new batch may already be active. Never return its ID as the receipt.
        return {**submitted, "delivery": "reassigned"}


@app.post(S + "/submit")
def submit(rid: str, d: Submission):
    return submit_review(rid, d)


def _previous_comparison(con, state):
    ref=state.get("previous_report")
    if not ref:
        return None
    rid=ref["id"]
    original=con.execute("SELECT data FROM reviews WHERE id=?",(rid,)).fetchone()
    if not original:
        return None
    def receiver(review_id):
        return con.execute("SELECT thread FROM bindings WHERE id=?",(review_id,)).fetchone()
    if receiver(rid)!=receiver(state["id"]):
        return None
    for item in json.loads(original[0]).get("comments",[]):
        if item["id"]!=ref["comment_id"] or item.get("follow_up")!=state["id"]:
            continue
        report=item.get("verification") or {}
        if report.get("report_id")!=ref["report_id"]:
            return None
        paths={}
        for key in ("before_path","after_path","diff_path"):
            root=("crops",) if key=="before_path" else ("verify",item["id"])
            if artifacts.trusted_file(rid,report.get(key),*root):
                paths[key]=report[key]
        return paths or None
    return None


@app.get(S + "/feedback")
def feedback(rid: str, include_accepted: bool = False):
    with db() as con:
        s = get(con, rid)
        if s.get("lease") and not work.current(s):
            s=work.expire(rid)
        previous=_previous_comparison(con,s)
        comments_out = []
        for c in s["comments"]:
            if not include_accepted and (c["status"] == "accepted" or c.get("follow_up") or s["status"]=="transferred"):
                continue
            cap = c.get("desktop_capture") if isinstance(c.get("desktop_capture"), dict) else None
            if cap is not None:
                from .evidence import public_fields

                pub_cap = public_fields(cap)
                doc_match = pub_cap.pop("document_match", None)
                src_cands = pub_cap.pop("source_candidates", None)
                compact_matched = [pub_cap]
                if isinstance(doc_match, dict) and doc_match.get("matched_elements"):
                    compact_matched.extend(doc_match["matched_elements"])
                matched_text = " | ".join(
                    dict.fromkeys(
                        m["text"] for m in compact_matched if isinstance(m, dict) and m.get("text")
                    )
                )
                pages_n = s["versions"][c["version"]-1]["pages"]
                item = {
                    **{k: v for k, v in c.items() if k != "desktop_capture"},
                    "crop": f"/api/reviews/{rid}/crop/{c['id']}",
                    "matched_elements": compact_matched,
                }
                if not (doc_match or {}).get("page") and not c.get("doc_box"):
                    # Storage uses a one-based placeholder, which is not location evidence.
                    item.pop("page", None)
                elif pages_n >= c.get("page", 0) >= 1 and not (cap.get("masks") or cap.get("minimal")):
                    item["original_page"] = f"/api/reviews/{rid}/pages/{c['version']}/{c['page']}"
                if isinstance(doc_match, dict):
                    item["document_match"] = doc_match
                if src_cands:
                    item["source_candidates"] = src_cands
            elif s.get("desktop"):
                # Token-compact desktop feedback: strip redundant fields & hoisted source_candidates
                from .evidence import public_fields
                elems = page_elements(con, rid, c["version"], c["page"])
                matched = structure.match_elements(elems, c["box"])
                matched_text = " | ".join(
                    dict.fromkeys(m["text"] for m in matched if m.get("text"))
                )
                compact_matched=[public_fields(m) for m in matched]
                for element in compact_matched:
                    element.pop("source_candidates",None)
                item = {
                    "id": c["id"],
                    "status": c["status"],
                    "text": c["text"],
                    "crop": f"/api/reviews/{rid}/crop/{c['id']}",
                    "matched_elements": compact_matched,
                }
                if c.get("progress"):
                    item.update(progress=c["progress"], reply=c.get("reply", ""))
                if c.get("replies"):
                    item["replies"] = c["replies"]
                if elems and elems[0].get("source_candidates"):
                    item["source_candidates"] = elems[0]["source_candidates"]
            else:
                elems = page_elements(con, rid, c["version"], c["page"])
                matched = structure.match_elements(elems, c["box"])
                matched_text = " | ".join(
                    dict.fromkeys(m["text"] for m in matched if m.get("text"))
                )
                item = {
                    **c,
                    "crop": f"/api/reviews/{rid}/crop/{c['id']}",
                    "current_crop": f"/api/reviews/{rid}/crop/{c['id']}?version={s['version']}"
                    if 1 <= c["page"] <= s["versions"][-1]["pages"]
                    else None,
                    "original_page": f"/api/reviews/{rid}/pages/{c['version']}/{c['page']}"
                    if 1 <= c["page"] <= s["versions"][-1]["pages"]
                    else None,
                    "matched_elements": matched,
                }
            if c.get("thread"):
                item["thread"]=c["thread"]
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
                **(
                    {"progress": r["progress"], "reply": r.get("reply", "")}
                    if r.get("progress")
                    else {}
                ),
                **({"replies": r["replies"]} if r.get("replies") else {}),
                **({"thread":r["thread"]} if r.get("thread") else {}),
                "url": f"/api/reviews/{rid}/recordings/{r['id']}",
                "file_path": r["path"],
                "keyframes": [
                    f"/api/reviews/{rid}/recordings/{r['id']}/keyframes/{i}"
                    for i in range(len(r.get("keyframe_paths") or []))
                ],
                "keyframe_paths": r.get("keyframe_paths") or [],
            }
            for r in s.get("recordings", [])
            if include_accepted or (r["status"] != "accepted" and not r.get("follow_up") and s["status"]!="transferred")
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
        "lease":work.current(s),
        "claim_required":bool(s.get("tracked_batch")),
        "cursor":s.get("event_seq",0),
        "web": s.get("web", False),
        "desktop": s.get("desktop", False),
        "comments": comments_out,
        "recordings": recordings_out,
    }
    if previous:
        out["previous_comparison"]=previous
    if editable_path:
        out["editable_path"] = editable_path
        if policy := s.get("file_policy"):
            out["revision_mode"] = "auto_replace" if policy.get("auto") else "keep_original"
    if isinstance(s.get("deliverable"), dict):
        deliv = s["deliverable"]
        if deliv.get("path"):
            out["deliverable_path"] = deliv["path"]
        if deliv.get("url"):
            out["deliverable_url"] = deliv["url"]
    return out


@app.get(S + "/crop/{cid}")
def crop(rid: str, cid: str, version: int | None = None):
    with db() as con:
        c = comment(get(con, rid), cid)
        cap = c.get("desktop_capture") if isinstance(c.get("desktop_capture"), dict) else None
        if cap is not None:
            # A dock capture's storage box spans the screenshot, not its source
            # page. Never substitute the whole document for a missing crop.
            if version is not None and version != c["version"]:
                raise HTTPException(404, "此版本没有对应截图，请打开修订文件核对")
            if not artifacts.trusted_file(rid, cap.get("crop_path"), "crops"):
                raise HTTPException(404, "原批注截图已移除，请重新框选")
            return Response(
                Path(cap["crop_path"]).read_bytes(),
                media_type="image/png",
                headers={"Cache-Control": "no-store"},
            )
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
                "active_review": deliverable.get_active_review(),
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
    from .install import atomic_write
    atomic_write(p,json.dumps({"days": int(days), "last_prune": float(last_prune)}))


def _format_bytes(num: int) -> str:
    n = float(max(0, int(num)))
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "0 B"


def _dir_bytes(path: Path) -> int:
    if not path.exists() or path.is_symlink():
        return 0
    total = 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        with suppress(OSError), os.scandir(cur) as it:
            for entry in it:
                with suppress(OSError):
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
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
    for key in ("created","last_action_at","completed_at"):
        if s.get(key):
            times.append(float(s[key]))
    latest = max(times) if times else 0.0
    if latest > 0:
        return latest
    art = artifacts.folder(rid)
    if art.exists():
        with suppress(OSError):
            return art.stat().st_mtime
    return 0.0


def retention_state(s,days):
    """Show the same deadline and protections used by actual cleanup."""
    now=time.time()
    active=(s.get("delivery")=="sending" and now-s.get("sending_at",0)<90
        or work.rejecting(s) or s.get("preparing_until",0)>now
        or work.current(s))
    pending=bool(s.get("pending_verify") or s.get("tracked_batch") or
        s.get("delivery") in ("sending","blocked","uncertain","launched","queued") or
        (s.get("linked") and s.get("batch")) or
        any(i.get("progress") in ("working","question","received","failed")
            for i in s.get("comments",[])+s.get("recordings",[])))
    if active or pending or not days:
        return {"state":"active" if active else "pending" if pending else "keep"}
    ts=_review_timestamp(s,s["id"])
    return {"state":"scheduled","eligible_at":ts+days*86400} if ts else {"state":"unknown"}


def row_revision(raw):
    """An opaque revision for confirming a delete against exactly the row the user saw."""
    return hashlib.sha256(raw.encode()).hexdigest()


def _cleanup_plan(rows,candidates,days,clear_all,project,min_orphan_age):
    now=time.time()
    protected=0
    selected={}
    present=set()
    scope=str(Path(project).expanduser().resolve()) if project else None
    if days or clear_all:
        for rid,raw in rows:
            present.add(rid)
            try:
                s=json.loads(raw)
                if not isinstance(s,dict) or s.get("id")!=rid:
                    raise ValueError("invalid record")
                if scope and s.get("project")!=scope:
                    continue
                artifacts.folder(rid)
                state=retention_state(s,days)
            except (TypeError,ValueError,KeyError,AttributeError):
                protected+=1
                continue
            if state["state"]=="active" or not clear_all and state["state"]=="pending":
                protected+=1
            elif clear_all or (state.get("eligible_at") and state["eligible_at"]<now):
                selected[rid]=row_revision(raw)

    orphans={}
    if (days or clear_all) and not scope:
        for child in candidates:
            if child.name in present or not artifacts.valid_id(child.name) or child.is_symlink() or not child.is_dir():
                continue
            with suppress(FileNotFoundError):
                stat=child.stat()
                if clear_all or now-stat.st_mtime>=min_orphan_age:
                    orphans[child.name]=[stat.st_ino,stat.st_mtime_ns]

    snapshot=row_revision(json.dumps([scope,days,clear_all,selected,orphans],sort_keys=True))
    return list(selected),list(orphans),protected,snapshot


def _remove_artifacts(rid):
    try:
        target=artifacts.folder(rid)
        if target.is_dir():
            shutil.rmtree(target)
        return True
    except FileNotFoundError:
        return True
    except (OSError,ValueError):
        # The orphan remains eligible for retry. Never report a successful wipe.
        return False


def prune_expired(
    days: int | None = None,
    *,
    clear_all: bool = False,
    vacuum: bool = True,
    min_orphan_age: float = 0.0,
    project: str | None = None,
    dry_run: bool=False,
    snapshot: str | None=None,
    _save_days: bool=False,
) -> dict:
    """Plan and confirm the same cleanup. Never expand the user's confirmed scope."""
    cfg=retention_config()
    target_days=cfg["days"] if days is None else int(days)
    if target_days < 0 or target_days > 3650:
        raise ValueError("保留天数必须在 0 到 3650 之间")
    stats=storage_stats()
    home=agents.home()
    db_file=home/"review.db"
    art_root=home/"artifacts"
    if art_root.is_symlink():
        raise ValueError("存储目录是符号链接，已停止清理")
    # Snapshot candidates before reading SQLite. A send commits its row before
    # writing any media, so it cannot become a new orphan in this pass.
    candidates=list(art_root.iterdir()) if not project and art_root.is_dir() else []
    from contextlib import nullcontext
    with db(not dry_run) if db_file.is_file() else nullcontext(None) as con:
        rows=con.execute("SELECT id,data FROM reviews").fetchall() if con else []
        selected,orphans,protected,key=_cleanup_plan(rows,candidates,target_days,clear_all,project,min_orphan_age)
        if snapshot is not None and key!=snapshot:
            raise ValueError("记录或附件已变化，请重新预览后再清理")
        if not dry_run:
            if _save_days:
                _save_retention_config(target_days,time.time())
            for rid in selected:
                for table in ("reviews","images","bindings","structures","claims"):
                    con.execute(f"DELETE FROM {table} WHERE id=?", (rid,))

    if dry_run:
        count=sum(len(files) for rid in selected+orphans for _,_,files in os.walk(artifacts.folder(rid)))
        return {"ok":True,"dry_run":True,"would_delete":len(selected),"file_count":count,
                "orphan_count":len(orphans),"snapshot":key,"protected":protected,
                "deleted":0,"orphans_deleted":0,"freed_bytes":0,"freed_formatted":"0 B",**stats}

    failed={rid for rid in selected+orphans if not _remove_artifacts(rid)}
    if vacuum and db_file.is_file() and (selected or clear_all):
        with suppress(sqlite3.Error):
            con=sqlite3.connect(db_file,timeout=10)
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                con.execute("VACUUM")
            finally:
                con.close()
    if not clear_all and not project and not _save_days and days in (None,cfg["days"]):
        with suppress(OSError):
            _save_retention_config(retention_config()["days"],time.time())
    after=storage_stats()
    freed=max(0,stats["total_bytes"]-after["total_bytes"])
    return {
        "ok":not failed,"deleted":len(selected),"protected":protected,
        "orphans_deleted":len(set(orphans)-failed),"failed_folders":len(failed),
        "freed_bytes":freed,"freed_formatted":_format_bytes(freed),**after,
    }


def set_retention_days(days: int,*,dry_run=False,snapshot=None) -> dict:
    """A new retention period may delete records. Preview before confirming in the app."""
    return prune_expired(days=days,dry_run=dry_run,snapshot=snapshot,_save_days=True)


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


def delete_review(rid: str, *, discard_draft=False, revision=None) -> dict:
    """Delete a single review record and its artifact directory."""
    artifacts.folder(rid)
    home = agents.home()
    deleted = 0
    if (home / "review.db").is_file():
        with db(True) as con:
            row = con.execute("SELECT data FROM reviews WHERE id=?", (rid,)).fetchone()
            if row:
                if revision is not None and revision!=row_revision(row[0]):
                    raise ValueError("记录已更新，请刷新后重新确认")
                s = get(con,rid)
                if (s.get("delivery") == "sending" or work.rejecting(s) or work.current(s)
                    or (s.get("preparing_until",0) > time.time() and not discard_draft)):
                    raise ValueError("这份批注正在处理，请稍后再删除")
                if discard_draft and (s.get("batch") or s.get("receipt") or s.get("completed")):
                    return {"ok":False,"deleted":0}
                deleted = con.execute("DELETE FROM reviews WHERE id=?", (rid,)).rowcount
                for table in ("images", "bindings", "structures", "claims"):
                    con.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    failed=bool(deleted) and not _remove_artifacts(rid)
    return {"ok":not failed,"deleted":deleted,"failed_folders":int(failed),**storage_stats()}

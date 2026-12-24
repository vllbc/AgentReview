"""Interactive Chromium sessions. The website never receives a Python binding."""

import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, UploadFile

from . import agents, artifacts, locate, privacy, work
from .server import Submission, add_recording, db, get, recompute_status, save, submit
from .tool_paths import find_tool


def origin(url):
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username is not None:
        raise ValueError("请输入不含账号密码的 HTTP(S) 地址")
    host = (
        f"[{u.hostname}]" if ":" in u.hostname else u.hostname.encode("idna").decode()
    )
    port = "" if u.port in (None, 443 if u.scheme == "https" else 80) else f":{u.port}"
    return f"{u.scheme}://{host}{port}"


def create(url, tid):
    return create_session("Web · " + origin(url), tid, "web")


def create_session(name, tid, kind, *, request_id=None, submission_digest=None):
    # Desktop delivery validates the exact destination in the transport after
    # commit. A disconnected chat must still leave a recoverable history item.
    if tid and kind != "desktop":
        agents.check(tid)
    rid = uuid.uuid4().hex
    with db(True) as con:
        save(
            con,
            {
                "id": rid,
                **({"preparing_until":time.time()+600} if kind == "desktop" else {}),
                **({"request_id": request_id, "submission_digest": submission_digest} if request_id else {}),
                "name": name,
                "version": 1,
                "versions": [{"version": 1, "name": name, "pages": 0, "changes": []}],
                "status": "draft",
                "comments": [],
                kind: True,
                "linked": bool(tid),
                "agent": agents.label(tid),
                "managed": True,
            },
        )
        if tid:
            con.execute("INSERT INTO bindings VALUES(?,?,?,?)", (rid, tid, 1, None))
    return rid


def report_progress(rid, batch, cid, state, message="",ticket=None):
    if state not in ("received", "working", "question", "ready", "failed"):
        raise ValueError("无效状态")
    with db(True) as con:
        s = get(con, rid)
        work.check(con,s,batch,ticket)
        if state=="question" and not message.strip():
            raise ValueError("请填写需要用户回答的问题")
        for item in s["comments"] + s.get("recordings", []):
            if item["id"] != cid or item["status"] != "submitted":
                continue
            work.received(s)
            work.event(s,state,item=item,text=message.strip()[:1000],
                       actor=(work.current(s) or {}).get("worker") or s.get("agent") or "Agent")
            item.update(
                progress=state, reply=privacy.clean(message)[:1000], updated=time.time()
            )
            save(con, s)
            break
        else:
            raise ValueError("未找到待处理项")
    work.notify_activity()
    return {"id": cid, "progress": state}


def create_native_web(url, tid, *, project=None):
    """Create a lightweight native-browser web review without Playwright."""
    from urllib.parse import urlsplit

    base_origin = origin(url)
    safe = privacy.safe_url(url) or base_origin
    host = urlsplit(safe).netloc or base_origin
    rid = create_session(f"Web · {host}", tid, "web")
    with db(True) as con:
        s = get(con, rid)
        s["native_review"] = True
        s["deliverable"] = {"kind": "web", "name": host, "version": 1, "url": safe}
        if project:
            proj = locate.project_root(project)
            if proj:
                s["project"] = str(proj)
        save(con, s)
    return rid


def complete(rid, batch, kind="web",ticket=None):
    with db(True) as con:
        s = get(con, rid)
        kind_ok = bool(s.get(kind)) or (s.get("web") and s.get("native_review") and kind in ("web", "desktop"))
        if not kind_ok or not batch or s.get("batch") != batch:
            raise ValueError("批次已变更，请重新读取反馈")
        items = s["comments"] + s.get("recordings", [])
        work.check(con,s,batch,ticket,finishing=True)
        work.close(con,s,"completed")
        for item in items:
            if item["status"] == "submitted":
                item["status"] = "review"
        recompute_status(s)
        s["completed"] = batch
        has_desktop_anchor = kind == "desktop" or any(
            item["status"] == "review"
            and not item.get("follow_up")
            and isinstance((item.get("desktop_capture") or {}).get("screen_rect"), list)
            for item in s["comments"]
        )
        if has_desktop_anchor or (s.get("native_review") and any(
            item["status"] == "review" and not item.get("follow_up") for item in items
        )):
            s["pending_verify"] = True
            s["completed_at"] = time.time()
        saved = save(con, s)
    work.notify_activity()
    if saved.get("native_review") or saved.get("deliverable"):
        from . import deliverable

        deliverable.notify_revision(saved, kind="completed")
    return {"id": rid, "completed": batch}


def annotate(rid, item, text, png):
    annotate_batch(rid, [(item, text, png)])


def annotate_batch(rid, batch_items):
    """Persist multiple desktop/web annotations in one atomic SQLite transaction."""
    if not batch_items:
        return
    with db(True) as con:
        s = get(con, rid, 1)
        page_num = int(s["versions"][0]["pages"])
        now = time.time()
        img_rows = []
        struct_rows = []
        for item, text, png in batch_items:
            page_num += 1
            img_rows.append((rid, 1, page_num, png))
            struct_rows.append((rid, 1, page_num, json.dumps([item])))
            s["comments"].append(
                {
                    "id": uuid.uuid4().hex,
                    "version": 1,
                    "page": page_num,
                    "box": item["box"],
                    "text": text,
                    "status": "open",
                    "replies": [],
                    "created": now,
                }
            )
        s["versions"][0]["pages"] = page_num
        con.executemany("INSERT INTO images VALUES(?,?,?,?)", img_rows)
        con.executemany("INSERT INTO structures VALUES(?,?,?,?)", struct_rows)
        s["status"] = "draft"
        save(con, s)


def drafts(s):
    return [i for i in s["comments"] + s.get("recordings", []) if i["status"] == "open"]


class Session:
    def __init__(self, page, url, rid, *, project=None,diagnostics=False):
        from playwright.sync_api import Error

        self.browser_error = Error
        self.page = page
        self.key = origin(url)
        self.rid = rid
        self.project=locate.project_root(project)
        self.diagnostics=diagnostics
        self.cdp = page.context.new_cdp_session(page)
        self.script = (
            (Path(__file__).parent / "static/live.js")
            .read_text()
            .replace("__ORIGIN__", json.dumps(self.key))
        )
        self.ctx = None
        self.shot = None
        self.next_frame = 0
        self.rec = False
        self.next_sync = 0
        self.last_done = None
        self.copy_cache = (None, None)
        self.msg = ""
        self.done = ""
        self.console_errors = []
        self.failed_requests = []
        page.on("framenavigated", self.navigate)
        if diagnostics:
            page.on("console", self._on_console)
            page.on("pageerror", self._on_pageerror)
            page.on("response", self._on_response)

    def _on_console(self, msg):
        if getattr(msg, "type", None) == "error":
            text = privacy.diagnostic(msg.text)
            if text:
                self.console_errors = (self.console_errors + [text])[-8:]

    def _on_pageerror(self, exc):
        text = privacy.diagnostic(exc)
        if text:
            self.console_errors = (self.console_errors + [f"PageError: {text}"])[-8:]

    def _on_response(self, resp):
        if getattr(resp, "status", 0) >= 400:
            u = urlsplit(str(resp.url))
            entry = f"{resp.status} {privacy.safe_route(u.path or '/')}"[:180]
            if entry not in self.failed_requests:
                self.failed_requests = (self.failed_requests + [entry])[-8:]

    def _lookup_react_component(self, selector):
        # React internals exist in the page world, not the isolated overlay.
        try:
            stack = self.page.evaluate(
                """sel => {
                  const nodes = document.querySelectorAll(sel);
                  if (nodes.length!==1) return [];
                  const el=nodes[0];
                  const key = Object.keys(el).find(k => k.startsWith("__reactFiber$") ||
                    k.startsWith("__reactInternalInstance$"));
                  const frames = [];
                  let fiber = el[key];
                  for (let i=0; fiber && i < 24 && frames.length < 3; i++, fiber=fiber.return) {
                    const t = fiber.type;
                    const name = t?.displayName || t?.name || t?.render?.name;
                    if (!name || typeof name !== 'string' || name.startsWith('_')) continue;
                    const frame = {name:name.slice(0,80)};
                    const src = fiber._debugSource;
                    if (typeof src?.fileName === 'string' && Number.isInteger(src.lineNumber)) {
                      if (src.fileName.length <= 2048) frame.file = src.fileName;
                      frame.line = src.lineNumber;
                      frame.column = Number(src.columnNumber) || 1;
                    }
                    frames.push(frame);
                  }
                  return frames;
                }""",
                selector,
            )
            return [locate.component_location(frame,self.project) for frame in stack[:3]
                    if isinstance(frame,dict) and frame.get("name")] if isinstance(stack,list) else []
        except (self.browser_error, RuntimeError, ValueError, TypeError):
            return []

    def navigate(self, frame):
        if frame == self.page.main_frame:
            self.ctx = None
            self.next_sync = 0
            self.shot = None
            self.console_errors = []
            self.failed_requests = []

    def js(self, expr):
        result = self.cdp.send(
            "Runtime.evaluate",
            {"contextId": self.ctx, "expression": expr, "returnByValue": True},
        )
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"]["text"])
        return result["result"].get("value")

    def capture(self, full=False):
        if full:
            width, height = self.page.evaluate(
                "() => [document.documentElement.scrollWidth,document.documentElement.scrollHeight]"
            )
            if width * height > 24_000_000 or max(width, height) > 24000:
                raise ValueError("网页过长，请分段框选")
        if not self.rec:
            self.js("ar.hide(true)")
        try:
            data = self.page.screenshot(
                type="png",
                full_page=full,
                timeout=8000 if full else 3500,
                scale="css",
                mask=[self.page.locator("input,textarea,select,[contenteditable],iframe,[role=textbox],[role=combobox],[data-private],[data-agentreview-mask]")],
                mask_color="#64748b",
            )
            if origin(self.page.url) != self.key or self.ctx is None:
                raise ValueError("页面已切换")
            return data
        finally:
            if self.ctx is not None and not self.rec:
                self.js("ar.hide(false)")

    def frame(self):
        if len(self.frames) >= 300 or time.monotonic() - self.started >= 60:
            self.stop()
            return
        self.frames.append(self.capture())
        self.next_frame = time.monotonic() + 0.14
        if sum(map(len, self.frames)) > 65000000:
            self.stop()

    def stop(self):
        if not self.rec:
            return
        self.rec = False
        frames, self.frames = self.frames, []
        if not frames:
            return
        ffmpeg = find_tool("ffmpeg")
        if not ffmpeg:
            raise ValueError("录制需要安装 FFmpeg")
        duration = max(0.2, time.monotonic() - self.started)
        with tempfile.TemporaryFile() as f:
            subprocess.run(
                [
                    ffmpeg,
                    "-loglevel",
                    "error",
                    "-f",
                    "image2pipe",
                    "-framerate",
                    str(len(frames) / duration),
                    "-i",
                    "pipe:0",
                    "-vf",
                    "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-movflags",
                    "frag_keyframe+empty_moov",
                    "-f",
                    "mp4",
                    "pipe:1",
                ],
                input=b"".join(frames),
                stdout=f,
                check=True,
                timeout=45,
            )
            f.seek(0)
            from io import BytesIO

            from starlette.datastructures import Headers

            add_recording(
                self.rid,
                UploadFile(f, headers=Headers({"content-type": "video/mp4"})),
                version=1,
                page=1,
                transcript="",
                duration_ms=int(duration * 1000),
                note="网页操作演示 " + self.key,
                keyframes=[
                    UploadFile(BytesIO(frames[i]))
                    for i in sorted({0, len(frames) // 2, len(frames) - 1})
                ],
            )
        self.msg = "录制已加入待发列表"

    def action(self, task):
        a = task["action"]
        if a == "capture":
            self.shot = None
            self.shot = self.capture(full=bool(task.get("full")))
        elif a == "add":
            if not self.shot:
                raise ValueError("请重新选择元素")
            item = dict(task["item"])
            item["url"]=privacy.safe_url(self.page.url)
            item["source_kind"]="element" if item.get("selector") else "visual"
            for field in ("component_stack","console_errors","failed_requests"):
                item.pop(field,None)
            if item.get("selector"):
                comp = self._lookup_react_component(item["selector"])
                if comp:
                    item["component"] = comp[0]["name"]
                    item["component_stack"] = comp
                    item["source_kind"]=next(key for key in ("project","page","component")
                        if any(frame["source"]==key for frame in comp))
            if self.console_errors:
                item["console_errors"] = list(self.console_errors[-5:])
            if self.failed_requests:
                item["failed_requests"] = list(self.failed_requests[-5:])
            annotate(
                self.rid, privacy.clean(item), privacy.clean(task["text"]), self.shot
            )
            self.shot = None
            self.msg = "已添加"
        elif a == "undo":
            files_to_remove = []
            with db(True) as con:
                s = get(con, self.rid, 1)
                items = drafts(s)
                if items:
                    last = max(items, key=lambda i: i.get("created", 0))
                    s["comments" if "box" in last else "recordings"].remove(last)
                    if "box" in last:
                        con.execute(
                            "DELETE FROM images WHERE id=? AND v=1 AND p=?",
                            (self.rid, last["page"]),
                        )
                        con.execute(
                            "DELETE FROM structures WHERE id=? AND v=1 AND p=?",
                            (self.rid, last["page"]),
                        )
                        s["versions"][0]["pages"]=max((c["page"] for c in s["comments"]),default=0)
                    else:
                        if last.get("path"):
                            files_to_remove.append(last["path"])
                        files_to_remove.extend(last.get("keyframe_paths") or [])
                    recompute_status(s)
                    save(con, s)
                    self.msg = "已撤回最后一条"
            for fp in files_to_remove:
                if not artifacts.trusted_file(self.rid,fp,"recordings"):
                    continue
                try:
                    Path(fp).unlink(missing_ok=True)
                except OSError:
                    pass
        elif a == "submit":
            with db() as con:
                s = get(con, self.rid)
            result = submit(
                self.rid,
                Submission(version=1, notify=s["linked"], retry=task.get("batch")),
            )
            self.msg = (
                "请检查原对话"
                if result.get("delivery") in ("blocked", "uncertain")
                else "已排队，等待处理" if result.get("delivery")=="queued"
                else "已请求打开终端"
                if result.get("delivery") == "launched"
                else "已提交"
            )
        elif a == "record":
            if not find_tool("ffmpeg"):
                raise ValueError("录制需要安装 FFmpeg")
            self.frames = []
            self.started = time.monotonic()
            self.rec = True
            self.next_frame = time.monotonic() + 0.15
        elif a == "stop":
            self.stop()

    def tick(self):
        if not self.page.url.startswith(self.key + "/"):
            if self.rec:
                self.stop()
            return
        if self.ctx is None:
            frame = self.cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
            self.ctx = self.cdp.send(
                "Page.createIsolatedWorld",
                {"frameId": frame, "worldName": "AgentReview"},
            )["executionContextId"]
            self.js("if(!globalThis.ar){" + self.script + "}")
        task = self.js("globalThis.ar?.take()")
        if task:
            self.done = task["action"]
            try:
                self.action(task)
            except (
                OSError,
                ValueError,
                self.browser_error,
                HTTPException,
                subprocess.SubprocessError,
            ) as exc:
                self.done = "error"
                self.msg = str(exc)[:90]
        if self.rec and time.monotonic() >= self.next_frame:
            try:
                self.frame()
            except (
                OSError,
                ValueError,
                self.browser_error,
                HTTPException,
                subprocess.SubprocessError,
            ):
                self.rec = False
                self.frames = []
                self.msg = "录制中断，请重新录制"
        if not task and not self.msg and time.monotonic() < self.next_sync:
            return
        self.next_sync = time.monotonic() + 0.8
        with db() as con:
            s = get(con, self.rid)
        if s["status"]=="transferred":
            self.rec=False
            self.frames=[]
            self.shot=None
            self.msg="已转交，请从新会话继续"
        elif s.get("completed") != self.last_done:
            self.last_done = s.get("completed")
            self.msg = "修改完成，可刷新查看"
        retry = (
            s.get("batch")
            if s.get("delivery") in ("blocked", "uncertain") and not drafts(s)
            else None
        )
        copy = None
        if s.get("batch") and not s["linked"] and not drafts(s):
            if self.copy_cache[0] == s["batch"]:
                copy = self.copy_cache[1]
            else:
                from . import messages
                from .server import page_elements

                web_entries = []
                with db() as con:
                    for c in s.get("comments", []):
                        if c.get("status") == "submitted":
                            elems = page_elements(con, self.rid, 1, c["page"])
                            el = elems[0] if elems else {}
                            web_entries.append({**el, "text": c.get("text", "")})
                sub_recs = [
                    r for r in s.get("recordings", []) if r.get("status") == "submitted"
                ]
                copy = (
                    messages.web_markdown(self.rid, s["batch"], web_entries, sub_recs)
                    if (web_entries or sub_recs)
                    else f"请读取 AgentReview 网页反馈 {self.rid}，核对批次 {s['batch']}，在授权的项目中修改并验证，完成后调用 review_web_done。"
                )
                self.copy_cache = (s["batch"], copy)
        state = {
            "readonly":s["status"]=="transferred",
            "count": len(drafts(s)),
            "retry": retry,
            "linked": s["linked"],
            "agent": s.get("agent"),
            "waiting": bool(s.get("batch")),
            "copy": copy,
            "recording": bool(self.rec),
        }
        self.js(
            "globalThis.ar?.update(..." + json.dumps([state, self.msg, self.done]) + ")"
        )
        self.done = self.msg = ""


def run(url, local=False, *,project=None,diagnostics=False):
    origin(url)
    if project and not locate.project_root(project):
        raise ValueError("请选择具体项目目录以核对网页源码位置")
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "动态网页批注需要安装可选扩展，请运行 agentreview install-extras web"
        ) from exc
    target = agents.resolve_caller(local=local)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome", headless=False)
        except PlaywrightError:
            browser = pw.chromium.launch(headless=False)
        page = browser.new_page(no_viewport=True)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        rid = create(url, target)
        live = Session(page, url, rid,project=project,diagnostics=diagnostics)
        live.tick()
        print(
            json.dumps(
                {
                    "id": rid,
                    "origin": live.key,
                    "linked": bool(target),
                    "agent": agents.label(target),
                }
            ),
            flush=True,
        )
        while not page.is_closed():
            try:
                live.tick()
                page.wait_for_timeout(110)
            except PlaywrightError:
                if page.is_closed():
                    break
                live.ctx = None
                time.sleep(0.2)

"""Interactive Chromium sessions. The website never receives a Python binding."""

import json
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, UploadFile
from playwright.sync_api import Error, sync_playwright

from . import agents
from .server import Submission, add_recording, db, get, recompute_status, save, submit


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


def create_session(name, tid, kind):
    if tid:
        agents.check(tid)
    rid = uuid.uuid4().hex
    with db(True) as con:
        save(
            con,
            {
                "id": rid,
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


def complete(rid, batch, kind="web"):
    with db(True) as con:
        s = get(con, rid)
        if not s.get(kind) or not batch or s.get("batch") != batch:
            raise ValueError("批次已变更，请重新读取反馈")
        for item in s["comments"] + s.get("recordings", []):
            if item["status"] == "submitted":
                item["status"] = "review"
        recompute_status(s)
        s["completed"] = batch
        if kind == "desktop":
            s["pending_verify"] = True
            s["completed_at"] = time.time()
        save(con, s)
        return {"id": rid, "completed": batch}


def annotate(rid, item, text, png):
    with db(True) as con:
        s = get(con, rid)
        s["versions"][0]["pages"] += 1
        n = s["versions"][0]["pages"]
        con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 1, n, png))
        con.execute(
            "INSERT INTO structures VALUES(?,?,?,?)", (rid, 1, n, json.dumps([item]))
        )
        s["comments"].append(
            {
                "id": uuid.uuid4().hex,
                "version": 1,
                "page": n,
                "box": item["box"],
                "text": text,
                "status": "open",
                "replies": [],
                "created": time.time(),
            }
        )
        s["status"] = "draft"
        save(con, s)


def drafts(s):
    return [i for i in s["comments"] + s.get("recordings", []) if i["status"] == "open"]


class Session:
    def __init__(self, page, url, rid):
        self.page = page
        self.key = origin(url)
        self.rid = rid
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
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)
        page.on("response", self._on_response)

    def _on_console(self, msg):
        if getattr(msg, "type", None) == "error":
            text = " ".join(str(msg.text or "").split())[:220]
            if text:
                self.console_errors = (self.console_errors + [text])[-8:]

    def _on_pageerror(self, exc):
        text = " ".join(str(exc or "").split())[:220]
        if text:
            self.console_errors = (self.console_errors + [f"PageError: {text}"])[-8:]

    def _on_response(self, resp):
        if getattr(resp, "status", 0) >= 400:
            u = urlsplit(str(resp.url))
            entry = f"{resp.status} {u.path or '/'}"[:180]
            if entry not in self.failed_requests:
                self.failed_requests = (self.failed_requests + [entry])[-8:]

    def _lookup_react_component(self, selector: str) -> str:
        if not selector:
            return ""
        try:
            name = self.page.evaluate(
                """(sel) => {
                  const el = document.querySelector(sel);
                  if (!el) return "";
                  const key = Object.keys(el).find(
                    (k) => k.startsWith("__reactFiber$") || k.startsWith("__reactInternalInstance$")
                  );
                  if (!key) return "";
                  let fiber = el[key];
                  for (let hops = 0; fiber && hops < 12; hops++, fiber = fiber.return) {
                    const t = fiber.type;
                    if (typeof t === "function" || (typeof t === "object" && t)) {
                      const n = t.displayName || t.name || t.render?.displayName || t.render?.name;
                      if (n && !String(n).startsWith("_")) return String(n).slice(0, 80);
                    }
                  }
                  return "";
                }""",
                selector,
            )
            return str(name).strip()[:80] if isinstance(name, str) else ""
        except (Error, RuntimeError, ValueError, TypeError):
            return ""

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

    def capture(self):
        if not self.rec:
            self.js("ar.hide(true)")
        try:
            data = self.page.screenshot(
                type="png",
                timeout=3500,
                scale="css",
                mask=[self.page.locator("input,textarea,[contenteditable],iframe")],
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
        duration = max(0.2, time.monotonic() - self.started)
        with tempfile.TemporaryFile() as f:
            subprocess.run(
                [
                    "ffmpeg",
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
            self.shot = self.capture()
        elif a == "add":
            if not self.shot:
                raise ValueError("请重新选择元素")
            item = dict(task["item"])
            if not item.get("component") and item.get("selector"):
                comp = self._lookup_react_component(item["selector"])
                if comp:
                    item["component"] = comp
            if self.console_errors:
                item["console_errors"] = list(self.console_errors[-5:])
            if self.failed_requests:
                item["failed_requests"] = list(self.failed_requests[-5:])
            annotate(self.rid, item, task["text"], self.shot)
            self.shot = None
            self.msg = "已添加"
        elif a == "undo":
            files_to_remove = []
            with db(True) as con:
                s = get(con, self.rid)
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
                    else:
                        if last.get("path"):
                            files_to_remove.append(last["path"])
                        files_to_remove.extend(last.get("keyframe_paths") or [])
                    recompute_status(s)
                    save(con, s)
                    self.msg = "已撤回最后一条"
            for fp in files_to_remove:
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
                else "已请求打开终端"
                if result.get("delivery") == "launched"
                else "已提交"
            )
        elif a == "record":
            if not shutil.which("ffmpeg"):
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
                Error,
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
                Error,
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
        if s.get("completed") != self.last_done:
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


def run(url, local=False):
    origin(url)
    target = agents.resolve(local)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome", headless=False)
        except Error:
            browser = pw.chromium.launch(headless=False)
        page = browser.new_page(no_viewport=True)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        rid = create(url, target)
        live = Session(page, url, rid)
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
            except Error:
                if page.is_closed():
                    break
                live.ctx = None
                time.sleep(0.2)

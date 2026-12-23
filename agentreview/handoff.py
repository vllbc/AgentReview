"""Transfer selected work without giving another conversation the old review ID."""

import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import agents, artifacts, privacy, server, verify, work


def _read(con, rid, expected=None):
    row=con.execute("SELECT data FROM reviews WHERE id=?",(rid,)).fetchone()
    if not row:
        raise ValueError("记录已移除，请刷新历史")
    revision=server.row_revision(row[0])
    if expected and revision!=expected:
        raise ValueError("批注内容或处理状态已变化，请刷新后核对")
    state=server.get(con,rid)
    if state.get("status")=="transferred":
        raise ValueError("本批已转交，请查看新的历史记录")
    if work.rejecting(state) or state.get("delivery")=="sending":
        raise ValueError("上一批仍在发送，请稍后再试")
    if work.current(state):
        raise ValueError("已有处理者领取，请先交回任务")
    items=state["comments"]+state.get("recordings",[])
    pending=verify._waiting(state)
    selected=pending or [c for c in items if not c.get("follow_up")]
    if not selected or any(c["status"]=="open" for c in items):
        raise ValueError("包含未提交的草稿或已打回的条目，请查看原审阅")
    binding=con.execute("SELECT thread,path FROM bindings WHERE id=?",(rid,)).fetchone()
    return state,revision,selected,binding or (None,None)


def _stage_image(con,original,old,stage,folder,page):
    rid=original["id"]
    image=server.image(con,rid,old["version"],old["page"])
    elements=server.page_elements(con,rid,old["version"],old["page"])
    source=elements[0] if elements else {}
    # Copy capture geometry and masks, never element text, paths or old hints.
    keep=("box","type","orig_size","screen_rect","window_rect","window_id",
          "scale","size_pt","masks","bundle_id","appearance")
    evidence={k:source[k] for k in keep if k in source}
    evidence["minimal"]=True
    crop=f"crop-{page}.png"
    artifacts.write(stage/"crops"/crop,image)
    evidence["crop_path"]=str(folder/"crops"/crop)
    raw=source.get("raw_before_path")
    if raw and source.get("baseline_safe"):
        if not artifacts.trusted_file(rid,raw,"crops"):
            raise ValueError("原验收底图缺失，请重新截图")
        clean=f"baseline-{page}.png"
        artifacts.write(stage/"crops"/clean,privacy.mask_image(Path(raw).read_bytes(),source.get("masks")))
        evidence.update(raw_before_path=str(folder/"crops"/clean),baseline_safe=True)
    return evidence


def _stage_recording(rid,old,stage,folder):
    keys=("duration_ms","mime_type")
    new={k:old[k] for k in keys if k in old}
    # New recordings separate the typed note from the window and URL prefix.
    # Earlier recordings have no reliable split, so keep only the video.
    new.update(id=uuid.uuid4().hex,status="submitted",created=time.time(),
               version=1,page=1,note=privacy.clean(old.get("user_note","")),keyframe_paths=[])
    new["user_note"]=new["note"]
    def copy(src,name):
        if not artifacts.trusted_file(rid,src,"recordings"):
            raise ValueError("录屏或关键帧缺失，请核对原附件")
        artifacts.write(stage/"recordings"/name,Path(src).read_bytes())
        return str(folder/"recordings"/name)
    suffix=Path(old["path"]).suffix
    if suffix not in (".mov",".webm",".mp4"):
        raise ValueError("录屏格式不支持转交")
    new["path"]=copy(old["path"],new["id"]+suffix)
    for idx,frame in enumerate(old.get("keyframe_paths",[])):
        new["keyframe_paths"].append(copy(frame,f'{new["id"]}-kf-{idx}.png'))
    return new


def _stage(con,original,selected,binding,stage,folder):
    rid=original["id"]
    kind="desktop" if original.get("desktop") else "web" if original.get("web") else "document"
    doc=kind=="document"
    current=original["versions"][-1]
    name=privacy.clean(current["name"]) if doc else ("Desktop" if kind=="desktop" else "Web")
    state={"id":folder.name,"name":name,"comments":[],"recordings":[],"version":1,
           "managed":True,"versions":[{"name":name,"version":1,"pages":0,"changes":[]}]}
    editable=None
    page_map=[]
    if doc:
        if not artifacts.trusted_file(rid,binding[1]):
            raise ValueError("缺少可编辑的文档副本，请重新上传")
        src=Path(binding[1])
        dest="v1"+src.suffix
        artifacts.write(stage/dest,src.read_bytes())
        editable=str(folder/dest)
        state["versions"][0]["pages"]=current["pages"]
    else:
        state[kind]=True
    for old in selected:
        if old in original.get("recordings",[]):
            rec=_stage_recording(rid,old,stage,folder)
            if doc:
                if old["page"]>current["pages"]:
                    raise ValueError("录屏所在页已移除，请在最新文档中重新标注")
                rec["page"]=old["page"]
                rec["note"]=privacy.clean(old.get("note",""))
                rec["user_note"]=rec["note"]
            state["recordings"].append(rec)
            continue
        page=old["page"] if doc else len(page_map)+1
        if doc and page>current["pages"]:
            raise ValueError("原批注所在页已移除，请在最新文档中重新标注")
        state["comments"].append({"id":uuid.uuid4().hex,"text":privacy.clean(old["text"]),
             "version":1,"page":page,"box":old["box"],"status":"submitted","created":time.time(),"replies":[]})
        if not doc:
            evidence=_stage_image(con,original,old,stage,folder,page)
            page_map.append((old["version"],old["page"],page,evidence))
            state["versions"][0]["pages"]=page
    if not doc and not page_map and any(rec["keyframe_paths"] for rec in state["recordings"]):
        # Never copy a previous unrelated screenshot as a recording thumbnail.
        state["versions"][0]["pages"]=1
    return state,editable,page_map


def _copy_pages(con,original,state,page_map,stage):
    old,new=original["id"],state["id"]
    if not (state.get("web") or state.get("desktop")):
        for table in ("images","structures"):
            con.execute(f"INSERT INTO {table} SELECT ?,1,p,data FROM {table} WHERE id=? AND v=?",
                        (new,old,original["version"]))
        return
    if not page_map:
        for rec in state["recordings"]:
            if rec["keyframe_paths"]:
                # Read a file we just staged; its final path is not live yet.
                frame=Path(rec["keyframe_paths"][0]).name
                con.execute("INSERT INTO images VALUES(?,?,?,?)",
                            (new,1,1,(stage/"recordings"/frame).read_bytes()))
                break
    for v,p,q,evidence in page_map:
        if not con.execute("INSERT INTO images SELECT ?,1,?,data FROM images WHERE id=? AND v=? AND p=?",
                           (new,q,old,v,p)).rowcount:
            raise ValueError("原截图已移除，请刷新历史")
        con.execute("INSERT INTO structures VALUES(?,?,?,?)",(new,1,q,json.dumps([evidence])))


def _begin(con,state,target,editable):
    rid=state["id"]
    if state.get("tracked_batch"):
        work.close(con,state,"superseded")
    state.pop("completed",None)
    state.pop("verification",None)
    state.pop("delivery_error",None)
    state.update(status="submitted",pending_verify=False,linked=True,agent=agents.label(target),
                 batch=uuid.uuid4().hex,delivery="sending",sending_at=time.time())
    work.event(state,"reassigned",actor="用户")
    server.save(con,state)
    con.execute("INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)",(rid,target,state["version"],editable))


def _transfer(rid,target,expected):
    """Stage private files outside the SQLite write lock, publish both records atomically."""
    folder=artifacts.folder(uuid.uuid4().hex)
    folder.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    published=False
    try:
        with tempfile.TemporaryDirectory(prefix=".transfer-",dir=folder.parent) as tmp:
            with server.db() as con:
                original,revision,selected,binding=_read(con,rid,expected)
                state,editable,page_map=_stage(con,original,selected,binding,Path(tmp),folder)
            with server.db(True) as con:
                original,_,selected,current=_read(con,rid,revision)
                if current!=binding:
                    raise ValueError("接收者已变更，请刷新历史")
                _copy_pages(con,original,state,page_map,Path(tmp))
                work.close(con,original,"superseded")
                for item in selected:
                    if item["status"]!="accepted":
                        item["follow_up"]="transferred"
                        item.pop("progress",None)
                        item["status"]="transferred"
                batch=original.pop("batch",None)
                if batch:
                    original.setdefault("receipt",batch)
                original.update(pending_verify=False,status="transferred",delivery="transferred")
                work.event(original,"transferred",actor="用户",batch=batch)
                server.save(con,original)
                _begin(con,state,target,editable)
                os.rename(tmp,folder)
                published=True
        return state
    except Exception:
        if published:
            shutil.rmtree(folder,ignore_errors=True)
        raise


def resend(rid,target,revision=None):
    if not target:
        raise ValueError("当前未绑定接收者，请先选择目标 Agent 会话")
    if agents.is_cli(target):
        cfg=json.loads(target)
        if cfg.get("agent")!="inbox":
            agents.validate(cfg)
    with server.db(True) as con:
        state,rev,selected,binding=_read(con,rid,revision)
        transfer=binding[0]!=target
        if not transfer:
            for item in selected:
                for key in ("progress","reply","verification"):
                    item.pop(key,None)
                item["status"]="submitted"
            _begin(con,state,target,binding[1])
    if transfer:
        state=_transfer(rid,target,rev)
    new_id,batch=state["id"],state["batch"]
    try:
        delivery,error=agents.deliver_with_reason(target,state,batch)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        delivery,error="uncertain","投递结果未知，请先检查接收会话"
    with server.db(True) as con:
        state=server.get(con,new_id)
        if state.get("batch")==batch:
            state.pop("sending_at",None)
            state["delivery"]=delivery
            work.event(state,"delivery_"+delivery)
            if error:
                state["delivery_error"]=privacy.clean(error)
            server.save(con,state)
    return {"ok":delivery in ("sent","launched","queued"),"id":new_id,"batch":batch,
            "delivery":delivery,"agent":agents.label(target),"delivery_error":privacy.clean(error or ""),
            "transferred":transfer}

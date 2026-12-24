"""Short, exclusive batch leases and bounded, review-local activity history.

No agent can list other conversations through these operations. A lease receipt
is returned only by claim, and never placed in review JSON, events or messages.
"""
from __future__ import annotations

import secrets
import time

from . import privacy


def _now():
    return time.time()


def _ttl(value):
    if not isinstance(value,int) or not 30 <= value <= 3600:
        raise ValueError("领取时长应为 30 至 3600 秒")
    return value


def event(s, action, *, text="", item=None, actor="", batch=None):
    seq = int(s.get("event_seq", 0)) + 1
    s["event_seq"] = seq
    row = {"seq":seq, "action":action, "at":_now(), "batch":batch or s.get("batch") or ""}
    if actor:
        row["actor"] = privacy.clean(str(actor))[:80]
    if item:
        row["comment_id"] = item["id"]
    if text:
        row["message"] = privacy.clean(str(text))[:2000]
        if item:
            item["thread"] = [*item.get("thread", [])[-49:], row]
    s["activity"] = [*s.get("activity", [])[-199:], row]
    if action not in ("submitted","renewed") and not action.startswith("delivery_"):
        s["last_action_at"]=row["at"]
    return row


def current(s):
    lease=s.get("lease") or {}
    if lease.get("expires",0) <= _now() or lease.get("batch") != s.get("batch"):
        return None
    return lease


def rejecting(s, ignore_cid=None):
    return any(
        c.get("id") != ignore_cid and c.get("rejecting_until", 0) > _now()
        for c in s.get("comments", [])
    )


def _batch(s,batch):
    if rejecting(s):
        raise ValueError("批注正在打回，请稍后再试")
    if not batch or s.get("batch")!=batch:
        raise ValueError("批次已更新，请重新读取反馈")
    if not any(x.get("status")=="submitted" for x in s.get("comments",[])+s.get("recordings",[])):
        raise ValueError("该批次已完成")


def set_delivery(s, result, reason=None):
    """Keep the current batch and its native restart receipt in sync."""
    s["delivery"] = result
    s.pop("sending_at", None)
    s.pop("delivery_error", None)
    if reason:
        s["delivery_error"] = privacy.clean(reason)
    for receipt in s.get("request_receipts", {}).values():
        if receipt.get("batch") == s["batch"]:
            receipt["delivery"] = result
    event(s, "delivery_" + result)


def received(s):
    """Only called after validating a consumer action against the live batch."""
    if s.get("linked") and s.get("batch") and s.get("delivery") != "received":
        set_delivery(s, "received")


def notify_activity():
    """Send only a wakeup, scoped to this data directory, after commit."""
    from . import deliverable
    deliverable.post_native_notification("local.agentreview.activity")


def acknowledge(rid, batch):
    """An exact CLI/MCP fetch succeeded, including the local attachments."""
    from .server import db, get, save
    with db(True) as con:
        s = get(con, rid)
        _batch(s, batch)
        changed = s.get("linked") and s.get("delivery") != "received"
        if changed:
            received(s)
            save(con, s)
    if changed:
        notify_activity()
    return s.get("delivery"), s.get("event_seq", 0)


def check(con,s,batch,ticket=None,*,finishing=False):
    _batch(s,batch)
    if ticket or s.get("tracked_batch") == batch or s.get("lease"):
        lease=current(s)
        if not lease:
            raise ValueError("领取已到期或交回，请重新领取")
        row=con.execute("SELECT ticket FROM claims WHERE id=?",(s["id"],)).fetchone()
        if not row or not isinstance(ticket,str) or not secrets.compare_digest(ticket.encode(),row[0].encode()):
            raise ValueError("这批反馈已由其他处理者领取")
    if finishing:
        for item in s["comments"] + s.get("recordings",[]):
            if item["status"]!="submitted":
                continue
            status=item.get("progress")
            # Old integrations can finish an untracked batch in a single call.
            if status!="ready" and (s.get("tracked_batch")==batch or status):
                raise ValueError("尚有批注未处理完，请逐条更新后再完成")


def close(con,s,action,*,reason="",actor=""):
    if action in ("completed", "revision"):
        received(s)
    if action in ("expired","released","handback"):
        for item in s["comments"] + s.get("recordings",[]):
            if item.get("status")=="submitted" and item.get("progress") in ("working","received"):
                item.pop("progress",None)
                item.pop("reply",None)
    lease=s.pop("lease",{})
    con.execute("DELETE FROM claims WHERE id=?",(s["id"],))
    event(s,action,text=reason,actor=actor or lease.get("worker",""))
    if action in ("completed","revision","superseded"):
        s.pop("tracked_batch",None)


def claim(rid,batch,worker,ttl=900):
    from .server import db, get, save
    worker=privacy.clean(" ".join(str(worker or "").split()))[:80]
    if not worker:
        raise ValueError("请填写处理者名称")
    ttl=_ttl(ttl)
    with db(True) as con:
        s=get(con,rid)
        _batch(s,batch)
        if current(s):
            raise ValueError("这批反馈已被领取，请等待交回或到期")
        if s.get("lease"):
            close(con,s,"expired")
        ticket=secrets.token_hex(24)
        now=_now()
        lease={"claim_id":secrets.token_hex(12),"worker":worker,"batch":batch,"started":now,"expires":now+ttl}
        con.execute("INSERT OR REPLACE INTO claims VALUES(?,?)",(rid,ticket))
        s.update(lease=lease,tracked_batch=batch)
        received(s)
        event(s,"claimed",actor=worker)
        save(con,s)
    notify_activity()
    return {"id":rid,**lease,"ticket":ticket}


def renew(rid,batch,ticket,ttl=900):
    from .server import db, get, save
    with db(True) as con:
        s=get(con,rid)
        check(con,s,batch,ticket)
        if not current(s):
            raise ValueError("请先领取本批反馈")
        lease=s["lease"]
        lease["expires"]=_now()+_ttl(ttl)
        event(s,"renewed",actor=lease["worker"])
        save(con,s)
        return {"id":rid,**lease}


def handback(rid,batch,ticket,reason="",*,by_user=False,claim_id=None):
    from .server import db, get, save
    with db(True) as con:
        s=get(con,rid)
        _batch(s,batch)
        if not by_user:
            check(con,s,batch,ticket)
        if not current(s):
            raise ValueError("当前没有正在处理的领取记录")
        if by_user and claim_id!=s["lease"].get("claim_id"):
            raise ValueError("处理者已变更，请刷新后确认")
        close(con,s,"released" if by_user else "handback",reason=reason,actor="用户" if by_user else "")
        save(con,s)
    notify_activity()
    return {"id":rid,"batch":batch,"released":True}


def expire(rid):
    """Only write if the lease has actually expired. Multiple readers are safe."""
    from .server import db, get, save
    with db(True) as con:
        s=get(con,rid)
        if s.get("lease") and not current(s):
            close(con,s,"expired")
            save(con,s)
        return s


def activity(rid,after=0,wait=0):
    """Read a finite event window, never holding a database transaction while waiting."""
    from .server import db, get
    after=max(0,int(after))
    end=time.monotonic()+max(0,min(int(wait),120))
    while True:
        with db() as con:
            s=get(con,rid)
        if s.get("lease") and not current(s):
            s=expire(rid)
        events=[e for e in s.get("activity",[]) if e["seq"]>after]
        left=end-time.monotonic()
        if events or left<=0:
            return {"id":rid,"batch":s.get("batch"),"lease":current(s),
                    "cursor":s.get("event_seq",0),"events":events,
                    "truncated":bool(events and events[0]["seq"]>after+1)}
        time.sleep(min(left,0.35))


def answer(rid, cid, message, expected=None):
    from .server import db, get, save
    answer=privacy.clean(str(message or "").strip())[:2000]
    if not answer:
        raise ValueError("请填写回复")
    with db(True) as con:
        s=get(con,rid)
        for item in s.get("comments",[])+s.get("recordings",[]):
            if item["id"]!=cid:
                continue
            history=item.get("thread",[])
            if (item.get("progress")!="question" or item.get("status")!="submitted"
                or (expected and (not history or expected!=history[-1].get("seq")))):
                raise ValueError("问题已更新，请刷新后重新确认")
            event(s,"answer",item=item,text=answer,actor="用户")
            item["replies"]=[*item.get("replies",[])[-49:],answer]
            item.update(progress="received",reply=answer,updated=_now())
            save(con,s)
            return {"ok":True,"id":rid,"comment_id":cid}
    raise ValueError("原批注已不存在")

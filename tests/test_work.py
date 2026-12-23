"""Competing agents, dropped replies, handbacks and durable review history."""
import io
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from test_safety import shot

from agentreview import client, desktop, live, server, work


@pytest.fixture
def job(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    res=desktop.send({"items":[shot(),shot("blue")]},None)
    rid=res["id"]
    ids=[c["id"] for c in server.feedback(rid)["comments"]]
    return rid,res["batch"],ids


def test_claim_atomicity_renew_expiry_and_stale_worker(job,monkeypatch):
    rid,batch,ids=job
    def acquire(i):
        try:
            return work.claim(rid,batch,f"worker-{i}",ttl=60)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        winners=[result for result in pool.map(acquire,range(16)) if result]
    assert len(winners)==1
    result=winners[0]
    ticket=result["ticket"]
    visible=[server.feedback(rid),client.history(),work.activity(rid)]
    assert ticket not in json.dumps(visible)
    assert visible[0]["lease"]["worker"] == result["worker"]
    with pytest.raises(ValueError):
        live.report_progress(rid,batch,ids[0],"ready")
    with pytest.raises(ValueError):
        client.request({"client":"resend_history","id":rid,"target":"t3-demo"})
    renewed=work.renew(rid,batch,ticket,ttl=300)
    assert renewed["expires"] > result["expires"]
    now=time.time()
    monkeypatch.setattr(work,"_now",lambda:now+400)
    other=work.claim(rid,batch,"another")
    assert ticket!=other["ticket"]
    with pytest.raises(ValueError):
        live.complete(rid,batch,"desktop",ticket=ticket)
    assert "expired" in [e["action"] for e in work.activity(rid)["events"]]


def test_discussion_survives_reassignment_and_all_items_required(job):
    rid,batch,ids=job
    ticket=work.claim(rid,batch,"A")["ticket"]
    live.report_progress(rid,batch,ids[1],"question","Which shade?",ticket=ticket)
    cursor=work.activity(rid)["cursor"]
    client.request({"client":"answer_question","id":rid,"comment_id":ids[1],"answer":"navy"})
    assert [e["action"] for e in work.activity(rid,after=cursor)["events"]]==["answer"]
    work.handback(rid,batch,ticket,reason="blocked on sk-proj-"+"b"*25)
    assert "sk-proj" not in json.dumps(work.activity(rid))
    with pytest.raises(ValueError):
        live.report_progress(rid,batch,ids[1],"ready",ticket=ticket)
    replacement=work.claim(rid,batch,"B")["ticket"]
    live.report_progress(rid,batch,ids[1],"ready","fixed",ticket=replacement)
    with pytest.raises(ValueError):
        live.complete(rid,batch,"desktop",ticket=replacement)
    live.report_progress(rid,batch,ids[0],"ready",ticket=replacement)
    live.complete(rid,batch,"desktop",ticket=replacement)
    fb=server.feedback(rid)
    assert not fb.get("lease")
    assert [m["message"] for m in fb["comments"][1]["thread"]] == ["Which shade?","navy","fixed"]
    assert work.activity(rid)["events"][-1]["action"]=="completed"
    with pytest.raises(ValueError):
        work.claim(rid,batch,"stale")


def test_watch_wakes_on_user_activity_and_resend_invalidates_old_batch(job,monkeypatch):
    rid,batch,ids=job
    before=work.activity(rid)["cursor"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiter=pool.submit(work.activity,rid,after=before,wait=2)
        live.report_progress(rid,batch,ids[0],"working","started")
        result=waiter.result(timeout=3)
    assert result["events"][-1]["action"]=="working"
    monkeypatch.setattr(desktop.agents,"deliver_with_reason",lambda *args:("sent",None))
    client.request({"client":"resend_history","id":rid,"target":"t3-demo"})
    assert server.feedback(rid)["batch"]!=batch
    with pytest.raises(ValueError):
        live.complete(rid,batch,"desktop")


def test_protect_document_revision_and_waiting_questions(job):
    def file():
        image=io.BytesIO()
        Image.new("RGB",(32,32),"white").save(image,"PNG")
        image.seek(0)
        return UploadFile(filename="file.png",file=image)
    doc=server.add(file(),managed=True)
    rid=doc["id"]
    c=server.annotate(rid,server.Note(version=1,page=1,text="note",box=(0,0,1,1)))["comments"][0]
    batch=server.submit(rid,server.Submission(version=1))["batch"]
    ticket=work.claim(rid,batch,"doc-worker")["ticket"]
    with pytest.raises(HTTPException):
        server.add(file(),rid,1,batch)
    live.report_progress(rid,batch,c["id"],"question","confirm?",ticket=ticket)
    with pytest.raises(HTTPException):
        server.add(file(),rid,1,batch,ticket=ticket)
    client.request({"client":"answer_question","id":rid,"comment_id":c["id"],"answer":"yes"})
    live.report_progress(rid,batch,c["id"],"ready",ticket=ticket)
    result=server.add(file(),rid,1,batch,ticket=ticket)
    assert result["version"]==2 and not result.get("lease")


def test_cli_round_trip_and_no_sensitive_history(job):
    rid,batch,ids=job
    def cli(*args):
        return json.loads(subprocess.check_output(
            [sys.executable,"-m","agentreview.cli",*args], env=os.environ.copy(), text=True,
            cwd=Path(__file__).resolve().parents[1],timeout=10))
    ticket=cli("claim",rid,batch,"--worker","QA")["ticket"]
    cli("progress",rid,batch,ids[0],"working","--ticket",ticket)
    cli("handback",rid,batch,"--ticket",ticket,"--reason","later")
    events=cli("activity",rid)
    assert events["events"][-1]["action"]=="handback"
    assert ticket not in json.dumps(events)


def test_expiry_emitted_once_even_with_many_readers(job, monkeypatch):
    rid, batch, ids = job
    lease=work.claim(rid,batch,"same name",ttl=30)
    live.report_progress(rid,batch,ids[0],"working",ticket=lease["ticket"])
    live.report_progress(rid,batch,ids[1],"question","confirm?",ticket=lease["ticket"])
    monkeypatch.setattr(work, "_now", lambda:lease["expires"]+1)
    readers=[lambda:work.activity(rid),lambda:client.history(),lambda:server.review(rid),lambda:server.feedback(rid)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda read:read(),readers*3))
    state=server.review(rid)
    assert not state.get("lease")
    assert not state["comments"][0].get("progress")
    assert state["comments"][1]["progress"]=="question"
    assert [e["action"] for e in state["activity"]].count("expired")==1
    assert client.history()["items"][0]["retention"]["state"]=="pending"


def test_stale_recall_cannot_release_new_claim_even_with_same_name(job,monkeypatch):
    rid,batch,_ids=job
    now=time.time()
    monkeypatch.setattr(work,"_now",lambda:now)
    previous=work.claim(rid,batch,"same name")
    command={"client":"release_work","id":rid,"batch":batch,"claim_id":previous["claim_id"]}
    work.handback(rid,batch,previous["ticket"])
    replacement=work.claim(rid,batch,"same name")
    with pytest.raises(ValueError,match="刷新"):
        client.request(command)
    assert work.current(server.review(rid))["claim_id"]==replacement["claim_id"]
    assert client.request(dict(command,claim_id=replacement["claim_id"]))["released"]
    assert not work.current(server.review(rid))

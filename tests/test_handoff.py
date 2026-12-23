"""Reassignments create a reduced, independent copy for a different recipient."""
import base64
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import UploadFile
from test_safety import shot

from agentreview import agents, client, desktop, live, server, verify, work


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    monkeypatch.setattr(agents,"check",lambda *_:None)
    calls=[]
    monkeypatch.setattr(agents,"deliver_with_reason",lambda tid,s,b:(calls.append((tid,s["id"],b)) or "sent",None))
    return calls


def test_cross_recipient_never_transfers_hidden_context_or_closed_items(isolated):
    original=desktop.send({"items":[shot(text="accepted"),shot(text="still open",window="private-window",
        document="/private/doc",url="https://example.org/personal",ocr_text="old-ocr",element={"title":"private-button"})]},"A")
    rid=original["id"]
    a,b=server.feedback(rid)["comments"]
    live.report_progress(rid,original["batch"],b["id"],"question","previous discussion")
    work.answer(rid,b["id"],"original reply")
    verify.accept_verification(rid,a["id"])
    sent=client.request({"client":"resend_history","id":rid,"target":"B"})
    assert sent["ok"] and sent["id"]!=rid and len(isolated)==2
    feedback=server.feedback(sent["id"],include_accepted=True)
    assert [c["text"] for c in feedback["comments"]]==["still open"]
    assert feedback["comments"][0]["id"]!=b["id"]
    payload=json.dumps([feedback,work.activity(sent["id"]),server.review(sent["id"])])
    for value in ("private-window","previous discussion","original reply","old-ocr","example.org","private-button","/private/doc",rid):
        assert value not in payload
    assert not server.review(rid).get("batch")
    with pytest.raises(ValueError):
        live.complete(rid,original["batch"],"desktop")
    with pytest.raises(ValueError):
        client.request({"client":"resend_history","id":rid,"target":"C"})
    server.delete_review(rid)
    assert Path(feedback["comments"][0]["matched_elements"][0]["crop_path"]).is_file()


def test_same_recipient_preserves_discussion_and_rejects_stale_confirmations(isolated):
    original=desktop.send(shot(),"A")
    rid=original["id"]
    entry=client.history()["items"][0]
    cid=entry["entries"][0]["comment_id"]
    live.report_progress(rid,original["batch"],cid,"question","original question")
    with pytest.raises(ValueError,match="刷新"):
        client.request({"client":"resend_history","id":rid,"target":"A","revision":entry["revision"]})
    assert len(isolated)==1
    sent=client.request({"client":"resend_history","id":rid,"target":"A"})
    assert sent["id"]==rid and len(isolated)==2
    assert server.feedback(rid)["comments"][0]["thread"][0]["message"]=="original question"


def test_concurrent_moves_only_one_receiver_and_original_still_readable(isolated):
    original=desktop.send(shot(),"A")
    entry=client.history()["items"][0]
    def transfer(tid):
        try:
            return client.request({"client":"resend_history","id":original["id"],"target":tid,"revision":entry["revision"]})
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        winners=[r for r in pool.map(transfer,"BCDE") if r]
    assert len(winners)==1 and len(isolated)==2
    assert server.storage_stats()["review_count"]==2


def test_transfer_documents_preserves_only_the_current_editable_file(tmp_path,isolated):
    png=base64.b64decode(shot()["png"])
    doc=server.add(UploadFile(filename="design.png",file=io.BytesIO(png)),managed=True)
    rid=doc["id"]
    server.annotate(rid,server.Note(version=1,page=1,text="change heading",box=(0,0,1,1)))
    server.submit(rid,server.Submission(version=1))
    sent=client.request({"client":"resend_history","id":rid,"target":"B"})
    feedback=server.feedback(sent["id"])
    path=Path(feedback["editable_path"])
    assert path.read_bytes()==png and sent["id"] in path.parts
    assert feedback["version"]==1 and feedback["comments"][0]["text"]=="change heading"
    server.delete_review(rid)
    assert path.read_bytes()==png


def test_copy_failure_does_not_invalidate_or_deliver(tmp_path,isolated,monkeypatch):
    from agentreview import artifacts
    original=desktop.send(shot(),"A")
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(artifacts,"write",fail)
    with pytest.raises(OSError):
        client.request({"client":"resend_history","id":original["id"],"target":"B"})
    assert len(isolated)==1 and server.review(original["id"])["batch"]==original["batch"]
    assert server.storage_stats()["review_count"]==1
    assert len(list((tmp_path/"artifacts").iterdir()))==1


def test_transfer_live_review_is_readonly_and_drops_page_identifiers(isolated):
    from fastapi import HTTPException
    rid=live.create("https://example.org/private", "A")
    element={"box":[0.1,0.1,0.7,0.7],"type":"web","selector":"#private","text":"previous title",
             "url":"https://example.org/private","component_stack":[{"name":"PreviousComponent"}]}
    image=base64.b64decode(shot()["png"])
    live.annotate(rid,element,"change only this",image)
    server.submit(rid,server.Submission(version=1,notify=True))
    moved=client.request({"client":"resend_history","id":rid,"target":"B"})
    new=moved["id"]
    assert server.feedback(rid)["comments"]==[]
    assert server.feedback(rid,True)["comments"][0]["status"]=="transferred"
    assert server.review(new)["web"] and server.feedback(new)["comments"][0]["box"]==element["box"]
    for old_value in ("example.org","#private","PreviousComponent","previous title"):
        assert old_value not in json.dumps(server.feedback(new))
    with pytest.raises(HTTPException) as error:
        live.annotate(rid,element,"late edit",image)
    assert error.value.status_code==409
    with pytest.raises(HTTPException):
        server.submit(rid,server.Submission(version=1,notify=True))
    server.delete_review(rid)
    with server.db() as con:
        assert server.image(con,new,1,1)==image
    live.complete(new,moved["batch"])


def test_transfer_recording_and_multisection_document(monkeypatch,isolated):
    from fastapi import HTTPException
    from PIL import Image
    from starlette.datastructures import Headers
    frame=base64.b64decode(shot("blue")["png"])
    monkeypatch.setattr(server,"render_document",lambda *_:([Image.new("RGB",(32,32),c) for c in ("green","blue","red")],{}))
    doc=server.add(UploadFile(filename="draft.pdf",file=io.BytesIO(b"editable file")),managed=True)
    rid=doc["id"]
    server.annotate(rid,server.Note(version=1,page=3,text="third page",box=(0,0,1,1)))
    server.add_recording(rid,UploadFile(file=io.BytesIO(b"recording"),headers=Headers({"content-type":"video/mp4"})),
        version=1,page=2,duration_ms=1200,note="see change",transcript="",keyframes=[UploadFile(file=io.BytesIO(frame))])
    server.submit(rid,server.Submission(version=1))
    sent=client.request({"client":"resend_history","id":rid,"target":"B"})
    with pytest.raises(HTTPException):
        server.add(UploadFile(filename="draft.pdf",file=io.BytesIO(b"replacement")),rid=rid)
    server.delete_review(rid)
    new=sent["id"]
    feedback=server.feedback(new)
    assert feedback["comments"][0]["page"]==3
    with server.db() as con:
        assert Image.open(io.BytesIO(server.image(con,new,1,1))).getpixel((0,0))==(0,128,0)
    assert len(feedback["recordings"])==1
    rec=feedback["recordings"][0]
    assert rec["page"]==2 and rec["note"]=="see change"
    assert Path(rec["file_path"]).read_bytes()==b"recording"
    assert Path(rec["keyframe_paths"][0]).read_bytes()==frame


def test_receipt_for_copy_cannot_replay_after_transfer(isolated):
    import uuid
    data={"request_id":str(uuid.uuid4()),"items":[shot()],"copy_markdown":True,"manual_only":True}
    res=desktop.send(data,None)
    client.request({"client":"resend_history","id":res["id"],"target":"B"})
    with pytest.raises(ValueError,match="已更新"):
        desktop.send(data,None)
    assert len(isolated)==1


def test_approved_then_moved_cannot_be_reopened_through_old_verification(isolated):
    res=desktop.send(shot(),"A")
    rid=res["id"]
    verify.accept_verification(rid)
    assert client.history()["items"][0]["status"]=="approved"
    moved=client.request({"client":"resend_history","id":rid,"target":"B"})
    assert len(server.feedback(moved["id"])["comments"])==1
    with pytest.raises(ValueError,match="转交"):
        verify.accept_verification(rid)
    assert server.review(rid)["status"]=="transferred"

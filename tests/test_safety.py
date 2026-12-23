import base64
import io
import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentreview import access, client, desktop, live, server, verify


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)


def shot(color="white", **extra):
    stream = io.BytesIO()
    Image.new("RGB", (160, 100), color).save(stream, "PNG")
    return {
        "text": "check",
        "png": base64.b64encode(stream.getvalue()).decode(),
        "screen_rect": [0, 0, 160, 100],
        "source_candidates": [],
        **extra,
    }


def test_redaction_survives_history_and_recapture(tmp_path):
    secret = "sk-proj-" + "a" * 24
    item = shot(
        raw_png=shot("red")["png"],
        masks=[[0.25, 0.1, 0.75, 0.5]],
        window=secret,
        ocr_text=secret,
        element={"title": secret},
        source_candidates=[{"path": "main.py", "snippet": secret}],
    )
    res = desktop.send(item, None)
    assert not list(tmp_path.rglob("raw-*.png"))
    for output in [res, server.feedback(res["id"]), client.history()]:
        assert secret not in json.dumps(output)
    report = verify.verify_desktop_capture(res["id"], base64.b64decode(shot()["png"]))
    assert report["verdict"] == "no_change"
    for field in ["before_path", "after_path"]:
        with Image.open(report[field]) as im:
            assert im.getpixel((80, 25))[0] < 50
            assert im.getpixel((80, 80))[0] == 255
    follow = verify.reject_verification(res["id"], "retry", None)
    assert secret not in json.dumps(follow)


def test_clean_automatic_context():
    token = "sk-proj-" + "b" * 32
    res = desktop.send(
        shot(
            element={"title": token},
            window=token,
            ocr_text=token,
            source_candidates=[{"path": "demo.py", "snippet": token}],
        ),
        None,
    )
    assert token not in json.dumps([res, server.feedback(res["id"]), client.history()])
    assert res["markdown"].count("[REDACTED]") >= 3


def test_mixed_batch_item_verification_and_progress(tmp_path, monkeypatch):
    video = tmp_path / "original.mov"
    video.write_bytes(b"example")
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    res = desktop.send(
        {"items": [shot(), shot("blue"), {"video_path": str(video)}]}, None
    )
    rid, batch = res["id"], res["batch"]
    fb = server.feedback(rid)
    first, second = [c["id"] for c in fb["comments"]]
    rec = fb["recordings"][0]["id"]
    assert video.exists()
    live.report_progress(rid, batch, second, "question", "Which shade?")
    with pytest.raises(ValueError):
        live.complete(rid, batch, "desktop")
    client.request(
        {"client": "answer_question", "id": rid, "comment_id": second, "answer": "navy"}
    )
    assert server.feedback(rid)["comments"][1]["replies"] == ["navy"]
    live.report_progress(rid, batch, second, "ready")
    live.complete(rid, batch, "desktop")
    with pytest.raises(ValueError):
        verify.accept_verification(rid)
    a = verify.verify_desktop_capture(rid, base64.b64decode(shot()["png"]), first)
    b = verify.verify_desktop_capture(
        rid, base64.b64decode(shot("blue")["png"]), second
    )
    assert a["after_path"] != b["after_path"]
    assert Path(a["after_path"]).exists()
    assert verify.accept_verification(rid, first)["remaining"] == 2
    assert verify.pending_verification()["comment_id"] == second
    assert verify.accept_verification(rid, second)["remaining"] == 1
    assert verify.accept_verification(rid, rec)["status"] == "approved"


def test_delivery_replay_is_idempotent(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop.agents, "check", lambda tid: None)
    monkeypatch.setattr(
        desktop.agents,
        "deliver_with_reason",
        lambda tid, s, b: (calls.append(b) or "sent", None),
    )
    data = {"request_id": str(uuid.uuid4()), "items": [shot(target="fake")]}
    first = desktop.send(data, "fake")
    replay = desktop.send(data, "fake")
    assert replay["id"] == first["id"]
    assert calls == [first["batch"]]


def test_pairing_is_one_use_and_does_not_authorize_native():
    with TestClient(server.app, headers={"X-Review": "1"}) as browser:
        assert browser.get("/api/reviews").status_code == 403
        assert browser.post("/api/client/rpc", json={}).status_code == 403
        code = access.issue_pairing()
        paired=browser.post("/api/pair", json={"code": code})
        assert paired.status_code==204
        prefix="/api/view/"+paired.headers["x-agentreview-channel"]
        assert browser.post("/api/pair", json={"code": code}).status_code == 403
        assert browser.get(prefix+"/reviews").status_code == 200
        assert browser.post(prefix+"/client/rpc", json={}).status_code == 403
        assert (
            browser.post(
                "/api/client/rpc", headers=access.headers(), json={"client": "history"}
            ).status_code
            == 200
        )


def test_project_prune_is_scoped(tmp_path):
    first = desktop.send(shot(project=str(tmp_path / "one")), None)
    other = desktop.send(shot(project=str(tmp_path / "two")), None)
    orphan = tmp_path / "artifacts" / "unrelated"
    orphan.mkdir()
    result = server.prune_expired(clear_all=True, project=str(tmp_path / "one"))
    assert result["deleted"] == 1
    assert not (tmp_path / "artifacts" / first["id"]).exists()
    assert orphan.exists() and server.feedback(other["id"])["comments"]


def test_trim_does_not_fall_back_to_original(tmp_path, monkeypatch):
    clip = tmp_path / "original.mov"
    clip.write_bytes(b"original")
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    with pytest.raises(ValueError, match="FFmpeg"):
        desktop.send({"video_path": str(clip), "trim_start": 0.5, "mute": True}, None)
    assert clip.read_bytes() == b"original"
    assert not list((tmp_path / "artifacts").rglob("*.mov"))


def test_expired_pairing(monkeypatch):
    code = access.issue_pairing()
    now = access.time.time()
    monkeypatch.setattr(access.time, "time", lambda: now + 121)
    assert not access.consume(code)


def test_browser_pairing_for_one_review():
    first = desktop.send(shot(), None)["id"]
    other = desktop.send(shot(), None)["id"]
    with TestClient(server.app, headers={"X-Review": "1"}) as browser:
        code = access.issue_pairing(first)
        paired=browser.post("/api/pair", json={"code": code})
        assert paired.status_code==204
        prefix="/api/view/"+paired.headers["x-agentreview-channel"]
        assert browser.get(prefix+f"/reviews/{first}").status_code == 200
        assert browser.get(prefix+f"/reviews/{other}/feedback").status_code == 403
        assert browser.get(prefix+"/agent").status_code == 403
        assert browser.post(prefix+"/reviews").status_code == 403
        assert [r["id"] for r in browser.get(prefix+"/reviews?all=1").json()] == [first]


def test_partial_batch_failure_and_storage_boundaries(tmp_path):
    with pytest.raises(ValueError):
        desktop.send({"items":[shot(),shot(text="")]},None)
    assert server.storage_stats()["review_count"] == 0
    assert not list(tmp_path.rglob("crop-*.png"))
    unrelated = tmp_path / "artifacts" / "mine"
    unrelated.mkdir(parents=True)
    (unrelated / "notes").write_text("keep")
    link = unrelated.parent / ("a" * 32)
    link.symlink_to(unrelated)
    server.prune_expired(clear_all=True)
    assert link.is_symlink() and (unrelated/"notes").exists()
    with pytest.raises(ValueError):
        server.delete_review(link.name)
    with pytest.raises(ValueError):
        server.delete_review("mine")


def test_never_clear_a_delivery_in_progress(tmp_path,monkeypatch):
    monkeypatch.setattr(desktop.agents,"check",lambda _:None)
    def delivery(tid, state, batch):
        with pytest.raises(ValueError):
            server.delete_review(state["id"])
        assert server.prune_expired(clear_all=True)["protected"] == 1
        return "sent",None
    monkeypatch.setattr(desktop.agents,"deliver_with_reason",delivery)
    result=desktop.send(shot(), "demo")
    assert result["delivery"] == "sent"
    assert server.feedback(result["id"])["comments"]


def test_logout_forgets_browser_and_review_media(tmp_path):
    rid=desktop.send(shot(),None)["id"]
    with TestClient(server.app, headers={"X-Review":"1"}) as browser:
        paired=browser.post("/api/pair",json={"code":access.issue_pairing(rid)})
        assert paired.status_code==204
        prefix="/api/view/"+paired.headers["x-agentreview-channel"]
        assert browser.get(prefix+"/session").json()["review_id"]==rid
        page = prefix+"/reviews/"+rid+"/pages/1/1"
        assert browser.get(page).headers["cache-control"] == "no-store"
        assert browser.post(prefix+"/logout").status_code == 204
        assert browser.get(page).status_code == 403


def test_pairing_has_only_one_winner():
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=10) as pool:
        for i in range(30):
            scope=uuid.uuid4().hex if i%2 else None
            code=access.issue_pairing(scope)
            results=list(pool.map(access.consume,[code]*20))
            assert results.count(scope or "*")==1 and results.count(False)==19


def test_pairing_single_use_across_processes(tmp_path):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    scope=uuid.uuid4().hex
    with ProcessPoolExecutor(max_workers=4,mp_context=multiprocessing.get_context("spawn")) as pool:
        for _ in range(4):
            code=access.issue_pairing(scope)
            results=list(pool.map(access.consume,[code]*32))
            assert results.count(scope)==1 and results.count(False)==31
    assert not list((tmp_path/"pair").iterdir())


def test_confirmed_submission_belongs_to_one_destination_and_one_batch():
    item = shot(media_id=str(uuid.uuid4()), ocr_text="volatile", target="")
    data = {"request_id": str(uuid.uuid4()), "items": [item]}
    first = desktop.send(data, None)
    item.pop("ocr_text")
    assert desktop.send(data, None)["id"] == first["id"]
    for entries,tid in [([item,shot()],None),([item],"other"),([dict(item,text="changed")],None),([dict(item,png=shot("red")["png"])],None)]:
        with pytest.raises(ValueError,match="历史"):
            desktop.send(dict(data,items=entries),tid)
    assert len(client.history()["items"]) == 1


def test_marked_redaction_uses_clean_masked_baseline(tmp_path):
    # Synthetic arrow and a private row occupy different parts of the image.
    from PIL import ImageDraw
    image=Image.new("RGB",(160,100),"white")
    ImageDraw.Draw(image).rectangle((0,65,160,80),fill="red")
    out=io.BytesIO()
    image.save(out,"PNG")
    item=shot(png=base64.b64encode(out.getvalue()).decode(),
        masks=[[0.25,0.10,0.75,0.50]], safe_baseline_png=shot()["png"],
        raw_png=shot("green")["png"],minimal=True)
    result=desktop.send(item, None)
    assert not list(tmp_path.rglob("raw-*.png"))
    baseline,=tmp_path.rglob("baseline-*.png")
    assert "baseline-" not in json.dumps(server.feedback(result["id"]))
    with Image.open(baseline) as clean:
        assert clean.getpixel((80,25))[0] < 50
        assert clean.getpixel((80,70))[1] > 240
    report=verify.verify_desktop_capture(result["id"],base64.b64decode(shot()["png"]))
    assert report["changed_ratio"]==0
    assert Path(report["before_path"]) == baseline
    wrong=io.BytesIO()
    Image.new("RGB",(80,50),"white").save(wrong,"PNG")
    with pytest.raises(ValueError,match="尺寸"):
        desktop.send(shot(safe_baseline_png=base64.b64encode(wrong.getvalue()).decode()),None)


def test_browser_uses_scoped_media_links_without_local_paths(tmp_path):
    data={"items":[shot(document=str(tmp_path/"demo.py"),window_id=200)],"request_id":str(uuid.uuid4())}
    rid=desktop.send(data,None)["id"]
    verify.verify_desktop_capture(rid,base64.b64decode(shot()["png"]))
    url="/api/reviews/"+rid
    with TestClient(server.app,headers={"X-Review":"1"}) as browser:
        paired=browser.post("/api/pair",json={"code":access.issue_pairing(rid)})
        assert paired.status_code==204
        prefix="/api/view/"+paired.headers["x-agentreview-channel"]
        url=prefix+url[4:]
        for path in (url,url+"/feedback",url+"/elements/1/1"):
            response=browser.get(path)
            assert response.status_code==200
            for token in (str(tmp_path),"document","raw_before_path","window_id","submission_digest","report_id"):
                assert token not in response.text
        comment=browser.get(url+"/feedback").json()["comments"][0]
        assert browser.get(comment["crop"]).content.startswith(b"\x89PNG")
        changed=browser.post(url+"/comments/"+comment["id"],json={"version":1,"status":"accepted"})
        assert changed.status_code==200 and str(tmp_path) not in changed.text
        private=browser.get("/api/reviews/"+rid+"/feedback?include_accepted=true",headers=access.headers())
        assert str(tmp_path) in private.text


def test_queue_reference_survives_retry_with_corruption_detection(tmp_path):
    import hashlib

    directory=tmp_path/"queue-media"
    directory.mkdir()
    uid=str(uuid.uuid4()).upper()
    image=directory/f"{uid}.png"
    raw=base64.b64decode(shot()["png"])
    image.write_bytes(raw)
    item={"text":"hello","target":"","stored_image":True,"media_id":uid,
          "image_digest":hashlib.sha256(raw).hexdigest()}
    data={"request_id":str(uuid.uuid4()),"items":[item]}
    image.write_bytes(base64.b64decode(shot("red")["png"]))
    with pytest.raises(ValueError,match="损坏"):
        desktop.send(data,None)
    assert client.history()["items"]==[]
    image.unlink()
    external=tmp_path/"external.png"
    external.write_bytes(raw)
    image.symlink_to(external)
    with pytest.raises(ValueError,match="丢失"):
        desktop.send(data,None)
    image.unlink()
    image.write_bytes(raw)
    first=desktop.send(data,None)
    image.unlink()
    # A valid receipt needs no access to deleted media.
    assert desktop.send(data,None)["id"]==first["id"]
    data["items"][0]["image_digest"]="0"*64
    with pytest.raises(ValueError,match="重试"):
        desktop.send(data,None)
    assert external.read_bytes()==raw


def test_recovery_safe_baseline_is_validated_independently(tmp_path):
    import hashlib
    directory=tmp_path/"queue-media"
    directory.mkdir()
    item={"text":"hello","target":"","stored_image":True,"stored_baseline":True,
          "masks":[[.3,.1,.5,.2]],"minimal":True}
    for field,digest,color in [("media_id","image_digest","red"),("baseline_id","baseline_digest","white")]:
        item[field]=str(uuid.uuid4())
        raw=base64.b64decode(shot(color)["png"])
        item[digest]=hashlib.sha256(raw).hexdigest()
        (directory/(item[field]+".png")).write_bytes(raw)
    result=desktop.send(item,None)
    report=verify.verify_desktop_capture(result["id"],base64.b64decode(shot()["png"]))
    assert report["verdict"]=="no_change"
    with Image.open(report["before_path"]) as pic:
        assert pic.getpixel((65,12))[0]<50


def test_secret_rules_match_native():
    from agentreview import messages
    source=Path(messages.__file__).with_name("Client.h").read_text()
    rule=source.split("NSString *pattern=@",1)[1].split(";\n",1)[0]
    assert json.loads(rule)==messages._SECRET_TEXT_RE.pattern
    for prefix in ("github_pat_", "glpat-"):
        assert messages.redact_secrets(prefix+"a"*24)=="[REDACTED]"


def test_startup_receipts_do_not_deliver_or_require_media(monkeypatch):
    calls=[]
    monkeypatch.setattr(desktop.agents,"check",lambda *_:None)
    monkeypatch.setattr(desktop.agents,"deliver_with_reason",lambda *args:(calls.append("delivered") or "sent",None))
    request={"target":"synthetic","request_id":str(uuid.uuid4()),"items":[shot(target="synthetic")]}
    unknown={"target":"synthetic","request_id":str(uuid.uuid4()),"items":[shot(target="synthetic")]}
    local={"target":"","request_id":str(uuid.uuid4()),"items":[shot(text="manual copy",target="")]}
    first=desktop.send(request,"synthetic")
    saved=desktop.send(local,None)
    req_id=request["request_id"]
    request["items"][0]["media_missing"]=True
    result=client.request({"client":"receipts","batches":[request,unknown,local]})["receipts"]
    assert result[req_id]["id"]==first["id"] and result[req_id]["delivery"]=="sent"
    assert result[unknown["request_id"]]["delivery"]=="missing"
    assert result[local["request_id"]]["delivery"]=="local"
    recovered=desktop.send(dict(local,receipt_only=True,copy_markdown=True),None)
    assert "manual copy" in recovered["markdown"] and recovered["id"]==saved["id"]
    assert desktop.send(dict(request,receipt_only=True),"synthetic")["recovered"]
    with pytest.raises(ValueError,match="回执"):
        desktop.send(dict(unknown,receipt_only=True),"synthetic")
    request["target"]="different"
    assert desktop.receipts([request])["receipts"][req_id]["delivery"]=="changed"
    assert calls==["delivered"] and server.storage_stats()["review_count"]==2

"""Visual comparison, cross-window decisions and interrupted retry behavior."""
import base64
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from agentreview import client, desktop, server, verify


def frame(*rectangles, size=(200,100)):
    image=Image.new("RGB",size,"white")
    draw=ImageDraw.Draw(image)
    for rect in rectangles:
        draw.rectangle(rect,fill="#152c51")
    buf=io.BytesIO()
    image.save(buf,"PNG")
    return buf.getvalue()


@pytest.fixture
def capture(monkeypatch,tmp_path):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    return desktop.send({"png":base64.b64encode(frame()).decode(),"text":"check",
        "screen_rect":[1,2,200,100],"window_rect":[0,0,1024,720],"scale":2,
        "window_id":85,"bundle_id":"local.example","source_candidates":[]},None)["id"]


def test_ignore_regions_use_effective_area_and_masked_statistics():
    left=[[0,0,0.5,1],[0.25,0,0.5,1]]
    _,only_timer=verify.compare_crops(frame(),frame((0,0,99,99)),ignore_regions=left)
    assert only_timer["changed_pixels"]==0 and only_timer["ssim"]==1
    assert only_timer["changed_box"] is None
    _,report=verify.compare_crops(frame(),frame((0,0,99,99),(120,20,139,69)),ignore_regions=left)
    assert report["compared_pixels"]==10000 and report["changed_ratio"]==0.1
    assert report["changed_box"]==[0.6,0.2,0.1,0.5]
    _,clean=verify.compare_crops(frame(),frame((0,0,199,199),size=(400,200)),ignore_regions=left)
    assert clean["changed_pixels"]==0
    with pytest.raises(ValueError,match="整个画面"):
        verify.compare_crops(frame(),frame(),ignore_regions=[[0,0,1,1]])
    with pytest.raises(ValueError):
        verify.compare_crops(frame(),frame(),ignore_regions=[[0,0,0.6,float("nan")]])


def test_ignore_uses_saved_screenshot_and_keeps_original(capture):
    first=verify.verify_desktop_capture(capture,frame((0,0,98,99)))
    assert first["verdict"]=="changed"
    anchor=client.history()["items"][0]["entries"][0]
    assert (anchor["window_id"],anchor["bundle_id"],anchor["scale"])==(85,"local.example",2)
    assert "window_id" not in str(server.feedback(capture))
    report=client.request({"client":"verify_ignore","id":capture,"report_id":first["report_id"],
         "ignore_regions":[[0,0,0.5,1]]})
    assert report["verdict"]=="no_change"
    with Image.open(report["after_path"]) as original:
        assert original.getpixel((10,10))==(21,44,81)
    assert not Path(first["after_path"]).exists()
    for action in ["verify_ignore","reject_verify","accept_verify"]:
        with pytest.raises(ValueError,match="已更新"):
            client.request({"client":action,"id":capture,"report_id":first["report_id"]})
    again=verify.verify_desktop_capture(capture,frame((0,0,98,99)),anchor={"window_id":86,"screen_rect":[10,10,200,100]})
    assert again["changed_ratio"]==0
    assert verify.review_verify_anchor(capture)["window_id"]==86
    with pytest.raises(ValueError,match="比例"):
        verify.verify_desktop_capture(capture,frame(size=(200,200)))
    assert verify.accept_verification(capture,expected=again["report_id"])["status"]=="approved"


def test_concurrent_verification_does_not_hold_database_or_overwrite_accept(capture,monkeypatch,tmp_path):
    ready,finish=threading.Event(),threading.Event()
    original=verify.compare_crops
    def pause(*args,**kw):
        ready.set()
        assert finish.wait(4)
        return original(*args,**kw)
    monkeypatch.setattr(verify,"compare_crops",pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        compare=pool.submit(verify.verify_desktop_capture,capture,frame())
        assert ready.wait(3)
        try:
            assert pool.submit(verify.accept_verification,capture).result(timeout=2)["status"]=="approved"
        finally:
            finish.set()
        with pytest.raises(ValueError,match="状态"):
            compare.result()
    assert not list(tmp_path.rglob("*-after.png"))


def test_reject_can_be_retried_after_failure_but_not_doubled(capture,monkeypatch):
    report=verify.verify_desktop_capture(capture,frame())
    original=desktop.send
    def failed(*args):
        raise OSError("full disk")
    monkeypatch.setattr(desktop,"send",failed)
    with pytest.raises(OSError):
        verify.reject_verification(capture,"again",None)
    calls=[]
    def controlled(*args):
        calls.append(1)
        with pytest.raises(ValueError,match="打回"):
            verify.reject_verification(capture,"again",None)
        with pytest.raises(ValueError,match="打回"):
            verify.accept_verification(capture)
        with pytest.raises(ValueError,match="处理"):
            server.delete_review(capture)
        return original(*args)
    monkeypatch.setattr(desktop,"send",controlled)
    result=verify.reject_verification(capture,"again",None,expected=report["report_id"])
    assert result["ok"] and len(calls)==1
    with pytest.raises(ValueError,match="打回"):
        verify.reject_verification(capture,"again",None)


def test_interrupted_comparison_preserves_previous_report(capture,monkeypatch,tmp_path):
    first=verify.verify_desktop_capture(capture,frame())
    original=verify.artifacts.write
    def write(path,data):
        if path.name.endswith("diff.png"):
            raise OSError("full disk")
        original(path,data)
    monkeypatch.setattr(verify.artifacts,"write",write)
    with pytest.raises(OSError):
        verify.verify_desktop_capture(capture,frame((40,40,60,60)))
    assert [Path(first["after_path"])]==list(tmp_path.rglob("*-after.png"))
    assert verify.review_verify_anchor(capture)["verification"]["report_id"]==first["report_id"]


def test_thin_retina_capture_uses_real_aspect_ratio_after_resizing(capture):
    from agentreview import vision_opt
    wide=frame(size=(2880,300))
    _small,meta=vision_opt.optimize_image_for_ai(wide)
    assert meta["ai_size"]==[1008,105]
    # An older native client may have already rounded the short edge to 84.
    for image in [wide,frame(size=(1008,84))]:
        rid=desktop.send({"png":base64.b64encode(image).decode(),"text":"toolbar",
            "screen_rect":[0,0,1440,150],"orig_size":[2880,300]},None)["id"]
        result=verify.verify_desktop_capture(rid,wide)
        assert result["changed_pixels"]==0
        with pytest.raises(ValueError,match="比例"):
            verify.verify_desktop_capture(rid,frame(size=(2880,385)))


def test_private_masks_do_not_dilute_metrics_or_become_ignorable(capture):
    before=frame()
    rid=desktop.send({"png":base64.b64encode(before).decode(),"text":"masked",
        "masks":[[0,0,.60,1]],"screen_rect":[0,0,100,50]},None)["id"]
    result=verify.verify_desktop_capture(rid,frame((0,0,119,99),(162,0,199,99)))
    assert .46<=result["changed_ratio"]<=.54
    assert result["ignored_pixels"]>=12000 and not result["ignore_regions"]
    assert result["masked_regions"]==1
    ignored=verify.verify_desktop_capture(rid,None,expected=result["report_id"],ignore_regions=[[.81,0,1,1]])
    assert ignored["changed_pixels"]==0 and ignored["masked_regions"]==1
    with Image.open(ignored["after_path"]) as after:
        assert after.getpixel((35,50))==(24,25,29)


def test_rejected_note_never_contains_storage_paths(capture,tmp_path):
    original=verify.verify_desktop_capture(capture,frame())
    result=verify.reject_verification(capture,"please review",None)
    feedback=server.feedback(result["id"])
    assert str(tmp_path) not in feedback["comments"][0]["text"]
    assert feedback["previous_comparison"]["diff_path"]==original["diff_path"]
    server.delete_review(capture)
    assert "previous_comparison" not in server.feedback(result["id"])


def test_returned_item_only_remains_in_history_and_cannot_be_claimed(capture):
    from agentreview import work
    original=server.feedback(capture)
    verify.verify_desktop_capture(capture,frame())
    new=verify.reject_verification(capture,"padding still wrong",None)
    assert server.feedback(new["id"])["comments"]
    assert not server.feedback(capture)["comments"]
    assert server.feedback(capture,True)["comments"][0]["status"]=="returned"
    assert not server.feedback(capture)["batch"]
    with pytest.raises(ValueError):
        work.claim(capture,original["batch"],"late")
    assert client.history(review_id=capture)["items"][0]["remaining"]==0


def test_return_one_item_does_not_block_the_remaining_items(capture):
    from agentreview import live, work
    res=desktop.send({"items":[{"png":base64.b64encode(frame()).decode(),"text":note,
        "screen_rect":[1,2,200,100]} for note in ("left","right")]},None)
    rid=res["id"]
    first,second=server.feedback(rid)["comments"]
    verify.verify_desktop_capture(rid,frame(),cid=first["id"])
    verify.reject_verification(rid,"again",None,cid=first["id"])
    assert [c["id"] for c in server.feedback(rid)["comments"]]==[second["id"]]
    ticket=work.claim(rid,res["batch"],"remaining")["ticket"]
    with pytest.raises(ValueError):
        live.report_progress(rid,res["batch"],first["id"],"working",ticket=ticket)
    live.report_progress(rid,res["batch"],second["id"],"ready",ticket=ticket)
    live.complete(rid,res["batch"],"desktop",ticket=ticket)
    assert verify.accept_verification(rid,second["id"])["remaining"]==0


def test_batch_accept_is_atomic_and_scoped(capture):
    from agentreview import live

    sent = desktop.send({"items": [
        {"png": base64.b64encode(frame()).decode(), "text": note,
         "screen_rect": [1, 2, 200, 100]} for note in ("one", "two", "three")
    ]}, None)
    rid = sent["id"]
    live.complete(rid, sent["batch"], "desktop")
    pending = verify.pending_verification(review_id=rid)
    assert pending["count"] == 3
    rows = client.request({"client":"verify_list", "id":rid})
    assert all(row["page"] == 0 for row in rows["items"])
    ids = [row["comment_id"] for row in rows["items"]]
    def approve(items):
        return client.request({"client":"accept_batch","id":rid,
                               "revision":rows["revision"],"items":items})
    for invalid in ([], [ids[0],ids[0]], [ids[0],"other"]):
        with pytest.raises(ValueError):
            approve(invalid)
    verify.verify_desktop_capture(rid, frame(), cid=ids[1])
    with pytest.raises(ValueError):
        approve(ids)
    rows = client.request({"client":"verify_list", "id":rid})
    assert len(rows["items"]) == 3
    result = approve(ids[::2])
    assert result["remaining"] == 1 and result["pending"]["comment_id"] == ids[1]
    rows = client.request({"client":"verify_list", "id":rid})
    assert approve([ids[1]])["status"] == "approved"
    assert verify.pending_verification(review_id=rid) is None


def test_reject_verification_returns_remaining_pending_for_sequential_review(capture):
    from agentreview import live

    sent = desktop.send({"items": [
        {"png": base64.b64encode(frame()).decode(), "text": note,
         "screen_rect": [1, 2, 200, 100]} for note in ("first fix", "second fix")
    ]}, None)
    rid = sent["id"]
    live.complete(rid, sent["batch"], "desktop")
    first, second = [row["comment_id"] for row in client.request({"client": "verify_list", "id": rid})["items"]]
    verify.verify_desktop_capture(rid, frame(), cid=first)
    rejected = verify.reject_verification(rid, "still misaligned", None, cid=first)
    assert rejected["ok"] is True
    assert rejected["pending"] is not None
    assert rejected["pending"]["comment_id"] == second
    assert rejected["pending"]["count"] == 1

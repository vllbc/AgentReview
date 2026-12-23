"""The preview is a ceiling on what can be attached automatically."""
import json

import pytest
from test_safety import shot

from agentreview import agents, client, desktop, locate, server


@pytest.fixture
def checkouts(tmp_path, monkeypatch):
    home=tmp_path/"private"
    monkeypatch.setenv("AGENTREVIEW_HOME",str(home))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    roots={}
    for name in ("A","B"):
        root=tmp_path/name
        (root/"src").mkdir(parents=True)
        (root/"src/Button.tsx").write_text(f"// project {name}\nexport const CTA = '试用'\n")
        roots[name]=root
    monkeypatch.setattr(client,"project_for_target",lambda target,*a,**kw:str(roots[target]) if target in roots else None)
    monkeypatch.setattr(agents,"check",lambda *a: None)
    monkeypatch.setattr(agents,"deliver_with_reason",lambda *a:("sent",None))
    return roots


def preview(items,target="A",**extra):
    return client.request({"client":"preview_evidence","target":target,"items":items,**extra})["items"]


def reviewed(entry,item):
    return {**entry,"evidence_reviewed":True,"approved_context":item["approval"]}


def test_preview_is_read_only_and_predicts_feedback(checkouts,monkeypatch):
    secret="sk-proj-"+"s"*32
    item=shot(text="requested",application="UI",window="https://demo.org/page?private=yes",target="A",
        bundle_id="demo",scale=2,element={"title":"试用","text":secret,"extra":"drop-this"},
        source_candidates=[{"path":"src/Button.tsx","line":2}],ocr_text="试用",
        url="https://alice:pass@demo.org/invite/id?private=yes#anchor")
    with monkeypatch.context() as local:
        for op in ("check","deliver_with_reason","resolve"):
            local.setattr(agents,op,lambda *_:pytest.fail("Preview must never contact a receiver"))
        view=preview([item])[0]
    assert not agents.home().exists()
    assert view["text"]=="requested" and view["kind"]=="image"
    fields=view["context"]
    assert fields["source_candidates"][0]["snippet"] and "project A" in fields["source_candidates"][0]["snippet"]
    assert fields["url"]=="https://demo.org/invite/[REDACTED]"
    for bad in (secret,"alice:pass","?private","drop-this",item["png"]):
        assert bad not in json.dumps(view)
    result=desktop.send(reviewed(item,view),"A")
    details=server.feedback(result["id"])["comments"][0]
    actual={**details["matched_elements"][0],"source_candidates":details["source_candidates"]}
    for key in ("crop_path","vision_opt"):
        actual.pop(key)
    assert actual==fields


def test_late_ocr_new_files_and_unreviewed_fields_never_sneak_in(checkouts):
    item=shot(target="A",ocr_text="visible OCR",window="visible window",source_candidates=[{"path":"src/Button.tsx","line":2}])
    view=preview([item])[0]
    assert view["context"]["source_candidates"]
    (checkouts["A"]/"src/Button.tsx").write_text("// hidden change\nconst privateValue=1;\n")
    item.update(ocr_text="late OCR",window="new title",element={"text":"new element"},text="new request")
    result=desktop.send(reviewed(item,view),"A")
    feedback=server.feedback(result["id"])
    for bad in ("hidden change","privateValue","late OCR","new title","new element"):
        assert bad not in json.dumps([feedback,result["markdown"]])
    assert feedback["comments"][0]["text"]=="new request"
    assert "source_candidates" not in feedback["comments"][0]
    assert feedback["comments"][0]["matched_elements"][0]["ocr_text"]=="visible OCR"


@pytest.mark.parametrize("operation",["restore","move","mask","minimal","copy"])
def test_reviewed_context_is_lost_safely_after_changes(checkouts,operation):
    item=shot(target="A",window="private info",document="private filename",ocr_text="private OCR",
              source_candidates=[{"path":"src/Button.tsx","line":2}])
    view=preview([item])[0]
    locked=reviewed(item,view)
    if operation=="restore":
        locked.pop("approved_context")
    if operation=="move":
        locked["target"]="B"
    if operation=="mask":
        locked["masks"]=[[0,0,0.5,0.5]]
    if operation=="minimal":
        locked["minimal"]=True
    if operation=="copy":
        locked["target"]=""
    result=desktop.send(locked,locked["target"] or None)
    payload=json.dumps([server.feedback(result["id"]),result["markdown"]])
    for bad in ("private info","private filename","private OCR","Button.tsx","project A","project B"):
        assert bad not in payload


def test_preview_validates_recipient_and_honors_private_mode(checkouts,monkeypatch):
    with pytest.raises(ValueError,match="接收"):
        preview([shot(target="B"),shot(target="A")])
    with pytest.raises(ValueError):
        preview([shot(target="A",request_id="old")])
    monkeypatch.setattr(locate,"locate_source",lambda *a,**kw:pytest.fail("no source search"))
    items=[shot(minimal=True,ocr_text="hide",target="A"),shot(masks=[[0,0,1,1]],window="hide",target="A")]
    rows=preview(items)
    assert len(rows)==2 and "hide" not in json.dumps(rows)
    clip={"video_path":"/not/on/disk.mov","target":"A","text":"mute","mute":True,"minimal":True,"window":"hide"}
    row=preview([clip])[0]
    assert row["kind"]=="recording" and row["text"]=="[静音] mute"
    assert "disk.mov" not in json.dumps(row)
    assert not agents.home().exists()

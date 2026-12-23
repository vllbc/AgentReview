"""Inspect every decoded frame of a synthetic edited movie, plus all thumbnails."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from agentreview import client, desktop, server


@pytest.fixture
def source(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("needs FFmpeg")
    clip=tmp_path / "input.mov"
    subprocess.run(["ffmpeg","-y","-v","error","-f","lavfi","-i",
        "color=white:size=320x180:duration=3:rate=10","-f","lavfi","-i","sine=frequency=500:duration=3",
        "-metadata","title=unpublished secret title","-c:v","libx264","-c:a","aac",str(clip)],check=True,timeout=20)
    return clip


def check_export(clip):
    meta=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(clip)],timeout=10))
    assert "unpublished secret title" not in json.dumps(meta)
    assert [s["codec_type"] for s in meta["streams"]]==["video"]
    assert abs(float(meta["format"]["duration"])-1.5)<0.11
    data=subprocess.check_output(["ffmpeg","-v","error","-i",str(clip),"-f","rawvideo","-pix_fmt","rgb24","-"],timeout=15)
    stride=320*180*3
    assert len(data)==stride*15
    for frame in range(15):
        image=Image.frombytes("RGB",(320,180),data[frame*stride:(frame+1)*stride])
        assert max(image.getpixel((80,45)))<50
        assert max(image.getpixel((154,87)))<50
        assert max(image.getpixel((1,176)))<50
        assert min(image.getpixel((260,110)))>230


def edited(source):
    return {"video_path":str(source),"application":"QA","window":"private window",
        "masks":[[.25,.25,.5,.5],[0,.88,.25,1]],"mute":True,"trim_start":.5,"trim_end":2}


def test_export_masks_and_generated_keyframes(source):
    sent=desktop.send(edited(source),None)
    rec=server.feedback(sent["id"])["recordings"][0]
    check_export(rec["file_path"])
    assert "private window" not in json.dumps([rec,sent])
    assert rec["keyframe_paths"]
    for path in rec["keyframe_paths"]:
        with Image.open(path) as frame:
            assert max(frame.convert("RGB").getpixel((100,70)))<50
    assert source.exists()


def test_export_preview_is_the_file_that_gets_sent(source):
    import uuid
    original=source.with_name(str(uuid.uuid4())+".mov")
    source.rename(original)
    prepared=client.request({"client":"prepare_recording","entry":edited(original)})
    path=Path(prepared["video_path"])
    check_export(path)
    assert original.exists() and path != original
    expected=hashlib.sha256(path.read_bytes()).hexdigest()
    assert prepared["prepared_digest"] == expected
    sent=desktop.send({**prepared,"window":"private window"},None)
    rec=server.feedback(sent["id"])["recordings"][0]
    assert hashlib.sha256(Path(rec["file_path"]).read_bytes()).hexdigest()==expected
    assert "private window" not in json.dumps(rec)
    path.write_bytes(original.read_bytes())
    with pytest.raises(ValueError,match="预览"):
        desktop.send(prepared,None)


@pytest.mark.parametrize("masks",[[[0,0,0,1]],[[.7,.5,.1,.6]],[[0,0,1,1.1]],[["a",0,1,1]],[[0,0,float("nan"),1]],[[0,0,1]]])
def test_bad_masks_never_send_source(tmp_path,monkeypatch,masks):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    source=tmp_path/"secret.mov"
    source.write_bytes(b"private"*12)
    with pytest.raises(ValueError,match="遮挡"):
        desktop.send({"video_path":str(source),"masks":masks},None)
    assert server.storage_stats()["review_count"]==0 and source.exists()


def test_masked_export_requires_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    source=tmp_path/"private.mov"
    source.write_bytes(b"private")
    monkeypatch.setattr(shutil,"which",lambda _:None)
    with pytest.raises(ValueError,match="FFmpeg"):
        desktop.send({"video_path":str(source),"masks":[[0,0,1,1]]},None)
    assert source.exists()
    assert not list((tmp_path/"artifacts").rglob("*.mov"))

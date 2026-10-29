import io
import os
import shutil
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from agentreview import live
from agentreview.server import db, feedback, image


def test_web(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    url = os.getenv("AGENTREVIEW_TEST_SITE", "http://demo.test/workspace")
    real = bool(os.getenv("AGENTREVIEW_TEST_SITE"))
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome")
        p = b.new_page(viewport={"width": 1280, "height": 800})
        p.set_default_timeout(6000)
        if not real:
            p.route(
                "**/*",
                lambda route: route.fulfill(
                    content_type="text/html",
                    body="""<input type=password value=demo><button onclick="history.pushState({},'', '/detail?key=123');this.textContent='Changed'">Test</button>""",
                ),
            )
        p.goto(url, wait_until="domcontentloaded")
        p.wait_for_selector("input[type=password]")
        rid = live.create(url, None)
        a = live.Session(p, url, rid)

        def button(id):
            x, y = a.js(f'ar.point("{id}")')
            assert x and y, id
            p.mouse.click(x, y)
            a.tick()

        a.tick()
        assert not p.evaluate("!!window.ar")
        if not real:
            p.locator("button").first.click()
            a.tick()
            assert "/detail" in p.url
            p.reload()
            a.tick()
            p.goto("https://other.test/")
            a.tick()
            assert a.ctx is None
            p.go_back()
            a.tick()
            assert a.ctx is not None
        el = p.locator("input[type=password]").first
        r = el.bounding_box()
        button("pick")
        p.mouse.click(r["x"] + 12, r["y"] + r["height"] / 2)
        a.tick()
        assert a.shot
        assert Image.open(io.BytesIO(a.shot)).getpixel(
            (int(r["x"] + 12), int(r["y"] + r["height"] / 2))
        )[:3] == (100, 116, 139)
        p.keyboard.insert_text("Make this wider")
        button("save")
        f = feedback(rid)
        info = f["comments"][0]["matched_elements"][0]
        assert info["tag"] == "input" and info["text"] == "" and "?" not in info["url"]
        assert p.locator(info["selector"]).count() == 1
        print("DOM selection and masking OK:", p.title(), info["tag"])
        button("pick")
        p.mouse.move(50, 120)
        p.mouse.down()
        p.mouse.move(300, 240, steps=6)
        p.mouse.up()
        a.tick()
        p.keyboard.insert_text("Adjust layout")
        button("save")
        assert (
            feedback(rid)["comments"][1]["matched_elements"][0]["kind"] == "web_region"
        )
        with db() as con:
            assert image(con, rid, 1, 2).startswith(b"\x89PNG")
        button("undo")
        assert len(feedback(rid)["comments"]) == 1
        p.on("dialog", lambda d: d.accept())
        if not real and shutil.which("ffmpeg"):
            button("record")
            for _ in range(5):
                p.wait_for_timeout(180)
                a.tick()
            button("record")
            video = feedback(rid)["recordings"][0]
            assert Path(video["file_path"]).stat().st_size > 500 and video["keyframes"]
        button("send")
        f = feedback(rid)
        assert f["batch"] and f["comments"][0]["status"] == "submitted"
        with pytest.raises(ValueError):
            live.complete(rid, "stale")
        live.complete(rid, f["batch"])
        assert feedback(rid)["comments"][0]["status"] == "review"
        b.close()


def test_web_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    events = []
    monkeypatch.setattr(
        live.t3, "inspect_thread", lambda tid: {"pendingRequestCount": 0}
    )
    monkeypatch.setattr(live.t3, "command", lambda *args, **kw: events.append(args))
    rid = live.create("https://example.test/workspace?private=yes", "thread")
    item = {"kind": "web_element", "box": [0, 0, 1, 1], "selector": "#button"}
    live.annotate(rid, item, "private note", b"test")
    state = live.submit(rid, live.Submission(version=1, notify=True))
    assert len(events) == 1 and events[0][:3] == ("thread", "send", "thread")
    msg = events[0][3]
    assert rid in msg and state["batch"] in msg and "web-done" in msg
    assert "private" not in msg and "example.test" not in msg
    live.annotate(rid, item, "later", b"test")
    live.complete(rid, state["batch"])
    assert [c["status"] for c in feedback(rid)["comments"]] == ["review", "open"]


@pytest.mark.parametrize(
    "url", ["file:///tmp/example", "javascript:void(0)", "http://user:pass@localhost/"]
)
def test_web_invalid_url(url):
    with pytest.raises(ValueError):
        live.origin(url)

"""Exercise browser → T3 CLI boundary → agent revision → same browser on an isolated DB.
Only the T3 executable is replaced, so the test never sends a real user message.
"""

import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright
from pptx import Presentation
from pptx.util import Inches
from web_assertions import wait_until

ROOT = Path(__file__).resolve().parents[1]
AR = ROOT / ".venv/bin/agentreview"


def run(tmp):
    fake = tmp / "t3"
    fake.write_text("""#!/usr/bin/env python3
import json,sys
from pathlib import Path
d=Path(__file__).parent
if sys.argv[1:3]==['thread','show']:
    print(json.dumps({'thread':{'threadId':'owner','pendingRequestCount':int((d/'pending').exists())}}))
elif sys.argv[1:3]==['thread','send']:
    assert sys.argv[3]=='owner'
    (d/'received').write_text(sys.argv[4])
    print('{}')
elif sys.argv[1:3]==['browser','open']:
    (d/'url').write_text(sys.argv[3])
else:sys.exit(1)
""")
    fake.chmod(0o700)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(
        os.environ,
        T3CODE_THREAD_ID="owner",
        AGENTREVIEW_PORT=str(port),
        AGENTREVIEW_HOME=str(tmp),
        AGENTREVIEW_T3=str(fake),
    )

    def cli(*args):
        return json.loads(subprocess.check_output([AR, *args], env=env, text=True))

    server = subprocess.Popen(
        [AR, "serve"], env=env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL
    )
    try:
        for _ in range(80):
            try:
                httpx.get(
                    f"http://127.0.0.1:{port}/api/health", trust_env=False
                ).raise_for_status()
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        result = cli("present", "--viewer", "web", ROOT / "examples/demo-v1.pptx")
        assert (tmp / "url").read_text().startswith(result["url"] + "&pair=")
        with sync_playwright() as pl:
            b = pl.chromium.launch(channel="chrome")
            context=b.new_context()
            p=context.new_page()
            p.set_default_timeout(9000)
            p.goto((tmp / "url").read_text())
            wait_until(p,
                "document.querySelector('#page-image').naturalWidth > 0"
            )
            first_id=result["id"]
            second=cli("present", "--viewer", "web",ROOT / "examples/demo-v1.pptx")
            q=p.context.new_page()
            q.set_default_timeout(9000)
            q.goto((tmp/"url").read_text())
            wait_until(q,"document.querySelector('#page-image').naturalWidth > 0")
            assert first_id!=second["id"] and first_id in p.url and second["id"] in q.url
            assert "pair=" not in q.url and "pair=" not in p.url
            assert p.evaluate("document.cookie")==q.evaluate("document.cookie")==""
            p.reload()
            wait_until(p,"document.querySelector('#page-image').naturalWidth > 0")
            assert first_id in p.locator("#page-image").get_attribute("src")
            assert second["id"] in q.locator("#page-image").get_attribute("src")
            assert len(cli("browser","--list")["sessions"])==2
            q.click("#logout-btn")
            q.wait_for_selector("main:has-text('连接本机 AgentReview')")
            assert len(cli("browser","--list")["sessions"])==1
            p.reload()
            wait_until(p,"document.querySelector('#page-image').naturalWidth > 0")
            assert first_id in p.locator("#page-image").get_attribute("src")
            q.close()
            box = p.locator("#page-overlay").bounding_box()
            p.mouse.move(
                box["x"] + 0.22 * box["width"], box["y"] + 0.34 * box["height"]
            )
            p.mouse.down()
            p.mouse.move(
                box["x"] + 0.35 * box["width"], box["y"] + 0.89 * box["height"], steps=5
            )
            p.mouse.up()
            p.fill("#comment-input", "提高绿色柱")
            p.click("#comment-save-btn")
            (tmp / "pending").touch()
            p.click("#submit-batch-btn")
            p.wait_for_selector('#submit-batch-label:has-text("重试")')
            assert not (tmp / "received").exists()
            (tmp / "pending").unlink()
            p.click("#submit-batch-btn")
            p.wait_for_selector('#submit-batch-label:has-text("等待")')
            state = cli("feedback", result["id"])
            assert state["batch"] in (tmp / "received").read_text()
            assert (
                Path(state["editable_path"]).read_bytes()
                == (ROOT / "examples/demo-v1.pptx").read_bytes()
            )
            assert state["comments"][0]["text"] == "提高绿色柱"
            assert any(
                m.get("fill_rgb") == "1C7163"
                for m in state["comments"][0].get("matched_elements", [])
            ), state["comments"][0]
            job = [result["id"],state["batch"]]
            ticket = cli("claim",*job,"--worker","测试处理者")["ticket"]
            comment_id = state["comments"][0]["id"]
            cli("progress",*job,comment_id,"question","--message","增加多少？","--ticket",ticket)
            p.wait_for_selector('.comment-thread:has-text("增加多少？")')
            p.fill(".answer-form textarea", "增加 0.8 英寸")
            p.click(".answer-form button")
            p.wait_for_selector(".answer-form",state="detached")
            assert cli("feedback",result["id"])["comments"][0]["replies"] == ["增加 0.8 英寸"]
            cli("progress",*job,comment_id,"ready","--ticket",ticket)
            original = Path(state["editable_path"])
            deck = Presentation(original)
            bar = deck.slides[0].shapes[5]
            assert str(bar.fill.fore_color.rgb) == "1C7163"
            bar.top -= Inches(0.8)
            bar.height += Inches(0.8)
            revised = tmp / "edited.pptx"
            deck.save(revised)
            result = cli(
                "revision",
                result["id"],
                "1",
                revised,
                "--batch",
                state["batch"],"--ticket",ticket,
            )
            wait_until(p,
                "document.querySelector('#page-image').src.includes('/pages/2/')"
            )
            assert p.locator("#comments-panel").is_hidden()
            assert result["changes"] and all(
                c["page"] == 1 and not c["unexpected"] for c in result["changes"]
            ), result
            assert (
                original.read_bytes() == (ROOT / "examples/demo-v1.pptx").read_bytes()
            )
            entries=cli("browser","--list")["sessions"]
            assert len(entries)==1 and entries[0]["scope"]==first_id
            assert cli("browser","--revoke",entries[0]["id"])["revoked"]==1
            p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            p.wait_for_selector("main:has-text('连接本机 AgentReview')")
            assert first_id in p.locator("main code").inner_text()
            assert cli("browser","--revoke-all")["revoked"]==0
            assert "pair=" not in p.url
            b.close()
            print("T3 bridge browser flow OK")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))

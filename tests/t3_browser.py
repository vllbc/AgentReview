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
                    f"http://127.0.0.1:{port}/api/reviews", trust_env=False
                ).raise_for_status()
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        result = cli("present", ROOT / "examples/demo-v1.pptx")
        assert result["url"] == (tmp / "url").read_text()
        with sync_playwright() as pl:
            b = pl.chromium.launch(channel="chrome")
            p = b.new_page()
            p.set_default_timeout(9000)
            p.goto(result["url"])
            p.wait_for_function(
                "document.querySelector('#page-image').naturalWidth > 0"
            )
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
                state["batch"],
            )
            p.wait_for_function(
                "document.querySelector('#page-image').src.includes('/pages/2/')"
            )
            assert p.locator("#comments-panel").is_hidden()
            assert result["changes"] and all(
                c["page"] == 1 and not c["unexpected"] for c in result["changes"]
            ), result
            assert (
                original.read_bytes() == (ROOT / "examples/demo-v1.pptx").read_bytes()
            )
            b.close()
            print("T3 bridge browser flow OK")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))

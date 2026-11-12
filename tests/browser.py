"""Headless browser integration on a private DB. Requires Chrome and LibreOffice."""

import io
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def check(browser, base):
    page = browser.new_page(viewport={"width": 1360, "height": 875})
    errors = []
    console_errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.set_default_timeout(6500)
    page.goto(base + "/panel.html")
    page.locator("input[type=file]").first.set_input_files(
        ROOT / "examples/demo-v1.pptx"
    )
    page.wait_for_function("location.hash.length>3")
    rid = page.url.split("#")[-1]
    url = base + "/api/reviews/" + rid

    def state():
        return httpx.get(url, trust_env=False).raise_for_status().json()

    page.wait_for_function(
        "Array.from(document.images).some(i=>i.complete&&i.width>300)"
    )
    assert state()["versions"][0]["pages"] == 3
    im = page.locator(".sheet img").first.bounding_box()
    page.mouse.move(im["x"] + 0.2 * im["width"], im["y"] + 0.32 * im["height"])
    page.mouse.down()
    page.mouse.move(
        im["x"] + 0.35 * im["width"], im["y"] + 0.92 * im["height"], steps=4
    )
    page.mouse.up()
    page.fill("textarea", "提高中间柱")
    page.get_by_text("保存批注").click()
    page.click("#send")
    page.wait_for_selector('#statusText:has-text("未发送给 AI")')
    assert state()["status"] == "submitted"
    assert not errors, errors
    assert not console_errors, console_errors
    page.close()


def wide(browser, base):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    console_errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.set_default_timeout(12000)
    page.goto(base)
    page.wait_for_selector("#empty-guide")
    assert page.locator("#file-input").count() == 0
    assert page.locator("#upload-dropzone").count() == 0
    assert page.locator("#upload-new-btn").count() == 0
    assert page.locator("#upload-revision-btn").count() == 0
    assert page.locator("#agent-pill-btn").is_visible()
    assert page.locator("#web-launch-form").is_visible()
    page.screenshot(path="/tmp/ar-home.png")
    page.click("#agent-pill-btn")
    page.wait_for_selector("#agent-modal:not([hidden])")
    assert page.locator(".agent-option-card").count() >= 5
    page.screenshot(path="/tmp/ar-agent-modal.png")
    page.keyboard.press("Escape")
    page.wait_for_selector("#agent-modal[hidden]", state="attached")
    with open(ROOT / "examples/demo-v1.pptx", "rb") as f:
        created = (
            httpx.post(
                base + "/api/reviews",
                headers={"X-Review": "1"},
                data={"managed": "true"},
                files={"file": ("demo-v1.pptx", f)},
                trust_env=False,
                timeout=30,
            )
            .raise_for_status()
            .json()
        )
    rid = created["id"]
    page.goto(base + "/#" + rid)
    page.wait_for_function(
        "location.hash.length>3&&document.querySelector('#page-image').naturalWidth>100"
    )
    # 0 notes: full-width document canvas, no version switcher, compare bar, or mode switch
    assert page.locator("#comments-panel").is_hidden()
    assert page.locator("#canvas-guide-pill").is_visible()
    assert page.locator("#version-select").count() == 0
    assert page.locator("#compare-bar").count() == 0
    assert page.locator("#mode-screenshot-btn").count() == 0
    assert page.locator("#mode-annotate-btn").count() == 0

    url = base + "/api/reviews/" + rid

    def state():
        return httpx.get(url, trust_env=False).raise_for_status().json()

    page.click("#next-page-btn")
    page.wait_for_function("document.querySelector('#page-image').src.endsWith('/2')")
    page.click("#prev-page-btn")
    page.click("#zoom-in-btn")
    page.click("#zoom-reset-btn")
    page.wait_for_function("document.querySelector('#page-image').src.endsWith('/1')")
    page.wait_for_timeout(200)
    box = page.locator("#page-overlay").bounding_box()

    def point(x, y):
        page.mouse.move(
            box["x"] + x * box["width"], box["y"] + y * box["height"], steps=6
        )

    # Add a comment and test empty-text validation
    point(0.20, 0.32)
    page.mouse.down()
    point(0.35, 0.92)
    page.mouse.up()
    page.click("#comment-save-btn")
    page.wait_for_selector("#composer-error:not([hidden])")
    page.fill("#comment-input", "提高中间柱")
    page.click("#comment-save-btn")
    page.wait_for_selector('#comments-list:has-text("提高中间柱")')

    # Add a second draft comment and delete it
    page.mouse.click(box["x"] + 0.7 * box["width"], box["y"] + 0.5 * box["height"])
    page.fill("#comment-input", "临时批注")
    page.click("#comment-save-btn")
    page.wait_for_selector('#comments-list:has-text("临时批注")')
    page.locator(".comment-delete-btn").last.click()
    page.wait_for_function(
        '!document.querySelector("#comments-list").textContent.includes("临时批注")'
    )

    # Overflow menu includes save current page PNG
    page.click("#more-menu-btn")
    assert page.locator("#save-page-png-btn").is_visible()
    page.keyboard.press("Escape")

    # Recording mode: start -> voice button visible -> draw laser stroke -> stop -> save with note
    page.click("#record-btn")
    page.wait_for_selector("#recording-bar:not([hidden])")
    assert page.locator("#recording-voice-btn").is_visible()
    point(0.25, 0.45)
    page.mouse.down()
    point(0.45, 0.65)
    page.mouse.up()
    page.wait_for_timeout(450)
    page.click("#recording-stop-btn")
    page.wait_for_selector("#recording-modal:not([hidden])")
    page.fill("#recording-note-input", "按我划线的方向微调")
    page.click("#recording-save-btn")
    page.wait_for_selector('#comments-list:has-text("按我划线的方向微调")')
    page.screenshot(path="/tmp/ar-before.png")

    # Check single-row topbar across narrow viewports (820, 490, 390)
    for w, h in [(820, 800), (490, 760), (390, 820)]:
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(120)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        tb = page.locator("#topbar").bounding_box()
        assert tb["height"] <= 48, (w, tb)
        if w == 490:
            page.screenshot(path="/tmp/ar-mobile.png")
    page.set_viewport_size({"width": 1400, "height": 900})
    page.wait_for_timeout(120)

    # Submit batch -> verify feedback includes matched_elements & recording
    page.click("#submit-batch-btn")
    page.wait_for_function(
        "document.querySelector('#app').dataset.reviewStatus==='submitted'"
    )
    fb = httpx.get(url + "/feedback", trust_env=False).raise_for_status().json()
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.click("#submit-batch-btn")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert rid in copied and fb["batch"] in copied
    assert fb["comments"][0]["matched_elements"]
    assert len(fb["recordings"]) == 1
    assert fb["recordings"][0]["note"] == "按我划线的方向微调"

    # Push revision v2 -> auto-refreshes cleanly to v2 with fresh empty rail
    with open(ROOT / "examples/demo-v2.pptx", "rb") as f:
        httpx.post(
            url + "/revision",
            data={"version": "1", "batch": fb["batch"]},
            headers={"X-Review": "1"},
            files={"file": ("deck.pptx", f)},
            trust_env=False,
            timeout=30,
        ).raise_for_status()
    page.wait_for_function(
        "document.querySelector('#page-image').src.includes('/pages/2/')"
    )
    assert page.locator("#comments-panel").is_hidden()
    page.screenshot(path="/tmp/ar-compare.png")

    # Verify HTML report hover-to-pick element + click snap + custom drag both work smoothly
    with open(ROOT / "examples/sample-report.html", "rb") as f:
        html_created = (
            httpx.post(
                base + "/api/reviews",
                headers={"X-Review": "1"},
                files={"file": ("sample-report.html", f, "text/html")},
                trust_env=False,
                timeout=30,
            )
            .raise_for_status()
            .json()
        )
    page.goto(base + "/#" + html_created["id"])
    page.wait_for_function("document.querySelector('#page-image').naturalHeight > 1400")
    page.wait_for_timeout(300)
    hbox = page.locator("#page-overlay").bounding_box()
    # Hover over #report-title (near top-left of container)
    page.mouse.move(hbox["x"] + 0.35 * hbox["width"], hbox["y"] + 0.11 * hbox["height"])
    page.wait_for_selector("#hover-box:not([hidden])")
    hover_label = page.inner_text("#hover-label").strip()
    assert hover_label, "Expected hover label on HTML element"
    page.screenshot(path="/tmp/ar-hover.png")
    # Single click snaps directly to the hovered element
    page.mouse.click(
        hbox["x"] + 0.35 * hbox["width"], hbox["y"] + 0.11 * hbox["height"]
    )
    page.wait_for_selector("#comment-composer:not([hidden])")
    assert page.inner_text("#composer-coords").strip() == hover_label
    page.click("#comment-cancel-btn")
    # Freeform drag still overrides hover and selects custom box
    page.mouse.move(hbox["x"] + 0.15 * hbox["width"], hbox["y"] + 0.25 * hbox["height"])
    page.mouse.down()
    page.mouse.move(
        hbox["x"] + 0.80 * hbox["width"], hbox["y"] + 0.45 * hbox["height"], steps=6
    )
    assert page.locator("#hover-box").is_hidden()
    page.mouse.up()
    page.wait_for_selector("#comment-composer:not([hidden])")
    assert page.inner_text("#composer-coords").strip() == "第 1 页"
    page.click("#comment-cancel-btn")

    # Verify long image switches to top-aligned .is-long-page layout
    long_buf = io.BytesIO()
    Image.new("RGB", (900, 3200), "#ffffff").save(long_buf, "PNG")
    long_created = (
        httpx.post(
            base + "/api/reviews",
            headers={"X-Review": "1"},
            files={"file": ("long.png", long_buf.getvalue(), "image/png")},
            trust_env=False,
            timeout=30,
        )
        .raise_for_status()
        .json()
    )
    page.goto(base + "/#" + long_created["id"])
    page.wait_for_function(
        "document.querySelector('#page-image').naturalHeight === 3200"
    )
    page.wait_for_selector("#stage-row.is-long-page")

    assert not errors, errors
    assert not console_errors, console_errors
    page.close()


def main():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agentreview.server:app",
                "--port",
                str(port),
                "--log-level",
                "error",
            ],
            cwd=ROOT,
            env=dict(os.environ, AGENTREVIEW_HOME=tmp),
        )
        try:
            for _ in range(80):
                try:
                    httpx.get(base, trust_env=False).raise_for_status()
                    break
                except httpx.ConnectError:
                    time.sleep(0.1)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome")
                wide(browser, base)
                check(browser, base)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()

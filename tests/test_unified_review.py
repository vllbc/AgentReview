"""Unified native deliverable open + floating dock review context + multi-round E2E tests.

All tests run in isolated temp AGENTREVIEW_HOME / AGENTREVIEW_CONFIG_HOME with mocked
openers and fake T3 receiver. Never launches real apps or contacts live sessions.
"""

from __future__ import annotations

import base64
import io
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from PIL import Image, ImageDraw

from agentreview import (
    cli,
    client,
    deliverable,
    desktop,
    live,
    privacy,
    server,
    structure,
    verify,
)


def _make_png(color=(245, 247, 250), accent=None, size=(240, 120)) -> bytes:
    im = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(im)
    draw.rectangle((10, 10, 90, 60), fill=(37, 99, 235))
    if accent:
        draw.rectangle(accent, fill=(220, 38, 38))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _make_minimal_pptx(slides: list[list[tuple[str, str]]]) -> bytes:
    """Create a valid lightweight PPTX zip with slides and text shapes (stdlib only)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        for idx, shapes in enumerate(slides, 1):
            sp_xml = []
            for s_idx, (name, text) in enumerate(shapes, 1):
                sp_xml.append(
                    f'<p:sp><p:nvSpPr><p:cNvPr id="{s_idx}" name="{name}"/></p:nvSpPr>'
                    f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"
                )
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                f"<p:cSld><p:spTree>{''.join(sp_xml)}</p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml)
    return buf.getvalue()


def _make_minimal_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        )
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cfg = tmp_path / "cfg"
    home.mkdir(mode=0o700)
    cfg.mkdir(mode=0o700)
    monkeypatch.setenv("AGENTREVIEW_HOME", str(home))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(cfg))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    return tmp_path


def test_native_open_dispatch_and_fallbacks(isolated, monkeypatch):
    calls: list[tuple[list[str], bool]] = []
    monkeypatch.setattr(deliverable.sys, "platform", "darwin")
    monkeypatch.setattr(
        deliverable, "_run_open", lambda cmd, detach=False: (calls.append((cmd, detach)) or True)
    )

    # 1. URL -> default browser
    r_url = deliverable.open_deliverable("http://127.0.0.1:3000/app", kind="web")
    assert r_url == {"viewer_mode": "native", "opened_with": "browser", "opened": True}
    assert calls[-1] == (["/usr/bin/open", "http://127.0.0.1:3000/app"], False)

    # 2. Local HTML -> default browser
    html = isolated / "report.html"
    html.write_text("<h1>Hello</h1>", encoding="utf-8")
    r_html = deliverable.open_deliverable(str(html))
    assert r_html["viewer_mode"] == "native" and r_html["opened_with"] == "browser"

    # 3. PDF / PNG -> default app (Preview)
    pdf = isolated / "spec.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    r_pdf = deliverable.open_deliverable(str(pdf))
    assert r_pdf["viewer_mode"] == "native" and r_pdf["opened_with"] == "default_app"

    # 4. PPTX with Keynote installed -> native app
    pptx = isolated / "deck.pptx"
    pptx.write_bytes(_make_minimal_pptx([[("Title", "Q4 Plan")]]))
    monkeypatch.setattr(deliverable, "detect_office_app", lambda ext: "Keynote" if ext == ".pptx" else None)
    r_pptx = deliverable.open_deliverable(str(pptx))
    assert r_pptx["viewer_mode"] == "native" and r_pptx["opened_with"] == "Keynote"

    # 5. PPTX/DOCX with NO Office installed -> auto-fallback to QuickLook
    docx = isolated / "brief.docx"
    docx.write_bytes(_make_minimal_docx(["Executive Summary"]))
    monkeypatch.setattr(deliverable, "detect_office_app", lambda _ext: None)
    monkeypatch.setattr(deliverable.shutil, "which", lambda name: "/usr/bin/qlmanage" if name == "qlmanage" else None)
    r_ql = deliverable.open_deliverable(str(docx), web_fallback_url="http://127.0.0.1:7823/#abc")
    assert r_ql["viewer_mode"] == "native" and r_ql["opened_with"] == "quicklook"
    assert calls[-1] == (["/usr/bin/qlmanage", "-p", str(docx.resolve())], True)

    # 6. No Office and no QuickLook -> auto-fallback to Web preview
    monkeypatch.setattr(deliverable.shutil, "which", lambda _name: None)
    monkeypatch.setattr(Path, "is_file", lambda self: str(self) != "/usr/bin/qlmanage")
    r_web_fb = deliverable.open_deliverable(str(docx), web_fallback_url="http://127.0.0.1:7823/#abc")
    assert r_web_fb["viewer_mode"] == "web" and r_web_fb["opened_with"] == "web" and r_web_fb["opened"] is True

    # 7. Explicit viewer="web" never opens native app
    before_len = len(calls)
    r_explicit_web = deliverable.open_deliverable(str(pdf), viewer="web")
    assert r_explicit_web == {"viewer_mode": "web", "opened_with": "web", "opened": False}
    assert len(calls) == before_len


def test_ocr_to_document_structure_exact_and_inferred():
    pptx_bytes = _make_minimal_pptx(
        [
            [("Title 1", "Company Overview 2026"), ("Footer", "Confidential Quarterly Deck")],
            [
                ("Title 2", "Revenue Growth Breakdown"),
                ("Chart 2", "Enterprise ARR reached $18.4M in Q4"),
                ("Footer", "Confidential Quarterly Deck"),
            ],
            [("Title 3", "Hiring Roadmap"), ("Body 3", "Backend platform engineers")],
        ]
    )
    pages = structure.extract_pptx_stdlib(pptx_bytes)
    assert len(pages) == 3

    # Exact distinctive phrase match on Slide 2
    exact = structure.match_ocr_to_document(
        pages,
        "Revenue Growth Breakdown\nEnterprise ARR reached $18.4M in Q4",
        review_id="a" * 32,
        version=1,
    )
    assert exact is not None
    assert exact["page"] == 2
    assert exact["match_kind"] == "exact"
    assert exact["match_label"] == "精准匹配"
    assert exact["matched_elements"][0]["name"] in ("Title 2", "Chart 2")

    # Partial / ambiguous overlap -> clearly labeled inferred
    inferred = structure.match_ocr_to_document(
        pages,
        "Confidential Quarterly Deck overview",
        review_id="a" * 32,
        version=1,
    )
    assert inferred is not None
    assert inferred["match_kind"] == "inferred"
    assert inferred["match_label"] == "推测定位"
    assert len(inferred["candidate_pages"]) >= 2

    # DOCX stdlib structure reverse lookup (Chinese CJK support)
    docx_bytes = _make_minimal_docx(
        ["项目背景与目标说明", "第三季度核心转化率提升方案与实验数据对比"]
    )
    docx_pages = structure.extract_document_structure_light("plan.docx", docx_bytes)
    cjk_match = structure.match_ocr_to_document(
        docx_pages, "核心转化率提升方案", review_id="b" * 32, version=1
    )
    assert cjk_match is not None
    assert cjk_match["match_kind"] == "exact"
    assert cjk_match["matched_elements"][0]["paragraph_index"] == 2


def test_unified_deliverable_e2e_present_annotate_revision_and_verify(isolated, monkeypatch):
    """Full loop: Agent present -> native open + dock bind -> dock annotate + OCR match
    -> retry dedup -> submit revision v2 -> reopen v2 -> verify reject Round 2 -> v3 -> accept.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    fake_t3 = isolated / "fake_t3.sh"
    fake_t3.write_text(
        '#!/bin/sh\n'
        'if [ "$2" = "show" ]; then\n'
        '  echo \'{"thread":{"threadId":"t3-review-thread","pendingRequestCount":0}}\'\n'
        'elif [ "$2" = "list" ]; then\n'
        '  echo "[]"\n'
        'elif [ "$2" = "send" ]; then\n'
        '  echo "$4" >> "$AGENTREVIEW_HOME/t3_messages.log"\n'
        'fi\n',
        encoding="utf-8",
    )
    fake_t3.chmod(0o700)

    monkeypatch.setenv("AGENTREVIEW_PORT", str(port))
    monkeypatch.setenv("AGENTREVIEW_T3", str(fake_t3))
    monkeypatch.setenv("T3CODE_THREAD_ID", "t3-review-thread")
    monkeypatch.setattr(cli, "PORT", port)
    monkeypatch.setattr(cli, "BASE", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(cli, "API", f"http://127.0.0.1:{port}/api/reviews")

    env = {
        **dict(cli.os.environ),
        "AGENTREVIEW_PORT": str(port),
        "AGENTREVIEW_HOME": str(isolated / "home"),
        "AGENTREVIEW_CONFIG_HOME": str(isolated / "cfg"),
        "AGENTREVIEW_T3": str(fake_t3),
        "AGENTREVIEW_NO_NATIVE_OPEN": "1",
    }
    srv = subprocess.Popen([sys.executable, "-m", "agentreview.cli", "serve"], env=env)
    try:
        with httpx.Client(base_url=cli.BASE, trust_env=False) as http:
            for _ in range(100):
                try:
                    if http.get("/api/health").status_code == 200:
                        break
                except httpx.ConnectError:
                    time.sleep(0.05)
            else:
                pytest.fail("isolated server did not start")

        # Prepare v1, v2, v3 PPTX deliverables (works even without LibreOffice via native fallback!)
        v1 = isolated / "roadmap-v1.pptx"
        v1.write_bytes(
            _make_minimal_pptx(
                [
                    [("Title", "Roadmap Intro")],
                    [("Heading", "Pricing Tier Comparison"), ("Cell", "Pro Plan $49/mo")],
                ]
            )
        )
        v2 = isolated / "roadmap-v2.pptx"
        v2.write_bytes(
            _make_minimal_pptx(
                [
                    [("Title", "Roadmap Intro")],
                    [("Heading", "Pricing Tier Comparison"), ("Cell", "Pro Plan $39/mo")],
                ]
            )
        )

        # Mock native opener to record calls without touching system GUI
        opened_targets: list[str] = []
        monkeypatch.setattr(deliverable.sys, "platform", "darwin")
        monkeypatch.setattr(deliverable, "detect_office_app", lambda _ext: "Keynote")
        monkeypatch.setattr(
            deliverable,
            "_run_open",
            lambda cmd, detach=False: (opened_targets.append(cmd[-1]) or True),
        )

        # 1. Agent calls present(v1) -> opens natively + binds floating dock active review
        pres = cli.present(str(v1))
        rid = pres["id"]
        assert pres["linked"] is True
        assert pres["viewer_mode"] == "native"
        assert pres["opened_with"] == "Keynote"
        assert pres["dock_summoned"] is True
        assert opened_targets[-1] == str(v1.resolve())

        # 2. Floating dock polls active_review via RPC
        active_resp = client.request({"client": "active_review"})
        active = active_resp["active"]
        assert active["review_id"] == rid
        assert active["version"] == 1
        assert active["target"] == "t3-review-thread"
        assert active["deliverable_path"] == str(v1.resolve())

        # 3. User annotates via floating dock (carrying review_context + OCR + clean baseline)
        before_png = _make_png()
        marked_png = _make_png(accent=(140, 20, 200, 70))
        req_id = "11111111-1111-4111-8111-111111111111"
        send_payload = {
            "target": "t3-review-thread",
            "request_id": req_id,
            "items": [
                {
                    "target": "t3-review-thread",
                    "text": "把 Pro Plan 价格改成 $39/mo",
                    "application": "Keynote",
                    "bundle_id": "com.apple.iWork.Keynote",
                    "screen_rect": [100, 100, 240, 120],
                    "window_id": 42,
                    "scale": 2.0,
                    "ocr_text": "Pricing Tier Comparison\nPro Plan $49/mo",
                    "png": base64.b64encode(marked_png).decode("ascii"),
                    "safe_baseline_png": base64.b64encode(before_png).decode("ascii"),
                    "review_context": {
                        "review_id": rid,
                        "version": 1,
                        "kind": "file",
                        "name": v1.name,
                        "deliverable_path": str(v1.resolve()),
                    },
                }
            ],
        }
        sent = desktop.send(send_payload, "t3-review-thread")
        assert sent["id"] == rid
        assert sent["delivery"] == "sent"
        assert "精准匹配" in sent["markdown"]
        assert "第 2 页" in sent["markdown"]
        assert str(v1.resolve()) in sent["markdown"]

        # 4. Duplicate retry with same request_id recovers exact receipt without double-sending
        retry = desktop.send(send_payload, "t3-review-thread")
        assert retry.get("recovered") is True
        assert retry["batch"] == sent["batch"]
        t3_log = (isolated / "home" / "t3_messages.log").read_text(encoding="utf-8").splitlines()
        assert len(t3_log) == 1

        # 5. Browser view MUST strip local deliverable_path / snapshot_path / desktop_capture
        with server.db() as con:
            raw_state = server.get(con, rid)
        bview = privacy.browser_view(raw_state)
        assert "deliverable_path" not in str(bview)
        assert "snapshot_path" not in str(bview)
        assert "desktop_capture" not in str(bview)
        assert "raw_before_path" not in str(bview)

        # 6. Agent reads feedback(rid) -> gets crop, document_match (exact slide 2), editable_path
        fb = cli.feedback(rid)
        assert fb["batch"] == sent["batch"]
        assert fb["deliverable_path"] == str(v1.resolve())
        assert len(fb["comments"]) == 1
        c1 = fb["comments"][0]
        assert c1["page"] == 2
        assert c1["document_match"]["match_kind"] == "exact"
        assert c1["document_match"]["match_label"] == "精准匹配"
        assert Path(c1["crop_path"]).read_bytes().startswith(b"\x89PNG")

        # 7. Privacy check: minimal/masked entry MUST NOT attach OCR or document_match
        prev_masked = client.request(
            {
                "client": "preview_evidence",
                "target": "t3-review-thread",
                "items": [
                    {
                        "target": "t3-review-thread",
                        "text": "masked note",
                        "masks": [[0.1, 0.1, 0.4, 0.4]],
                        "ocr_text": "Pricing Tier Comparison\nPro Plan $49/mo",
                        "review_context": {
                            "review_id": rid,
                            "version": 1,
                            "kind": "file",
                            "name": v1.name,
                            "deliverable_path": str(v1.resolve()),
                        },
                    }
                ],
            }
        )
        ctx_masked = prev_masked["items"][0]["context"]
        assert "ocr_text" not in ctx_masked
        assert "document_match" not in ctx_masked
        assert ctx_masked["review_id"] == rid

        # 8. Agent submits v2 revision -> updates active_review + triggers pending_verify
        rev2 = cli.upload(str(v2), rid, version=1, batch=fb["batch"], allow_native_fallback=True)
        assert rev2["version"] == 2

        active_v2 = client.request({"client": "active_review"})["active"]
        assert active_v2["version"] == 2
        assert active_v2["revision_version"] == 2
        assert active_v2["revision_at"] > 0
        assert active_v2["pending_verify"] is True
        assert active_v2["pending_verify_info"]["id"] == rid
        assert active_v2["pending_verify_info"]["comment_id"] == c1["id"]

        # 9. Reopen v2 via RPC opens new path v2 (including in-place revisions)
        reopen2 = client.request({"client": "reopen_review", "id": rid})
        assert reopen2["ok"] is True and reopen2["version"] == 2
        assert opened_targets[-1] == str(v2.resolve())

        # 10. Native Before/After verify -> reject Round 2 -> stays on SAME rid with clean after.png!
        after_v2_png = _make_png(accent=(120, 30, 180, 90))
        rep1 = verify.verify_desktop_capture(rid, after_v2_png, c1["id"])
        assert rep1["ok"] is True and rep1["verdict"] == "changed"

        rej = verify.reject_verification(
            rid, "字号还是偏小", "t3-review-thread", c1["id"], expected=rep1["report_id"]
        )
        assert rej["ok"] is True
        assert rej["id"] == rid
        assert rej["comment_id"] != c1["id"]

        # Agent reads Round 2 feedback on the SAME review ID
        fb2 = cli.feedback(rid)
        assert len(fb2["comments"]) == 1
        c2 = fb2["comments"][0]
        assert c2["id"] == rej["comment_id"]
        assert "字号还是偏小" in c2["text"]

        # Agent overwrites v2 in-place and submits v3 -> reopen_review must open the actual updated file
        staged = isolated / "临时修订.pptx"
        staged.write_bytes(v1.read_bytes())
        saved = v2.read_bytes()
        v2.write_bytes(b"local edits")
        with pytest.raises(ValueError, match="原稿已变化"):
            cli.upload(staged, rid, version=2, batch=fb2["batch"], overwrite=True)
        assert v2.read_bytes() == b"local edits"
        v2.write_bytes(saved)
        rev3 = cli.upload(staged, rid, version=2, batch=fb2["batch"], allow_native_fallback=True, overwrite=True)
        assert v2.read_bytes() == staged.read_bytes() != saved
        assert rev3["version"] == 3
        reopen3 = client.request({"client": "reopen_review", "id": rid})
        assert Path(reopen3["target"]) == v2.resolve() and not reopen3["snapshot_only"]

        # Final verify & accept -> review becomes approved
        after_v3_png = _make_png(accent=(150, 20, 210, 80))
        rep2 = verify.verify_desktop_capture(rid, after_v3_png, c2["id"])
        acc = verify.accept_verification(rid, c2["id"], expected=rep2["report_id"])
        assert acc["ok"] is True and acc["remaining"] == 0

        # 11. No-permission Web preview switch + Exit review mode
        web_sw = client.request({"client": "open_review_web", "id": rid})
        assert web_sw["ok"] is True and f"/#{rid}" in web_sw["url"]
        exited = client.request({"client": "exit_review", "id": rid})
        assert exited["cleared"] == rid
        assert client.request({"client": "active_review"})["active"] is None

        # 12. Native web review (zero Playwright!) -> open system browser + dock bind + web_done
        web_res = cli.launch_web(
            "http://127.0.0.1:3000/dashboard?token=supersecret", viewer="native"
        )
        assert web_res["viewer_mode"] == "native" and web_res["opened_with"] == "browser"
        wrid = web_res["id"]
        wactive = client.request({"client": "active_review"})["active"]
        assert wactive["review_id"] == wrid and wactive["kind"] == "web"
        assert "supersecret" not in wactive["deliverable_url"]

        wsent = desktop.send(
            {
                "target": "t3-review-thread",
                "items": [
                    {
                        "target": "t3-review-thread",
                        "text": "调整顶部导航间距",
                        "application": "Safari",
                        "bundle_id": "com.apple.Safari",
                        "screen_rect": [50, 50, 240, 120],
                        "png": base64.b64encode(before_png).decode("ascii"),
                        "review_context": {
                            "review_id": wrid,
                            "version": 1,
                            "kind": "web",
                            "name": "127.0.0.1:3000",
                            "deliverable_url": "http://127.0.0.1:3000/dashboard?token=supersecret",
                        },
                    }
                ],
            },
            "t3-review-thread",
        )
        assert wsent["id"] == wrid
        assert "supersecret" not in wsent["markdown"]
        live.complete(wrid, wsent["batch"], "web")
        wactive_done = client.request({"client": "active_review"})["active"]
        assert wactive_done["pending_verify"] is True
        assert wactive_done["pending_verify_info"]["id"] == wrid
    finally:
        srv.terminate()
        srv.wait(timeout=10)


def test_calling_t3_thread_overrides_previously_selected_receiver(isolated, monkeypatch):
    """Reproduces the ACL 2027 bug: a manually selected receiver in agent.json
    (Claude Code, another T3 thread, or manual copy) must NOT hijack a deliverable
    presented from a live T3 Code thread, nor mutate agent.json.
    """
    from agentreview import agents, t3, terminal_bridge

    proj = isolated / "proj"
    proj.mkdir()
    fake_claude = isolated / "claude"
    fake_claude.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_claude.chmod(0o700)
    monkeypatch.setattr(agents, "installed", lambda name: str(fake_claude) if name == "claude" else None)

    threads = {
        "old-t3-thread": {"threadId": "old-t3-thread", "title": "旧对话", "pendingRequestCount": 0},
        "acl-2027-thread": {
            "threadId": "acl-2027-thread",
            "title": "ACL 2027 论文大纲、图表与实验规划",
            "pendingRequestCount": 0,
        },
    }
    monkeypatch.setattr(t3, "inspect_thread", lambda tid: threads[tid])

    # Case 1: User previously manually selected Claude Code in Mac client
    agents.configure("claude", proj)
    saved_before = agents.settings()
    monkeypatch.setenv("T3CODE_THREAD_ID", "acl-2027-thread")
    assert agents.resolve() != "acl-2027-thread"  # Daily desktop receiver stays Claude Code!
    assert agents.resolve_caller() == "acl-2027-thread"  # Calling thread wins for deliverables!
    assert agents.target_display_label("acl-2027-thread").startswith("T3 · ACL 2027")
    assert agents.settings() == saved_before  # Never overwrites agent.json!

    # Explicit opt-in --use-default still honors saved agent.json
    assert agents.label(agents.resolve_caller(use_configured=True)) == "Claude Code"

    # Case 2: User previously manually selected another T3 thread
    agents.configure("t3", session_id="old-t3-thread")
    assert agents.resolve() == "old-t3-thread"
    assert agents.resolve_caller() == "acl-2027-thread"

    # Case 3: User previously selected manual copy
    agents.configure("manual")
    assert agents.resolve() is None
    assert agents.resolve_caller() == "acl-2027-thread"

    # Case 4: Live ancestor TUI (no T3CODE_THREAD_ID) beats saved agent.json
    monkeypatch.delenv("T3CODE_THREAD_ID")
    monkeypatch.setenv("AGENTREVIEW_ALLOW_CALLER_TUI", "1")
    monkeypatch.setattr(
        terminal_bridge,
        "detect_caller_agent",
        lambda: {
            "agent": "claude",
            "project": str(proj),
            "session_id": "live-tty:/dev/ttys009#abc123",
            "host": "Ghostty",
        },
    )
    resolved_tui = agents.resolve_caller()
    assert resolved_tui and "live-tty:/dev/ttys009#abc123" in resolved_tui
    assert agents.settings()["agent"] == "manual"  # Saved config untouched!

    # Case 5: No calling T3 thread and no calling TUI -> falls back to agent.json
    monkeypatch.setattr(terminal_bridge, "detect_caller_agent", lambda: None)
    assert agents.resolve_caller() is None
    agents.configure("t3", session_id="old-t3-thread")
    assert agents.resolve_caller() == "old-t3-thread"


def test_native_page_hint_visual_grounding_and_auto_v1_v2_diff(isolated, monkeypatch):
    """Closes the last two gaps of native mode vs built-in web editor:
    1) Native page hint (Preview/Keynote/PowerPoint/Browser) + pure visual template
       grounding on a zero-OCR chart/formula page -> exact page + doc_box.
    2) Automatic v1<->v2 document-coordinate Before/After diff ready in 0ms on revision.
    """
    # 1. Native page hint parsing across EN/ZH macOS apps
    assert structure.parse_native_page_hint(window_title="main.pdf (page 3 of 9)") == {
        "page": 3,
        "total": 9,
        "source": "window_title",
    }
    assert structure.parse_native_page_hint(window_title="main.pdf（第 4 页，共 9 页）") == {
        "page": 4,
        "total": 9,
        "source": "window_title",
    }
    assert structure.parse_native_page_hint(ax_text="幻灯片 5/12") == {
        "page": 5,
        "total": 12,
        "source": "ax_status",
    }
    assert structure.parse_native_page_hint(url="http://127.0.0.1:8080/main.pdf#page=6") == {
        "page": 6,
        "source": "url",
    }

    # 2. Build a 2-page synthetic document where Page 2 has a distinct pure-visual chart (zero OCR!)
    def make_page(page_no: int, bar_color=(37, 99, 235)) -> bytes:
        im = Image.new("RGB", (600, 800), (250, 250, 252))
        d = ImageDraw.Draw(im)
        if page_no == 1:
            d.rectangle((60, 80, 540, 140), fill=(30, 41, 59))
            d.ellipse((180, 260, 420, 500), fill=(16, 185, 129))
        else:
            # Distinct asymmetric bar chart in lower half of Page 2
            d.rectangle((90, 420, 510, 680), outline=(15, 23, 42), width=4)
            d.rectangle((130, 540, 190, 670), fill=(100, 116, 139))
            d.rectangle((240, 460, 310, 670), fill=bar_color)
            d.rectangle((360, 500, 450, 670), fill=(15, 23, 42))
            d.line((110, 440, 480, 620), fill=(245, 158, 11), width=6)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    p1_v1 = make_page(1)
    p2_v1 = make_page(2, bar_color=(37, 99, 235))
    p2_v2 = make_page(2, bar_color=(239, 68, 68))

    # Crop the chart from Page 2 v1 (pure visual, zero OCR text!)
    with Image.open(io.BytesIO(p2_v1)) as full_p2:
        chart_crop_im = full_p2.crop((84, 412, 516, 688))
        cbuf = io.BytesIO()
        chart_crop_im.save(cbuf, "PNG")
        chart_crop = cbuf.getvalue()

    # Seed a 2-page v1 review in isolated SQLite
    rid = "c" * 32
    with server.db(True) as con:
        server.save(
            con,
            {
                "id": rid,
                "name": "paper.pdf",
                "version": 1,
                "versions": [{"version": 1, "name": "paper.pdf", "pages": 2, "changes": []}],
                "comments": [],
                "status": "draft",
                "managed": True,
                "deliverable": {"kind": "file", "name": "paper.pdf", "version": 1, "path": str(isolated / "paper.pdf")},
            },
        )
        con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 1, 1, p1_v1))
        con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 1, 2, p2_v1))
        con.execute(
            "INSERT INTO structures VALUES(?,?,?,?)",
            (
                rid,
                1,
                2,
                '[{"kind":"pdf_text","page":2,"box":[0.14,0.51,0.72,0.35],"text":"Figure 2: Ablation chart"}]',
            ),
        )

    # 3. Submit dock annotation with NO ocr_text and NO page_hint -> visual template grounding must find Page 2 + doc_box!
    sent = desktop.send(
        {
            "target": "",
            "items": [
                {
                    "target": "",
                    "text": "把中间柱子改成红色",
                    "application": "Preview",
                    "bundle_id": "com.apple.Preview",
                    "screen_rect": [100, 200, 432, 276],
                    "png": base64.b64encode(chart_crop).decode("ascii"),
                    "safe_baseline_png": base64.b64encode(chart_crop).decode("ascii"),
                    "review_context": {
                        "review_id": rid,
                        "version": 1,
                        "kind": "file",
                        "name": "paper.pdf",
                    },
                }
            ],
        },
        None,
    )
    assert sent["id"] == rid
    with server.db() as con:
        s1 = server.get(con, rid)
    c = s1["comments"][0]
    assert c["page"] == 2
    assert isinstance(c.get("doc_box"), list) and len(c["doc_box"]) == 4
    # Located box should closely match [84/600=0.14, 412/800=0.515, 432/600=0.72, 276/800=0.345]
    assert abs(c["doc_box"][0] - 0.14) < 0.08
    assert abs(c["doc_box"][1] - 0.515) < 0.08
    assert c["desktop_capture"]["document_match"]["matched_elements"][0]["text"] == "Figure 2: Ablation chart"

    # 4. Simulate Agent submitting v2 (Page 2 bar changed blue -> red) -> automatic v1<->v2 diff!
    with server.db(True) as con:
        s2 = server.get(con, rid)
        s2["version"] = 2
        s2["versions"].append({"version": 2, "name": "paper.pdf", "pages": 2, "changes": []})
        s2["status"] = "review"
        s2["comments"][0]["status"] = "review"
        s2.pop("batch", None)
        con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 2, 1, p1_v1))
        con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 2, 2, p2_v2))
        assert verify.auto_verify_document_revision(con, s2) is True
        server.save(con, s2)

    # 5. Floating dock pending_verification IMMEDIATELY has auto_report ready (0ms slider, no recapture!)
    pend = verify.pending_verification(review_id=rid)
    assert pend is not None
    auto_rep = pend.get("auto_report")
    assert auto_rep and auto_rep["ok"] is True
    assert auto_rep["auto_document_diff"] is True
    assert auto_rep["comparison_scope"] == "page"
    assert Path(auto_rep["before_path"]).read_bytes() == p2_v1
    assert Path(auto_rep["after_path"]).read_bytes() == p2_v2
    assert auto_rep["verdict"] == "changed"
    assert Path(auto_rep["before_path"]).read_bytes().startswith(b"\x89PNG")
    assert Path(auto_rep["after_path"]).read_bytes().startswith(b"\x89PNG")
    assert Path(auto_rep["diff_path"]).read_bytes().startswith(b"\x89PNG")

    # 6. Accepting the auto-generated report completes the review cleanly!
    acc = verify.accept_verification(rid, c["id"], expected=auto_rep["report_id"])
    assert acc["ok"] is True and acc["status"] == "approved" and acc["remaining"] == 0


def test_native_browser_open_html_svg_and_resume_review(isolated, monkeypatch):
    """HTML and SVG files must always open visually in the default browser
    (never raw XML/HTML in an IDE), and `resume` must reopen natively bound to the caller.
    """
    from agentreview import agents, cli, deliverable, t3

    html_file = isolated / "report.html"
    html_file.write_text("<html><body><h1>Demo</h1></body></html>", encoding="utf-8")
    svg_file = isolated / "diagram.svg"
    svg_file.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="40"></svg>', encoding="utf-8")

    cmds: list[list[str]] = []
    monkeypatch.setattr(deliverable.sys, "platform", "darwin")
    monkeypatch.setattr(deliverable, "_default_browser_bundle_macos", lambda: "com.google.Chrome")
    monkeypatch.setattr(deliverable, "_run_open", lambda cmd, detach=False: cmds.append(list(cmd)) or True)

    res_html = deliverable.open_deliverable(str(html_file), kind="file", viewer="auto")
    res_svg = deliverable.open_deliverable(str(svg_file), kind="file", viewer="auto")
    assert res_html == {"viewer_mode": "native", "opened_with": "browser", "opened": True}
    assert res_svg == {"viewer_mode": "native", "opened_with": "browser", "opened": True}
    assert cmds[0] == ["/usr/bin/open", "-b", "com.google.Chrome", str(html_file.resolve())]
    assert cmds[1] == ["/usr/bin/open", "-b", "com.google.Chrome", str(svg_file.resolve())]

    # Fallback when default bundle ID is unavailable -> uses installed browser -a Safari
    cmds.clear()
    monkeypatch.setattr(deliverable, "_default_browser_bundle_macos", lambda: None)
    monkeypatch.setattr(deliverable, "_app_installed_macos", lambda app: app == "Safari")
    res_fb = deliverable.open_deliverable(str(svg_file), kind="file", viewer="auto")
    assert res_fb["opened_with"] == "browser" and res_fb["opened"] is True
    assert cmds[0] == ["/usr/bin/open", "-a", "Safari", str(svg_file.resolve())]

    # `resume` reopens an existing review natively and binds to calling T3 thread
    rid = "e" * 32
    with server.db(True) as con:
        server.save(
            con,
            {
                "id": rid,
                "name": "report.html",
                "version": 2,
                "versions": [
                    {"version": 1, "name": "report.html", "pages": 1, "changes": []},
                    {"version": 2, "name": "report.html", "pages": 1, "changes": []},
                ],
                "comments": [{"id": 1, "page": 1, "text": "已有意见", "status": "open"}],
                "status": "draft",
                "managed": True,
                "deliverable": {"kind": "file", "name": "report.html", "version": 2, "path": str(html_file)},
            },
        )
    monkeypatch.setattr(
        t3,
        "inspect_thread",
        lambda tid: {"threadId": tid, "title": "Paper Experiments", "pendingRequestCount": 0},
    )
    monkeypatch.setenv("T3CODE_THREAD_ID", "resume-t3-thread")
    monkeypatch.setattr(deliverable, "post_native_notification", lambda *a, **k: True)
    monkeypatch.setattr(cli, "ensure_server", lambda *a, **k: None)
    monkeypatch.setattr(cli, "API", "/api/reviews")
    from fastapi.testclient import TestClient

    from agentreview import access

    tc = TestClient(server.app, headers=access.headers())
    monkeypatch.setattr(cli.access, "client", lambda _port, **_kw: tc)
    # Previously saved manual mode must NOT hijack resume!
    agents.configure("manual")
    out = cli.resume_review(rid, viewer="auto")
    assert out["id"] == rid
    assert out["viewer_mode"] == "native"
    active = deliverable.get_active_review()
    assert active and active["review_id"] == rid
    assert active["target"] == "resume-t3-thread"
    assert active["agent_label"].startswith("T3 · Paper Experiments")


def test_fifty_page_pdf_hint_page_visual_grounding_fast_path(isolated):
    """Realistic 50-page PDF: when Preview provides page 37 via window title,
    visual grounding must hit Page 37 directly without loading all 50 page blobs
    and complete quickly with accurate doc_box coordinates.
    """
    import time

    def make_blank(seed: int) -> bytes:
        im = Image.new("RGB", (500, 700), (248, 249, 251))
        d = ImageDraw.Draw(im)
        d.rectangle((40, 40 + (seed % 10) * 15, 460, 75 + (seed % 10) * 15), fill=(210, 214, 222))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def make_target_page() -> tuple[bytes, bytes]:
        im = Image.new("RGB", (500, 700), (250, 250, 252))
        d = ImageDraw.Draw(im)
        d.rectangle((70, 310, 430, 560), outline=(15, 23, 42), width=4)
        d.rectangle((100, 440, 155, 550), fill=(59, 130, 246))
        d.rectangle((190, 360, 255, 550), fill=(239, 68, 68))
        d.rectangle((295, 400, 385, 550), fill=(16, 185, 129))
        d.line((85, 330, 410, 520), fill=(245, 158, 11), width=5)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        crop_im = im.crop((66, 306, 434, 564))
        cbuf = io.BytesIO()
        crop_im.save(cbuf, "PNG")
        return buf.getvalue(), cbuf.getvalue()

    target_png, crop_png = make_target_page()
    rid = "f" * 32
    with server.db(True) as con:
        server.save(
            con,
            {
                "id": rid,
                "name": "thesis_50p.pdf",
                "version": 1,
                "versions": [{"version": 1, "name": "thesis_50p.pdf", "pages": 50, "changes": []}],
                "comments": [],
                "status": "draft",
                "managed": True,
                "deliverable": {"kind": "file", "name": "thesis_50p.pdf", "version": 1, "path": str(isolated / "thesis_50p.pdf")},
            },
        )
        blank_cache = [make_blank(i) for i in range(10)]
        for p in range(1, 51):
            blob = target_png if p == 37 else blank_cache[p % 10]
            con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, 1, p, blob))

    t0 = time.perf_counter()
    sent = desktop.send(
        {
            "target": "",
            "items": [
                {
                    "target": "",
                    "text": "第 37 页的柱状图颜色对比再强一点",
                    "application": "Preview",
                    "window": "thesis_50p.pdf (page 37 of 50)",
                    "native_page_text": "Page 37 of 50",
                    "bundle_id": "com.apple.Preview",
                    "screen_rect": [120, 180, 368, 258],
                    "png": base64.b64encode(crop_png).decode("ascii"),
                    "safe_baseline_png": base64.b64encode(crop_png).decode("ascii"),
                    "review_context": {"review_id": rid, "version": 1, "kind": "file", "name": "thesis_50p.pdf"},
                }
            ],
        },
        None,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert sent["id"] == rid
    with server.db() as con:
        rec = server.get(con, rid)
    c = rec["comments"][0]
    assert c["page"] == 37
    assert isinstance(c.get("doc_box"), list) and len(c["doc_box"]) == 4
    assert abs(c["doc_box"][0] - 66 / 500) < 0.08
    assert abs(c["doc_box"][1] - 306 / 700) < 0.08
    assert elapsed_ms < 2500.0, f"50-page hint-page grounding took too long: {elapsed_ms:.1f}ms"


def test_gui_vs_tui_discovery_t3_dedup_opencode_http_and_official_brands(isolated, monkeypatch):
    """End-to-end verification of:
    1) Codex SQLite distinguishes Codex Desktop GUI, VS Code IDE, and CLI TUI,
       and excludes T3-hosted threads + one-shot codex_exec runs.
    2) Claude Code JSONL distinguishes Desktop/IDE/CLI and excludes t3-code threads
       and internal .t3/caches dirs.
    3) OpenCode dual-channel discovery (local HTTP GUI + SQLite history) and direct
       HTTP `/session/{id}/prompt_async` delivery without spawning a terminal.
    4) All official bundled 128px Retina brand logos exist and load cleanly.
    """
    import json
    import sqlite3
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from agentreview import agents, client, discovery

    proj = isolated / "myproj"
    proj.mkdir()

    # 1. Codex SQLite with mixed GUI / IDE / TUI / T3 / exec rows
    codex_dir = isolated / "codex_home"
    codex_dir.mkdir()
    cdb = codex_dir / "state_5.sqlite"
    con = sqlite3.connect(cdb)
    con.execute(
        "CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, updated_at INTEGER, "
        "git_branch TEXT, archived INTEGER, agent_role TEXT, originator TEXT, source TEXT)"
    )
    rows = [
        ("11111111-1111-4111-8111-111111111111", str(proj), "Desktop Design", 1700000300, "main", 0, None, "Codex Desktop", "vscode"),
        ("22222222-2222-4222-8222-222222222222", str(proj), "VSCode Fix", 1700000200, "feat", 0, None, "", "vscode"),
        ("33333333-3333-4333-8333-333333333333", str(proj), "Terminal TUI", 1700000100, "dev", 0, None, "codex-tui", "cli"),
        ("44444444-4444-4444-8444-444444444444", str(proj), "T3 Hosted Thread", 1700000400, "main", 0, None, "T3 Code", "vscode"),
        ("55555555-5555-4555-8555-555555555555", str(proj), "One-shot Exec", 1700000500, "main", 0, None, "codex_exec", "exec"),
    ]
    con.executemany("INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()

    monkeypatch.setenv("CODEX_HOME", str(codex_dir))
    codex_res = discovery.recent("codex", include_meta=True)
    by_id = {r["id"]: r for r in codex_res}
    assert "44444444-4444-4444-8444-444444444444" not in by_id  # T3 thread deduplicated!
    assert "55555555-5555-4555-8555-555555555555" not in by_id  # Headless exec filtered!
    assert by_id["11111111-1111-4111-8111-111111111111"]["surface"] == "gui_desktop"
    assert by_id["11111111-1111-4111-8111-111111111111"]["surface_label"] == "Codex Desktop"
    assert by_id["22222222-2222-4222-8222-222222222222"]["surface"] == "gui_ide"
    assert by_id["22222222-2222-4222-8222-222222222222"]["surface_label"] == "VS Code"
    assert by_id["33333333-3333-4333-8333-333333333333"]["surface"] == "tui_history"

    # 2. Claude Code JSONL with t3-code, desktop, ide, cli, and .t3/caches
    claude_dir = isolated / "claude_cfg"
    pdir = claude_dir / "projects" / "-proj"
    pdir.mkdir(parents=True)
    cache_cwd = isolated / ".t3" / "caches" / "claude-title"
    cache_cwd.mkdir(parents=True)

    def write_claude(uid: str, cwd: str, ep: str, title: str):
        (pdir / f"{uid}.jsonl").write_text(
            json.dumps({"cwd": cwd, "entrypoint": ep, "customTitle": title}) + "\n",
            encoding="utf-8",
        )

    write_claude("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", str(proj), "t3-code", "T3 Hosted Claude")
    write_claude("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", str(proj), "claude-desktop", "Desktop Claude")
    write_claude("cccccccc-cccc-4ccc-8ccc-cccccccccccc", str(proj), "claude-vscode", "VSCode Claude")
    write_claude("dddddddd-dddd-4ddd-8ddd-dddddddddddd", str(proj), "cli", "CLI Claude")
    write_claude("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", str(cache_cwd), "cli", "Title Cache")

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
    claude_res = discovery.recent("claude", include_meta=True)
    c_by_id = {r["id"]: r for r in claude_res}
    assert "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" not in c_by_id
    assert "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee" not in c_by_id
    assert c_by_id["bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"]["surface"] == "gui_desktop"
    assert c_by_id["cccccccc-cccc-4ccc-8ccc-cccccccccccc"]["surface"] == "gui_ide"
    assert c_by_id["dddddddd-dddd-4ddd-8ddd-dddddddddddd"]["surface"] == "tui_history"

    # 3. OpenCode local SQLite + live local HTTP GUI server discovery & direct delivery
    oc_dir = isolated / "opencode_data"
    oc_dir.mkdir()
    odb = oc_dir / "opencode.db"
    ocon = sqlite3.connect(odb)
    ocon.execute("CREATE TABLE session (id TEXT, directory TEXT, title TEXT, time_updated INTEGER)")
    ocon.execute("INSERT INTO session VALUES(?,?,?,?)", ("ses_hist_1", str(proj), "Old OpenCode Chat", 1700000100000))
    ocon.commit()
    ocon.close()
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(oc_dir))

    received_prompts: list[tuple[str, dict]] = []

    class FakeOpenCodeHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/session":
                body = json.dumps(
                    [{"id": "ses_gui_live", "directory": str(proj), "title": "Live OpenCode GUI", "time": {"updated": 1700000900000}}]
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode() or "{}")
            received_prompts.append((self.path, body))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenCodeHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        monkeypatch.setenv("OPENCODE_SERVER_URL", base_url)
        monkeypatch.setattr(agents, "installed", lambda _name: None)  # Works even with GUI only (no CLI)!
        oc_sessions = client.request({"client": "sessions", "agent": "opencode", "force": True})["sessions"]
        assert oc_sessions[0]["id"] == "ses_gui_live"
        assert oc_sessions[0]["surface"] == "gui_http"
        assert oc_sessions[0]["delivery_mode"] == "http_api"
        assert any(s["id"] == "ses_hist_1" and s["surface"] == "tui_history" for s in oc_sessions)

        bound = client.request(
            {
                "client": "bind",
                "agent": "opencode",
                "folder": str(proj),
                "session": "ses_gui_live",
                "surface": "gui_http",
                "surface_label": "OpenCode GUI",
                "server_url": base_url,
            }
        )
        assert bound["target"]
        cfg = json.loads(bound["target"])
        assert cfg["surface"] == "gui_http" and cfg["server_url"] == base_url
        assert agents.launch_terminal(cfg, "Fix chart padding") == "queued"
        assert len(received_prompts) == 1
        assert received_prompts[0][0] == "/session/ses_gui_live/prompt_async"
        assert received_prompts[0][1]["parts"][0]["text"] == "Fix chart padding"
    finally:
        httpd.shutdown()
        httpd.server_close()

    # After GUI server stops, bound gui_http session must fail cleanly (never spawn rogue Terminal!)
    with pytest.raises(ValueError, match="OpenCode GUI"):
        agents.launch_terminal(cfg, "Second note")

    # 4. All official bundled 128px Retina brand logos exist and load as valid RGBA PNGs
    brands_dir = Path(desktop.__file__).with_name("brands")
    for key in ("t3", "codex", "claude", "opencode", "agy", "gemini", "pi", "cursor", "zed"):
        p = brands_dir / f"{key}.png"
        assert p.is_file(), f"Missing official brand logo: {p}"
        with Image.open(p) as im:
            assert im.size == (128, 128) and im.mode == "RGBA"


def test_t3_discovers_all_registered_projects_not_just_home(isolated, monkeypatch):
    """Newly created T3 projects (e.g. ~/agentreview, ~/GAL-Autonomy) must appear in
    AgentReview's T3 Code session list even when the app/server runs with cwd=$HOME.
    """
    import json
    import sqlite3

    from agentreview import discovery, t3

    proj_a = isolated / "agentreview"
    proj_b = isolated / "GAL-Autonomy"
    proj_a.mkdir()
    proj_b.mkdir()
    t3_home = isolated / "t3home"
    (t3_home / "userdata").mkdir(parents=True)
    db = t3_home / "userdata" / "statev2.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE projection_projects (project_id TEXT, title TEXT, workspace_root TEXT, "
        "updated_at TEXT, deleted_at TEXT, archived_at TEXT)"
    )
    con.execute(
        "CREATE TABLE orchestration_v2_projection_threads (thread_id TEXT, project_id TEXT, "
        "updated_at TEXT, deleted_at TEXT, archived_at TEXT)"
    )
    con.execute(
        "INSERT INTO projection_projects VALUES('p-ar','agentreview',?,'2026-12-23T06:30:00Z',NULL,NULL)",
        (str(proj_a),),
    )
    con.execute(
        "INSERT INTO projection_projects VALUES('p-gal','GAL-Autonomy',?,'2026-12-23T03:00:00Z',NULL,NULL)",
        (str(proj_b),),
    )
    con.execute(
        "INSERT INTO orchestration_v2_projection_threads VALUES('t-ar','p-ar','2026-12-23T06:34:00Z',NULL,NULL)"
    )
    con.execute(
        "INSERT INTO orchestration_v2_projection_threads VALUES('t-gal','p-gal','2026-12-23T03:26:00Z',NULL,NULL)"
    )
    con.commit()
    con.close()

    monkeypatch.setenv("T3CODE_HOME", str(t3_home))

    def fake_t3_cmd(*args, **_kw):
        proj_arg = args[args.index("--project") + 1]
        if proj_arg == str(proj_a.resolve()):
            return json.dumps(
                [
                    {
                        "threadId": "t-ar",
                        "title": "应用优化机会全面评估",
                        "providerInstanceId": "antigravity_vllbc",
                        "updatedAt": "2026-12-23T06:34:00Z",
                    }
                ]
            )
        if proj_arg == str(proj_b.resolve()):
            return json.dumps(
                [
                    {
                        "threadId": "t-gal",
                        "title": "ACL 2027 论文大纲、图表与实验规划",
                        "providerInstanceId": "codex",
                        "updatedAt": "2026-12-23T03:26:00Z",
                    }
                ]
            )
        return "[]"

    monkeypatch.setattr(t3, "command", fake_t3_cmd)
    rows = discovery.t3_sessions(history=True)
    ids = [r["id"] for r in rows]
    assert ids[:2] == ["t-ar", "t-gal"]
    assert rows[0]["project"] == str(proj_a.resolve())
    assert rows[1]["project"] == str(proj_b.resolve())


def test_agy_live_tui_detection_excludes_acp_and_mcp_helpers():
    """Interactive `agy` TUI must match while headless `agy acp` and `agy-fast` MCP must NOT."""
    from agentreview import terminal_bridge

    assert terminal_bridge._match_agent_argv("agy", ["agy"]) is True
    assert terminal_bridge._match_agent_argv("agy", ["/Users/me/.local/bin/agy"]) is True
    assert terminal_bridge._match_agent_argv("agy", ["agy", "acp", "--gemini-dir", "/tmp"]) is False
    assert terminal_bridge._match_agent_argv("agy", ["agy", "conversations", "list"]) is False
    assert (
        terminal_bridge._match_agent_argv(
            "agy", ["node", "/Users/me/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs"]
        )
        is False
    )


def test_plan_a_unified_t3_visibility_across_codex_claude_and_agy(isolated, monkeypatch):
    """Plan A: Codex, Claude Code, and Antigravity tabs all show their T3-hosted threads
    (tagged source='t3', surface='gui_t3' so clicking them routes cleanly via T3 IPC)
    alongside standalone CLI/Desktop sessions, with zero duplicates and shared T3 cache.
    """
    from agentreview import client, discovery

    monkeypatch.setenv("AGENTREVIEW_T3", "mock-t3")
    monkeypatch.setenv("AGENTREVIEW_NO_LIVE_TERMINAL", "1")
    client.invalidate_caches(sessions=True)
    t3_calls = 0

    def fake_t3_sessions(folder=None, *, history=False):
        nonlocal t3_calls
        t3_calls += 1
        return [
            {
                "id": "t3-codex-1",
                "title": "T3 Codex Task",
                "project": str(isolated),
                "source": "t3",
                "provider": "codex",
                "surface": "gui_t3",
                "surface_label": "T3 GUI",
                "delivery_mode": "t3_ipc",
                "updated_at": 300.0,
            },
            {
                "id": "t3-claude-1",
                "title": "T3 Claude Task",
                "project": str(isolated),
                "source": "t3",
                "provider": "claudeAgent",
                "surface": "gui_t3",
                "surface_label": "T3 GUI",
                "delivery_mode": "t3_ipc",
                "updated_at": 250.0,
            },
            {
                "id": "t3-agy-1",
                "title": "T3 Agy Task",
                "project": str(isolated),
                "source": "t3",
                "provider": "antigravity_vllbc",
                "surface": "gui_t3",
                "surface_label": "T3 GUI",
                "delivery_mode": "t3_ipc",
                "updated_at": 200.0,
            },
        ]

    monkeypatch.setattr(discovery, "t3_sessions", fake_t3_sessions)
    monkeypatch.setattr(
        discovery,
        "recent",
        lambda agent, folder=None, include_meta=False: [
            {
                "id": f"local-{agent}",
                "title": f"Local {agent}",
                "project": str(isolated),
                "surface": "tui_history",
                "surface_label": "CLI 历史",
                "updated_at": 100.0,
            }
        ],
    )

    codex_rows = client.request({"client": "sessions", "agent": "codex"})["sessions"]
    claude_rows = client.request({"client": "sessions", "agent": "claude"})["sessions"]
    agy_rows = client.request({"client": "sessions", "agent": "agy"})["sessions"]

    assert [r["id"] for r in codex_rows] == ["t3-codex-1", "local-codex"]
    assert codex_rows[0]["source"] == "t3" and codex_rows[0]["surface"] == "gui_t3"
    assert [r["id"] for r in claude_rows] == ["t3-claude-1", "local-claude"]
    assert claude_rows[0]["source"] == "t3" and claude_rows[0]["surface"] == "gui_t3"
    assert [r["id"] for r in agy_rows] == ["t3-agy-1", "local-agy"]
    assert agy_rows[0]["source"] == "t3" and agy_rows[0]["surface"] == "gui_t3"
    # T3 cache is shared across all 3 brand tabs -> t3_sessions called only ONCE!
    assert t3_calls == 1
    # Data-driven routing & host badge metadata populated universally
    assert codex_rows[0]["route_agent"] == "t3"
    assert codex_rows[0]["host_badge"] == "T3 · codex"
    assert codex_rows[1]["route_agent"] == "codex"
    assert agy_rows[0]["route_agent"] == "t3"
    assert not agy_rows[0].get("needs_project_pick")
    assert agy_rows[1]["route_agent"] == "agy"
    assert agy_rows[1]["needs_project_pick"] is True


def test_non_t3_environment_zero_coupling_and_data_driven_capabilities(isolated, monkeypatch):
    """When T3 Code is not installed (AGENTREVIEW_NO_T3=1), AgentReview must stay
    completely decoupled: 0 T3 discovery calls, no T3 entry in catalog, neutral auto
    mode copy, and declarative UI capabilities on every agent row.
    """
    from agentreview import agents, client, discovery, providers

    monkeypatch.setenv("AGENTREVIEW_NO_T3", "1")
    monkeypatch.setenv("AGENTREVIEW_NO_LIVE_TERMINAL", "1")
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    monkeypatch.delenv("AGENTREVIEW_T3", raising=False)
    client.invalidate_caches(sessions=True)

    assert providers.t3_available() is False
    assert providers.detect_host_caller() is None
    assert "T3" not in agents.LABELS["auto"]

    def fail_if_called(*_a, **_kw):
        raise AssertionError("t3_sessions must NEVER be called when T3 is unavailable")

    monkeypatch.setattr(discovery, "t3_sessions", fail_if_called)
    monkeypatch.setattr(
        discovery,
        "recent",
        lambda agent, folder=None, include_meta=False: [
            {
                "id": f"standalone-{agent}",
                "title": f"Standalone {agent}",
                "project": str(isolated),
                "surface": "tui_history",
                "surface_label": "CLI 历史",
                "updated_at": 120.0,
            }
        ],
    )

    cat = client.request({"client": "catalog"})
    ids = [a["id"] for a in cat["agents"]]
    assert "t3" not in ids
    assert "manual" in ids
    for row in cat["agents"]:
        assert "supports_new_chat" in row
        assert "supports_session_input" in row
        assert "supports_mcp" in row
        assert "supports_live_tui" in row

    for ag in ("codex", "claude", "agy"):
        rows = client.request({"client": "sessions", "agent": ag})["sessions"]
        assert [r["id"] for r in rows] == [f"standalone-{ag}"]
        assert rows[0]["route_agent"] == ag
        assert "host_badge" not in rows[0]


def test_document_page_proof_does_not_trust_weak_boxes_or_bypass_masks(isolated):
    rid = "d" * 32
    before = _make_png()
    after = _make_png(accent=(10, 5, 60, 75))
    comments = []
    for index, extra in enumerate(({}, {"masks": [[0, 0, .2, .2]]}, {"minimal": True}, {})):
        comments.append({
            "id": str(index) * 32, "version": 1, "page": 3, "status": "review",
            "text": "Make the figure larger", "box": [0, 0, 1, 1],
            "desktop_capture": {"document_match": {"page": 3, "match_kind": "exact"}, **extra},
        })
    for c in comments[:3]:
        c["doc_box"] = [.6146, .2426, .1771, .0588]
    s = {"id": rid, "name": "paper.pdf", "version": 2, "versions": [{"pages": 9}] * 2,
         "deliverable": {"kind": "file"}, "comments": comments}
    with server.db(True) as con:
        for v, data in enumerate((before, after), 1):
            con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, v, 3, data))
        assert verify.auto_verify_document_revision(con, s)
        for c in (comments[0], comments[3]):
            assert Path(c["verification"]["before_path"]).read_bytes() == before
            assert Path(c["verification"]["after_path"]).read_bytes() == after
        assert not any(c.get("verification") for c in comments[1:3])
        a, b = (comments[n]["verification"] for n in (0, 3))
        assert a["report_id"] != b["report_id"]
        assert Path(a["after_path"]).samefile(b["after_path"])
        server.save(con, s)
    assert verify.pending_verification(review_id=rid)["auto_report"]["page"] == 3


def test_reordered_document_proof_and_manual_correction(isolated):
    import json

    rid, cid = "b"*32, "e"*32
    comment = {"id":cid, "version":1, "page":1, "status":"review", "text":"Layout",
        "box":[0,0,1,1], "doc_box":[0,0,.2,.2], "desktop_capture":{"screen_rect":[0,0,10,10]}}
    s = {"id":rid, "name":"example.pdf", "version":2, "versions":[{"pages":2}]*2,
        "deliverable":{"kind":"file"}, "comments":[comment]}
    table="Cost breakdown for international distribution and delivery by geographic area"
    other="Description of the lab and experimental setup with unrelated material"
    with server.db(True) as con:
        for v, pages in [(1,[table,other]),(2,[other,"A "+table])]:
            for page, text in enumerate(pages,1):
                con.execute("INSERT INTO structures VALUES(?,?,?,?)",(rid,v,page,json.dumps([{"text":"Company Report 2025"},{"text":text}])))
                con.execute("INSERT INTO images VALUES(?,?,?,?)",(rid,v,page,_make_png(accent=(1,2,30*page,40))))
        assert verify.auto_verify_document_revision(con,s)
        server.save(con,s)
    report=comment["verification"]
    assert report["after_page"]==2 and report["page_match"]=="content"
    assert Path(report["after_path"]).read_bytes()==_make_png(accent=(1,2,60,40))
    changed=verify.select_document_page(rid,cid,report["report_id"],1)
    assert changed["page_match"]=="manual" and changed["after_page"]==1
    assert Path(changed["after_path"]).read_bytes()==_make_png(accent=(1,2,30,40))
    with pytest.raises(ValueError):
        verify.accept_verification(rid,cid,expected=report["report_id"])
    with pytest.raises(ValueError):
        verify.accept_verification(rid,cid,version=1)
    corrected=verify.select_document_page(rid,cid,changed["report_id"],1,before=2)
    assert corrected["page"]==2
    assert Path(corrected["before_path"]).read_bytes()==_make_png(accent=(1,2,60,40))
    assert verify.accept_verification(rid,cid,expected=corrected["report_id"])["ok"]

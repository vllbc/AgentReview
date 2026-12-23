"""Comprehensive tests for v0.6 technical moats & multimodal token-saving engines."""

from __future__ import annotations

import base64
import io
import time

from PIL import Image, ImageDraw

from agentreview import (
    client,
    desktop,
    live,
    locate,
    server,
    verify,
    vision_opt,
)


def _png_bytes(size: tuple[int, int] = (200, 120), color=(240, 244, 248), rect=None) -> bytes:
    im = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(im)
    draw.rectangle((12, 12, size[0] - 12, size[1] - 12), outline=(40, 60, 90), width=3)
    if rect:
        draw.rectangle(rect, fill=(239, 68, 68))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_locate_source_multi_signal_and_speed(tmp_path):
    """Pixel-to-Source locator resolves exact file:line with route boost and test penalty."""
    (tmp_path / "src" / "pages" / "billing").mkdir(parents=True)
    (tmp_path / "tests").mkdir(parents=True)

    target_file = tmp_path / "src" / "pages" / "billing" / "UpgradeCard.tsx"
    target_file.write_text(
        'export function UpgradeCard() {\n'
        '  return (\n'
        '    <section className="flex items-center p-4 billing-hero-panel">\n'
        '      <button id="upgrade-cta-btn" className="rounded-lg bg-blue-600">\n'
        '        立即升级专业版\n'
        '      </button>\n'
        '    </section>\n'
        '  );\n'
        '}\n',
        encoding="utf-8",
    )

    # A noisy test file referencing the same id should rank below the real UI component
    (tmp_path / "tests" / "UpgradeCard.test.tsx").write_text(
        'expect(screen.getById("upgrade-cta-btn")).toBeVisible();\n',
        encoding="utf-8",
    )

    t0 = time.perf_counter()
    results = locate.locate_source(
        str(tmp_path),
        url="http://localhost:3000/billing/plans?tab=annual",
        element={
            "role": "AXButton",
            "title": "立即升级专业版",
            "dom_id": "upgrade-cta-btn",
            "dom_classes": ["flex", "items-center", "p-4", "billing-hero-panel"],
        },
        ocr_text="立即升级专业版",
        limit=3,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert results, "Expected at least one source candidate"
    top = results[0]
    assert top["path"] == "src/pages/billing/UpgradeCard.tsx"
    assert top["line"] == 4
    assert top["confidence"] >= 0.85
    assert "upgrade-cta-btn" in top["snippet"]
    assert any("billing" in r for r in top["reasons"])
    assert elapsed_ms < 500.0  # typically <25ms on rg


def test_locate_source_pure_python_fallback(monkeypatch, tmp_path):
    """Works reliably even when ripgrep (rg) is not installed."""
    monkeypatch.setattr(locate.shutil, "which", lambda _: None)
    ui = tmp_path / "app" / "HeaderBar.vue"
    ui.parent.mkdir(parents=True)
    ui.write_text(
        '<template>\n  <header id="workspace-top-nav">工作区总览</header>\n</template>\n',
        encoding="utf-8",
    )
    res = locate.locate_source(
        str(tmp_path),
        element={"dom_id": "workspace-top-nav", "title": "工作区总览"},
    )
    assert len(res) == 1
    assert res[0]["path"] == "app/HeaderBar.vue"
    assert res[0]["line"] == 2


def test_vision_token_optimizer_28px_alignment_and_modes(monkeypatch, tmp_path):
    """Verify Claude 28px patch alignment, OpenAI tile formula, and >55% Retina token savings."""
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))

    # Retina 1800x1200 capture
    raw = _png_bytes((1800, 1200))
    orig_est = vision_opt.estimate_vision_tokens(1800, 1200)
    assert orig_est["claude"] == 2128  # 1568x1045 -> ceil(1568/28)*ceil(1045/28) = 56*38 = 2128
    assert orig_est["openai"] == 85 + 170 * 6  # 1152x768 -> 3x2 tiles = 1105

    bal_bytes, bal_meta = vision_opt.optimize_image_for_ai(raw, mode="balanced")
    assert bal_meta["ai_size"][0] <= 1008
    assert bal_meta["ai_size"][0] % 28 == 0
    assert bal_meta["ai_size"][1] % 28 == 0
    assert bal_meta["tokens_after"] <= 900
    assert bal_meta["tokens_saved"] >= 1200  # >55% Claude token reduction
    assert bal_bytes.startswith(b"\x89PNG")

    eco_bytes, eco_meta = vision_opt.optimize_image_for_ai(raw, mode="eco")
    assert eco_meta["ai_size"][0] <= 756
    assert eco_meta["ai_size"][0] % 28 == 0
    assert eco_meta["tokens_after"] <= 520
    assert eco_meta["tokens_saved"] >= 1550  # >72% Claude token reduction
    assert eco_bytes.startswith(b"\x89PNG")

    _, orig_meta = vision_opt.optimize_image_for_ai(raw, mode="original")
    assert orig_meta["ai_size"] == [1800, 1200]
    assert orig_meta["tokens_saved"] == 0

    # Persistence via client RPC
    res = client.request({"client": "set_vision_mode", "mode": "eco"})
    assert res["vision_mode"] == "eco"
    assert vision_opt.vision_mode() == "eco"
    vision_opt.record_token_savings(vision_saved=1264, locator_saved=1800, keyframe_saved=900)
    stats = vision_opt.token_savings_stats()
    assert stats["tokens_saved_total"] == 3964
    assert stats["tokens_saved_formatted"] == "4.0K"
    assert stats["vision_saved"] == 1264
    assert stats["locator_saved"] == 1800
    assert stats["keyframe_saved"] == 900


def test_keyframe_deduplication_drops_redundant_frames():
    """Visually identical recording frames are collapsed to save vision tokens."""
    f1 = _png_bytes((1280, 720), color=(240, 240, 240))
    f2 = _png_bytes((1280, 720), color=(241, 241, 241))  # virtually identical
    f3 = _png_bytes((1280, 720), color=(240, 240, 240), rect=(120, 120, 900, 600))  # real UI change
    f4 = _png_bytes((1280, 720), color=(240, 240, 240), rect=(120, 120, 900, 600))  # duplicate of f3

    kept, stats = vision_opt.dedup_keyframes([f1, f2, f3, f4])
    assert len(kept) == 2
    assert stats["total"] == 4
    assert stats["kept"] == 2
    assert stats["dropped"] == 2
    assert stats["tokens_saved"] > 2000


def test_desktop_send_locator_compact_feedback_and_verify_loop(monkeypatch, tmp_path):
    """End-to-end test: desktop.send -> compact feedback -> live.complete -> Before/After verify -> reject & accept."""
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))

    # Create a mini project directory to exercise auto-locate during desktop.send
    proj = tmp_path / "repo"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "Toolbar.tsx").write_text(
        'export const Toolbar = () => <button id="export-report-btn">导出报告</button>;\n',
        encoding="utf-8",
    )

    before_png = _png_bytes((1400, 900), color=(245, 247, 250))
    sent = desktop.send(
        {
            "items": [
                {
                    "png": base64.b64encode(before_png).decode("ascii"),
                    "text": "把导出报告按钮改成圆角 10px",
                    "application": "Brave Browser",
                    "url": "http://localhost:5173/reports",
                    "screen_rect": [100, 120, 700, 450],
                    "element": {
                        "role": "AXButton",
                        "title": "导出报告",
                        "dom_id": "export-report-btn",
                    },
                }
            ],
            "folder": str(proj),
        },
        None,
    )
    rid = sent["id"]
    batch = sent["batch"]
    assert sent["tokens_saved"] > 0

    # Verify markdown includes resolved file:line & snippet
    md = sent["markdown"]
    assert "src/Toolbar.tsx:1" in md
    assert "export-report-btn" in md

    # Verify compact desktop feedback JSON omits redundant bloat keys & includes source_candidates
    fb = server.feedback(rid)
    c0 = fb["comments"][0]
    assert "original_page" not in c0
    assert "current_crop" not in c0
    assert "replies" not in c0
    assert c0["source_candidates"][0]["path"] == "src/Toolbar.tsx"
    assert c0["source_candidates"][0]["line"] == 1

    # Complete desktop batch -> pending_verification should immediately surface it
    assert verify.pending_verification() is None
    live.complete(rid, batch, kind="desktop")
    pending = client.request({"client": "pending_verify"})["pending"]
    assert pending is not None
    assert pending["id"] == rid
    assert pending["screen_rect"] == [100, 120, 700, 450]

    # 1) Verify with identical After image -> verdict == no_change
    rep_same = client.request(
        {
            "client": "verify_capture",
            "id": rid,
            "png": base64.b64encode(before_png).decode("ascii"),
        }
    )
    assert rep_same["verdict"] == "no_change"
    assert rep_same["changed_pct"] < 0.5
    assert rep_same["diff_path"].endswith("diff.png")

    # 2) Verify with modified After image -> verdict == changed
    after_png = _png_bytes((1400, 900), color=(245, 247, 250), rect=(200, 180, 620, 420))
    rep_changed = client.request(
        {
            "client": "verify_capture",
            "id": rid,
            "png": base64.b64encode(after_png).decode("ascii"),
        }
    )
    assert rep_changed["verdict"] == "changed"
    assert rep_changed["changed_pct"] > 5.0
    assert rep_changed["changed_box"] is not None

    # 3) Reject back to AI creates a follow-up review containing Diff image + failure reason
    rej = client.request(
        {
            "client": "reject_verify",
            "id": rid,
            "reason": "圆角还是不够明显，请改成 12px",
        }
    )
    assert rej["ok"] is True
    assert rej["id"] != rid
    with server.db() as con:
        rej_s = server.get(con, rej["id"])
        assert "视觉验收未通过" in rej_s["comments"][0]["text"]
        assert "圆角还是不够明显" in rej_s["comments"][0]["text"]

    # A stale dialog must never approve a superseded round.
    import pytest
    with pytest.raises(ValueError,match="打回"):
        client.request({"client":"accept_verify","id":rid})
    acc = client.request({"client": "accept_verify", "id": rej["id"]})
    assert acc["ok"] is True
    assert acc["status"] == "approved"
    assert verify.pending_verification() is None


def test_resolve_active_project_for_t3_and_document(monkeypatch, tmp_path):
    """T3 bindings and open documents auto-resolve project dir for Pixel-to-Source locator."""
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    repo = tmp_path / "demo_repo"
    (repo / ".git").mkdir(parents=True)
    doc = repo / "src" / "App.tsx"
    doc.parent.mkdir(parents=True)
    doc.write_text('export const App = () => <div id="hero-banner">Hello</div>;\n', encoding="utf-8")

    # 1) Document fallback walks up to .git root even when unbound
    assert client.resolve_active_project(document=str(doc)) == str(repo.resolve())

    # 2) T3 thread binding auto-resolves project from cached T3 session metadata
    home_key = str(tmp_path.resolve())
    client._SESSIONS_CACHE[(home_key, "t3", "")] = (
        time.monotonic(),
        [{"id": "t3-xyz", "project": str(repo)}],
    )
    monkeypatch.setattr(client.discovery.t3, "inspect_thread", lambda tid: {"threadId": tid})
    client.request({"client": "bind", "agent": "t3", "session": "t3-xyz"})
    loc = client.request(
        {
            "client": "locate",
            "element": {"dom_id": "hero-banner"},
        }
    )
    assert loc["project"] == str(repo.resolve())
    assert loc["candidates"][0]["path"] == "src/App.tsx"


def test_terminal_bridge_all_six_mainstream_terminals(monkeypatch, tmp_path):
    """Uniform two-stage TUI delivery works across tmux, Ghostty, WezTerm, Kitty, iTerm2 & Terminal.app."""
    from agentreview import terminal_bridge

    proj = tmp_path / "myproj"
    other = tmp_path / "other"
    proj.mkdir()
    other.mkdir()

    # Strict cmdline matching rejects false positives like `grep claude` or `tail -f claude.log`
    assert terminal_bridge._match_agent_cmdline("claude", "claude --resume abc")
    assert terminal_bridge._match_agent_cmdline("claude", "/opt/homebrew/bin/node /Users/me/.local/bin/claude")
    assert terminal_bridge._match_agent_cmdline("codex", "/opt/homebrew/bin/codex")
    assert not terminal_bridge._match_agent_cmdline("claude", "grep claude README.md")
    assert not terminal_bridge._match_agent_cmdline("claude", "tail -f /tmp/claude.log")

    monkeypatch.delenv("AGENTREVIEW_NO_LIVE_TERMINAL", raising=False)
    monkeypatch.setattr(terminal_bridge, "TUI_SUBMIT_DELAY_SEC", 0.0)
    host = "tmux"
    monkeypatch.setattr(
        terminal_bridge,
        "_running_agent_ttys",
        lambda agent, p, session_id=None: [{"pid": 4242, "started": 10203, "host":host, "tty": "/dev/ttys009", "cwd": str(proj)}]
        if agent in ("claude", "codex") and terminal_bridge._same_project(str(proj), p)
        else [],
    )

    # Unrelated project must NEVER inject
    assert terminal_bridge.deliver_live_terminal("claude", str(other), "hi") is None

    # 1) tmux
    sent: list[tuple[list[str], str | None]] = []
    monkeypatch.setattr(terminal_bridge.shutil, "which", lambda n: "/usr/bin/tmux" if n == "tmux" else None)
    monkeypatch.setattr(terminal_bridge, "_is_macos_app_running", lambda _: False)
    monkeypatch.setattr(
        terminal_bridge,
        "_exec_cmd",
        lambda cmd, timeout=2.5, stdin_text=None: (
            sent.append((cmd, stdin_text)) or (0, "%7\t/dev/ttys009\t0\n")
            if "list-panes" in cmd
            else (sent.append((cmd, stdin_text)) or (0, ""))
        ),
    )
    assert terminal_bridge.deliver_live_terminal("claude", str(proj), "fix button") == "tmux"
    assert any("-l" in c and "fix button" in c for c, _ in sent)
    assert any("Enter" in c for c, _ in sent)

    # 2) Ghostty 1.3+/1.4+ (native AppleScript input text + send key "enter")
    host = "Ghostty"
    sent.clear()
    monkeypatch.setattr(terminal_bridge.shutil, "which", lambda _: None)
    monkeypatch.setattr(terminal_bridge.sys, "platform", "darwin")
    monkeypatch.setattr(terminal_bridge, "_is_macos_app_running", lambda app: app == "ghostty")
    monkeypatch.setattr(
        terminal_bridge,
        "_exec_cmd",
        lambda cmd, timeout=2.5, stdin_text=None: sent.append((cmd, stdin_text)) or (0, "SENT\n"),
    )
    assert terminal_bridge.deliver_live_terminal("codex", str(proj), "fix padding") == "ghostty"
    assert any('send key "enter"' in " ".join(c) and "fix padding" in c for c, _ in sent)

    # 3) WezTerm (bracketed paste via stdin + discrete CR --no-paste)
    host = "WezTerm"
    sent.clear()
    monkeypatch.setattr(terminal_bridge, "_is_macos_app_running", lambda _: False)
    monkeypatch.setattr(terminal_bridge.shutil, "which", lambda n: "/usr/bin/wezterm" if n == "wezterm" else None)
    monkeypatch.setattr(
        terminal_bridge,
        "_exec_cmd",
        lambda cmd, timeout=2.5, stdin_text=None: (
            sent.append((cmd, stdin_text))
            or (0, '[{"pane_id": 12, "tty_name": "/dev/ttys009"}]')
            if "list" in cmd
            else (sent.append((cmd, stdin_text)) or (0, ""))
        ),
    )
    assert terminal_bridge.deliver_live_terminal("claude", str(proj), "adjust color") == "wezterm"
    assert any(st == "adjust color" and "--pane-id" in c for c, st in sent)
    assert any(st == "\r" and "--no-paste" in c for c, st in sent)

    # 4) Kitty (two-stage send-text + discrete CR)
    host = "Kitty"
    sent.clear()
    monkeypatch.setattr(terminal_bridge.shutil, "which", lambda n: "/usr/bin/kitty" if n == "kitty" else None)
    monkeypatch.setattr(
        terminal_bridge,
        "_exec_cmd",
        lambda cmd, timeout=2.5, stdin_text=None: (
            sent.append((cmd, stdin_text))
            or (0, '[{"tabs":[{"windows":[{"id":9,"foreground_processes":[{"pid":4242}]}]}]}]')
            if "ls" in cmd
            else (sent.append((cmd, stdin_text)) or (0, ""))
        ),
    )
    assert terminal_bridge.deliver_live_terminal("claude", str(proj), "fix font") == "kitty"
    assert any("fix font" in c for c, _ in sent)
    assert any("\r" in c for c, _ in sent)

    # 5) iTerm2 (write text without newline + discrete CR)
    host = "iTerm2"
    sent.clear()
    monkeypatch.setattr(terminal_bridge.shutil, "which", lambda _: None)
    monkeypatch.setattr(terminal_bridge, "_is_macos_app_running", lambda app: app == "iTerm2")
    monkeypatch.setattr(
        terminal_bridge,
        "_exec_cmd",
        lambda cmd, timeout=2.5, stdin_text=None: sent.append((cmd, stdin_text)) or (0, "SENT\n"),
    )
    assert terminal_bridge.deliver_live_terminal("claude", str(proj), "fix alignment") == "iterm2"
    assert any("without newline" in " ".join(c) and "fix alignment" in c for c, _ in sent)

    # 6) Terminal.app (two-stage do script in tab)
    host = "Terminal"
    sent.clear()
    monkeypatch.setattr(terminal_bridge, "_is_macos_app_running", lambda app: app == "Terminal")
    assert terminal_bridge.deliver_live_terminal("codex", str(proj), "fix border") == "terminal"
    assert any('do script "" in t' in " ".join(c) and "fix border" in c for c, _ in sent)

    # 7) Preferred exact TTY binding (e.g. brand-new 0-message Claude tab `live-tty:/dev/ttys003`)
    from agentreview import agents

    cfg = {
        "agent": "claude",
        "binary": "/bin/sh",
        "project": str(proj),
        "session_id": "live-tty:/dev/ttys003",
    }
    assert agents.desktop_label(agents.resolve(cfg=cfg)) == "Claude Code · ttys003"
    # Fallback argv must never pass synthetic live-tty id to --resume
    argv = agents.build_cli_argv(cfg, "hello", {"session_id": "live-tty:/dev/ttys003", "turns": 0})
    assert "--resume" not in argv
    assert argv[-1] == "hello"


def test_round1_regressions_locate_verify_terminal_and_resend(monkeypatch, tmp_path):
    """Cover Round 1 dogfooding fixes: $HOME guard, clean verify baseline, strict TTY, resend."""
    import time
    from pathlib import Path

    from agentreview import (
        agents,
        client,
        desktop,
        locate,
        server,
        terminal_bridge,
        verify,
    )

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))

    # 1) locate_source rejects $HOME immediately (<50ms) and supports 2-char CJK + dedup
    t0 = time.monotonic()
    assert locate.locate_source(Path.home(), ocr_text="Checkout") == []
    assert (time.monotonic() - t0) < 0.2

    proj = tmp_path / "cjk_app"
    (proj / ".git").mkdir(parents=True)
    ui_file = proj / "src" / "Panel.tsx"
    ui_file.parent.mkdir(parents=True)
    ui_file.write_text(
        "export function Panel() {\n  return <div>批注 批注 批注 批注 批注 批注</div>;\n}\n",
        encoding="utf-8",
    )
    cands = locate.locate_source(proj, ocr_text="批注", document=str(ui_file))
    assert len(cands) == 1
    assert cands[0]["path"] == "src/Panel.tsx"
    assert cands[0]["line"] == 2

    # 2) Clean raw_png baseline prevents false diff on annotated crops; reject uses clean after.png
    clean_before = _png_bytes((600, 400), color=(245, 247, 250))
    annotated_before = _png_bytes((600, 400), color=(245, 247, 250), rect=(80, 80, 260, 200))
    sent_res = desktop.send(
        {
            "application": "Brave",
            "text": "调整按钮圆角",
            "screen_rect": [10, 20, 300, 200],
            "png": base64.b64encode(annotated_before).decode("ascii"),
            "raw_png": base64.b64encode(clean_before).decode("ascii"),
        },
        None,
    )
    rep_unchanged = verify.verify_desktop_capture(sent_res["id"], clean_before)
    assert rep_unchanged["verdict"] == "no_change"
    assert rep_unchanged["changed_pct"] < 0.2

    # Reject sends clean after.png (not green diff.png), so Round 2 comparison against same screen is no_change
    rej = verify.reject_verification(sent_res["id"], "还没变", None)
    assert rej["ok"] is True
    rep_round2 = verify.verify_desktop_capture(rej["id"], clean_before)
    assert rep_round2["verdict"] == "no_change"

    # 3) terminal_bridge strict preferred_tty & Node cli.js matching & non-Terminal IDE host
    assert terminal_bridge._match_agent_argv(
        "claude",
        ["node", "--max-old-space-size=4096", "/opt/pkg/@anthropic-ai/claude-code/cli.js"],
    )
    assert not terminal_bridge._match_agent_argv(
        "codex",
        ["node", "--max-old-space-size=4096", "/opt/pkg/@anthropic-ai/claude-code/cli.js"],
    )
    monkeypatch.setattr(
        terminal_bridge,
        "_running_agent_ttys",
        lambda agent, p, session_id=None: [
            {
                "pid": 999,
                "agent": "claude",
                "cwd": str(proj),
                "tty": "/dev/ttys009",
                "host": "Ghostty",
            }
        ],
    )
    # Requesting a closed preferred_tty (/dev/ttys001) must NEVER fall back to /dev/ttys009
    assert (
        terminal_bridge.deliver_live_terminal(
            "claude", str(proj), "hi", preferred_tty="/dev/ttys001"
        )
        is None
    )

    # build_cli_argv must never leak live-tty: into agy/gemini/pi flags
    for ag in ("agy", "gemini", "pi"):
        cfg = {
            "agent": ag,
            "binary": "/bin/sh",
            "project": str(proj),
            "session_id": "live-tty:/dev/ttys005",
        }
        argv = agents.build_cli_argv(cfg, "fix", {"session_id": "live-tty:/dev/ttys005", "turns": 0})
        assert not any("live-tty:" in a for a in argv)

    # 4) Reopening finished work for another receiver preserves the original approval.
    verify.accept_verification(rej["id"])
    monkeypatch.setattr(agents, "deliver_with_reason", lambda tid, s, b: ("sent", None))
    rs = client.request(
        {"client": "resend_history", "id": rej["id"], "target": "t3-thread-123"}
    )
    assert rs["ok"] is True
    with server.db() as con:
        previous=server.get(con,rej["id"])
        assert previous["status"]=="transferred"
        assert all(c["status"]=="accepted" for c in previous["comments"])
        st=server.get(con,rs["id"])
        assert rs["id"]!=rej["id"]
        assert st["status"] == "submitted"
        assert all(c["status"] == "submitted" for c in st["comments"])


def test_optional_extras_missing_guidance(monkeypatch):
    """Core desktop stays usable without [docs]/[web] extras, while PDF/HTML/web give clear hints."""
    import builtins

    import pytest

    from agentreview import live, render

    real_import = builtins.__import__

    def block_optional(name, *args, **kwargs):
        if name in ("pypdfium2", "playwright", "playwright.sync_api"):
            raise ImportError(f"blocked {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", block_optional)

    with pytest.raises(ValueError, match=r"agentreview install-extras docs"):
        render.render_document("sample.pdf", b"%PDF-1.4")

    with pytest.raises(ValueError, match=r"agentreview install-extras web"):
        render.render_document("page.html", b"<html><body>hi</body></html>")

    with pytest.raises(ValueError, match=r"agentreview install-extras web"):
        live.run("http://127.0.0.1:3000")


def test_install_extras_preserves_existing_extras_and_rpc(monkeypatch):
    """Installing one optional extra must union with already-installed extras in uv sync."""
    import importlib.util

    from agentreview import client
    from agentreview import install as installer

    seen_cmds: list[list[str]] = []
    installed_mods: set[str] = {"pypdfium2", "pptx"}

    orig_find_spec = importlib.util.find_spec

    def fake_find_spec(name, *args, **kwargs):
        if name in ("pypdfium2", "pptx", "playwright", "pytest"):
            return object() if name in installed_mods else None
        return orig_find_spec(name, *args, **kwargs)

    class _FakeProc:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        installed_mods.add("playwright")
        return _FakeProc()

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    monkeypatch.setattr(installer, "_find_uv_binary", lambda: "/usr/local/bin/uv")
    monkeypatch.setattr(installer.subprocess, "run", fake_run)

    # docs is already installed -> fast no-op
    res_docs = installer.install_extras("docs")
    assert res_docs["ok"] is True and res_docs["already_installed"] is True
    assert not seen_cmds

    # Installing web via RPC must union both --extra docs and --extra web so docs is never removed
    res_web = client.request({"client": "install_extras", "extra": "web"})
    assert res_web["ok"] is True and res_web["extras"]["docs"] is True and res_web["extras"]["web"] is True
    assert len(seen_cmds) == 1
    assert "--extra" in seen_cmds[0] and "docs" in seen_cmds[0] and "web" in seen_cmds[0]

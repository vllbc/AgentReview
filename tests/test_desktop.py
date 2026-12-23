import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image
from test_review import client, img  # noqa: F401

from agentreview import desktop, live, t3


@pytest.mark.parametrize("mode", ["local", "sent", "blocked", "uncertain"])
def test_desktop(client, monkeypatch, mode):  # noqa: F811
    calls = []

    def mock(*args, **kwargs):
        if args[1] == "show":
            return json.dumps(
                {
                    "thread": {
                        "threadId": "owner",
                        "pendingRequestCount": int(mode == "blocked"),
                    }
                }
            )
        calls.append(args)
        if mode == "uncertain":
            raise OSError
        return "{}"

    monkeypatch.setattr(t3, "command", mock)
    with pytest.raises(ValueError):
        desktop.send({"text": " "}, None)
    result = desktop.send(
        {
            "text": "private note",
            "application": "Preview",
            "document": "/tmp/private.pdf",
            "screen_rect": [-80, 30, 40, 50],
            "png": base64.b64encode(img()[1]).decode(),
        },
        None if mode == "local" else "owner",
    )
    assert result["delivery"] == mode
    assert len(calls) == int(mode in ("sent", "uncertain"))
    if calls:
        assert calls[0][2:4] == ("owner", result["message"])
    assert "private" not in result["message"]
    assert client.get("/api/reviews").json() == []
    rid = result["id"]
    url = "/api/reviews/" + rid
    data = client.get(url + "/feedback").json()
    assert data["desktop"] and not data["web"]
    c = data["comments"][0]
    assert c["text"] == "private note" and c["status"] == "submitted"
    assert c["matched_elements"][0]["document"] == "/tmp/private.pdf"
    assert Image.open(io.BytesIO(client.get(c["crop"]).content)).size == (400, 300)
    with pytest.raises(ValueError):
        live.complete(rid, data["batch"])
    with pytest.raises(ValueError):
        live.complete(rid, "old", "desktop")
    live.complete(rid, data["batch"], "desktop")
    assert client.get(url + "/feedback").json()["comments"][0]["status"] == "review"


def test_desktop_markdown_ocr_and_url_sanitization(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    res = desktop.send(
        {
            "text": "把标题加粗一点",
            "application": "Brave Browser",
            "url": "https://user:secret@localhost:3000/settings?token=abc#sec",
            "ocr_text": "Workspace Settings",
            "relative_box": [0.1, 0.2, 0.3, 0.08],
            "element": {
                "role": "AXButton",
                "title": "Save",
                "dom_id": "save-btn",
                "ancestor_path": ["区块#main", "表单"],
            },
            "png": base64.b64encode(img()[1]).decode(),
        },
        None,
    )
    assert "把标题加粗一点" not in res["message"]
    assert "review_desktop_done" in res["message"]
    md = res["markdown"]
    assert "# AgentReview 桌面批注" in md
    assert "把标题加粗一点" in md
    assert "https://localhost:3000/settings" in md
    assert "token=abc" not in md and "secret" not in md
    assert "区块#main > 表单" in md
    assert "Workspace Settings" in md
    assert "crop-1.png" in md
    fb = client.get(f"/api/reviews/{res['id']}/feedback").json()
    m = fb["comments"][0]["matched_elements"][0]
    assert m["url"] == "https://localhost:3000/settings"
    assert m["element"]["ancestor_path"] == ["区块#main", "表单"]
    assert m["ocr_text"] == "Workspace Settings"


def test_desktop_recording_fallback_and_cleanup(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    fake_mov = tmp_path / "clip.mov"
    fake_mov.write_bytes(b"\x00\x00\x00\x14ftypqt  " + b"0" * 2048)
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    res = desktop.send(
        {
            "video_path": str(fake_mov),
            "duration_ms": 3500,
            "application": "Brave Browser",
            "text": "hover 卡顿",
        },
        None,
    )
    assert res["count"] == 1
    assert fake_mov.exists()  # imported originals belong to the caller
    fb = client.get(f"/api/reviews/{res['id']}/feedback").json()
    rec = fb["recordings"][0]
    assert rec["file_path"].endswith(".mov")
    assert Path(rec["file_path"]).is_file()
    assert ".mov" in res["markdown"]


def test_delete_recording_removes_disk_files(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    doc = client.post("/api/reviews", files={"file": img()}).raise_for_status().json()
    rid = doc["id"]
    rec_res = client.post(
        f"/api/reviews/{rid}/recordings",
        files=[
            ("file", ("clip.webm", b"webm-bytes" * 200, "video/webm")),
            ("keyframes", ("kf0.png", img()[1], "image/png")),
        ],
        data={"version": "1", "page": "1", "duration_ms": "1200", "note": "demo"},
        headers={"X-Review": "1"},
    ).raise_for_status().json()
    rec = rec_res["recordings"][0]
    vid_path = Path(rec["path"])
    kf_path = Path(rec["keyframe_paths"][0])
    assert vid_path.is_file() and kf_path.is_file()
    client.delete(
        f"/api/reviews/{rid}/recordings/{rec['id']}", headers={"X-Review": "1"}
    ).raise_for_status()
    assert not vid_path.exists() and not kf_path.exists()


def test_desktop_recording_odd_dimensions_ffmpeg_keyframes(client, tmp_path, monkeypatch):  # noqa: F811
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    odd_mov = tmp_path / "odd.mov"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3.2:size=321x181:rate=10",
            "-c:v",
            "mpeg4",
            str(odd_mov),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    res = desktop.send(
        {
            "video_path": str(odd_mov),
            "duration_ms": 3200,
            "application": "Brave Browser",
            "text": "奇数分辨率录屏测试",
        },
        None,
    )
    fb = client.get(f"/api/reviews/{res['id']}/feedback").json()
    rec = fb["recordings"][0]
    assert rec["file_path"].endswith(".mp4")
    edited = desktop.send(
        {
            "video_path": str(odd_mov),
            "duration_ms": 3200,
            "trim_start": 0.4,
            "trim_end": 1.8,
            "mute": True,
        },
        None,
    )
    edited_video = client.get(f"/api/reviews/{edited['id']}/feedback").json()[
        "recordings"
    ][0]
    assert 1200 <= edited_video["duration_ms"] <= 1600
    assert odd_mov.exists()
    assert len(rec["keyframe_paths"]) >= 3
    for kf in rec["keyframe_paths"]:
        assert Path(kf).is_file()


def test_doctor_and_codex_install_update_and_web_markdown(tmp_path, monkeypatch):
    from agentreview import install as installer
    from agentreview import messages

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "ar"))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path / "cfg"))
    codex_dir = tmp_path / "cfg" / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "config.toml").write_text(
        '[mcp_servers.agentreview]\ncommand = "/old/path/agentreview"\nargs = ["mcp"]\n',
        encoding="utf-8",
    )
    res = installer.install(target="codex")
    assert any(a["action"] == "codex_mcp" and a["changed"] for a in res["actions"])
    updated = (codex_dir / "config.toml").read_text(encoding="utf-8")
    assert "/old/path/agentreview" not in updated and installer._executable_path() in updated

    report = installer.doctor(port=19998)
    assert report["total"] >= 6
    assert any(c["name"] == "python" and c["ok"] for c in report["checks"])

    md = messages.web_markdown(
        "abcd" * 8,
        "1234" * 8,
        [
            {
                "text": "把按钮对齐\n并增大字号",
                "url": "http://localhost:3000/dashboard",
                "component": "SubmitButton",
                "selector": "#submit-btn",
                "console_errors": ["TypeError: x is undefined"],
                "failed_requests": ["500 /api/save"],
            }
        ],
    )
    assert "SubmitButton" in md and "#submit-btn" in md and "500 /api/save" in md
    assert "  并增大字号" in md


def test_ensure_clang_missing_hint(monkeypatch):
    class _Fail:
        returncode = 2

    monkeypatch.setattr(desktop.subprocess, "run", lambda *a, **k: _Fail())
    with pytest.raises(RuntimeError, match="xcode-select --install"):
        desktop._ensure_clang()


def test_portable_build_omits_host_python_path(tmp_path):
    import plistlib
    import sys

    if sys.platform != "darwin":
        pytest.skip("macOS only")
    bundle = tmp_path / "Portable.app"
    binary = desktop.build(app_dir=bundle, force=True, portable=True, universal=True)
    assert binary.is_file()
    plist = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    assert "ARPythonPath" not in plist
    assert plist["CFBundleIdentifier"] == "local.agentreview.desktop"


def test_resolve_codesign_identity_selection(monkeypatch):
    monkeypatch.delenv("AGENTREVIEW_CODESIGN_ID", raising=False)
    sample = (
        '  1) AAA "Apple Development: dev@example.com (TEAM1)"\n'
        '  2) BBB "AgentReview Local Signer"\n'
        '  3) CCC "Developer ID Application: Acme Inc (TEAM2)"\n'
        "     3 valid identities found\n"
    )
    monkeypatch.setattr(desktop.subprocess, "check_output", lambda *a, **k: sample)
    assert desktop._resolve_codesign_identity(portable=False) == "AgentReview Local Signer"
    assert (
        desktop._resolve_codesign_identity(portable=True)
        == "Developer ID Application: Acme Inc (TEAM2)"
    )

    local_only = '  1) BBB "AgentReview Local Signer"\n'
    monkeypatch.setattr(desktop.subprocess, "check_output", lambda *a, **k: local_only)
    assert desktop._resolve_codesign_identity(portable=False) == "AgentReview Local Signer"
    assert desktop._resolve_codesign_identity(portable=True) == "-"

    monkeypatch.setenv("AGENTREVIEW_CODESIGN_ID", "Custom Signer")
    assert desktop._resolve_codesign_identity(portable=True) == "Custom Signer"


def test_integration_connect_disconnect_and_clean_uninstall(tmp_path, monkeypatch):
    from agentreview import client as client_mod
    from agentreview import install as installer

    ar_home = tmp_path / "ar-data"
    cfg_home = tmp_path / "cfg"
    ar_home.mkdir()
    cfg_home.mkdir()
    (ar_home / "review.db").write_text("keep-unless-purge", encoding="utf-8")
    monkeypatch.setenv("AGENTREVIEW_HOME", str(ar_home))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(cfg_home))

    # Pre-populate sibling entries that MUST be preserved on uninstall
    (cfg_home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "other-bin"}}}),
        encoding="utf-8",
    )
    (cfg_home / ".codex").mkdir(parents=True)
    (cfg_home / ".codex/config.toml").write_text(
        '# user comment\n[mcp_servers.other]\ncommand = "other"\n',
        encoding="utf-8",
    )

    # Connect via client IPC (same path as macOS GUI button)
    c_res = client_mod.request({"client": "connect_agent", "target": "claude"})
    assert c_res["integrations"]["claude"] is True
    assert c_res["integrations"]["skill"] is True
    installer.install(target="codex")
    assert installer.integration_status()["codex"] is True

    # Disconnect only Claude via client IPC; Codex & sibling remain intact
    d_res = client_mod.request({"client": "disconnect_agent", "target": "claude"})
    assert d_res["integrations"]["claude"] is False
    assert d_res["integrations"]["codex"] is True
    claude_data = json.loads((cfg_home / ".claude.json").read_text(encoding="utf-8"))
    assert "other" in claude_data["mcpServers"]
    assert "agentreview" not in claude_data["mcpServers"]

    # Clean uninstall without purge removes Codex & skill but keeps review.db
    u1 = installer.uninstall(purge=False, remove_app=False)
    assert u1["ok"] is True and u1["data_preserved"] is True
    assert installer.integration_status()["codex"] is False
    assert installer.integration_status()["skill"] is False
    codex_txt = (cfg_home / ".codex/config.toml").read_text(encoding="utf-8")
    assert "# user comment" in codex_txt and "[mcp_servers.other]" in codex_txt
    assert "agentreview" not in codex_txt
    assert (ar_home / "review.db").exists()

    # Uninstall with purge deletes data directory too
    u2 = installer.uninstall(purge=True, remove_app=False)
    assert u2["ok"] is True and u2["data_preserved"] is False
    assert not ar_home.exists()


@pytest.mark.parametrize("existing", [True, False])
def test_signing_requires_verified_result(monkeypatch, tmp_path, existing):
    binary = tmp_path / "AgentReview.app/Contents/MacOS/AgentReview"
    monkeypatch.setattr(desktop, "build", lambda force: binary)
    monkeypatch.setattr(desktop, "has_stable_signing", lambda: False)
    with pytest.raises(RuntimeError, match="临时签名"):
        desktop._finish_local_signing(existing=existing)
    monkeypatch.setattr(desktop, "has_stable_signing", lambda: True)
    result = desktop._finish_local_signing(existing=existing)
    assert result["already_configured"] is existing
    assert "重启" in result["next"] and "修复" in result["next"]

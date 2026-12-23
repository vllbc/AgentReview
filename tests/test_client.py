import json

import pytest

from agentreview import access, agents, client, discovery


def test_multiple_t3_sessions(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setenv("T3CODE_THREAD_ID", "b")
    rows = [{"threadId": x, "title": x} for x in "abc"]
    monkeypatch.setattr(discovery.t3, "command", lambda *a, **k: json.dumps(rows))
    found = client.request({"client": "sessions", "agent": "t3"})["sessions"]
    assert [r["id"] for r in found] == ["b", "a", "c"]
    checked = []
    monkeypatch.setattr(discovery.t3, "inspect_thread", checked.append)
    assert (
        client.request({"client": "bind", "agent": "t3", "session": "c"})["target"]
        == "c"
    )
    assert checked == ["c"]
    assert agents.resolve() == "c"


def test_client_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(agents, "installed", lambda name: "/bin/echo")
    monkeypatch.setattr(discovery, "scan", list)
    monkeypatch.setattr(client.inbox, "available", list)
    result = client.request(
        {"client": "bind", "agent": "codex", "folder": str(tmp_path), "session": "abc"}
    )
    assert client.catalog(result["target"])["session"] == "abc"
    with pytest.raises(ValueError, match="超时"):
        client.request({"client": "bind", "agent": "online:gone"})
    assert agents.resolve() == result["target"]
    assert client.request({"client": "bind", "agent": "manual"})["target"] == ""


def test_hosted_agy_routes_to_original_thread(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTREVIEW_T3", "mock-t3")
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setenv("AGENTREVIEW_NO_LIVE_TERMINAL", "1")
    rows = [
        {
            "threadId": "a",
            "providerInstanceId": "antigravity_2",
            "settled": True,
            "title": "hosted",
        },
        {"threadId": "b", "providerInstanceId": "antigravity_custom"},
        {"threadId": "c", "providerInstanceId": "codex"},
        {"threadId": "d", "providerInstanceId": "antigravity", "parentThreadId": "a"},
        {"threadId": "e", "providerInstanceId": "antigravity", "archived": True},
    ]
    sent = []

    def command(*args, **kwargs):
        if args[1] == "list":
            return json.dumps(rows)
        if args[1] == "show":
            thread = next(r for r in rows if r["threadId"] == args[2])
            return json.dumps({"thread": {**thread, "pendingRequestCount": 0}})
        assert args[1] == "send"
        sent.append(args[2])

    monkeypatch.setattr(discovery.t3, "command", command)
    monkeypatch.setattr(discovery, "recent", lambda *_, **__: [{"id": "local"}])
    items = client.request({"client": "sessions", "agent": "agy"})["sessions"]
    assert [i["id"] for i in items] == ["a", "b", "local"]
    row = items[0]
    selected = client.request(
        {"client": "bind", "agent": row["source"], "session": row["id"]}
    )
    assert selected["target"] == "a"
    assert (
        discovery.t3.deliver_desktop(agents.resolve(), "review", 1, "batch") == "sent"
    )
    assert discovery.t3.deliver_desktop("e", "review", 1, "batch") == "blocked"
    assert sent == ["a"]


def test_client_history(monkeypatch, tmp_path):
    import base64
    from pathlib import Path

    from test_review import img

    from agentreview import desktop

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    fake_mov = tmp_path / "demo.mov"
    fake_mov.write_bytes(b"\x00\x00\x00\x14ftypqt  " + b"0" * 2048)
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    res = desktop.send(
        {
            "items": [
                {
                    "application": "Brave",
                    "url": "https://localhost:3000/home",
                    "text": "调整按钮圆角",
                    "ocr_text": "Submit",
                    "png": base64.b64encode(img()[1]).decode(),
                },
                {
                    "application": "Brave",
                    "text": "hover 闪烁录屏",
                    "video_path": str(fake_mov),
                    "duration_ms": 4200,
                },
            ]
        },
        None,
    )
    hist = client.request({"client": "history", "limit": 10})["items"]
    assert len(hist) == 1
    item = hist[0]
    assert item["id"] == res["id"]
    assert item["preview"] == "调整按钮圆角"
    assert item["shot_count"] == 1 and item["rec_count"] == 1
    assert Path(item["thumb_path"]).is_file()
    assert len(item["entries"]) == 2
    shot_entry, rec_entry = item["entries"]
    assert shot_entry["type"] == "comment" and shot_entry["text"] == "调整按钮圆角"
    assert Path(shot_entry["crop_path"]).is_file()
    assert rec_entry["type"] == "recording" and rec_entry["duration_ms"] == 4200
    assert Path(rec_entry["video_path"]).is_file()
    assert "# AgentReview 桌面批注" in item["markdown"]

    # Simulate legacy review whose crop PNG was removed from disk (exists only in SQLite images)
    Path(shot_entry["crop_path"]).unlink()
    hist2 = client.request({"client": "history", "limit": 10})["items"]
    restored = hist2[0]["entries"][0]["crop_path"]
    assert restored and Path(restored).is_file()
    assert hist2[0]["thumb_path"] == restored


def test_retention_and_auto_prune(monkeypatch, tmp_path):
    import base64
    import time

    from test_review import img

    from agentreview import desktop, server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    old = desktop.send(
        {"application": "Brave", "text": "旧批注", "png": base64.b64encode(img()[1]).decode()},
        None,
    )
    recent = desktop.send(
        {"application": "Brave", "text": "新批注", "png": base64.b64encode(img()[1]).decode()},
        None,
    )
    # Backdate the old review by 45 days in SQLite
    old_ts = time.time() - 45 * 86400
    with server.db(True) as con:
        s = server.get(con, old["id"])
        for c in s["comments"]:
            c["created"] = old_ts
        server.save(con, s)

    # Create an orphan artifact directory that should also be swept
    orphan = tmp_path / "artifacts" / ("a" * 32)
    orphan.mkdir(parents=True)
    (orphan / "junk.png").write_bytes(b"x" * 1024)

    # Setting retention=0 disables pruning
    r0 = client.request({"client": "set_retention", "days": 0})
    assert r0["retention_days"] == 0 and r0["review_count"] == 2

    # Setting retention=30 immediately deletes old review + its artifacts + orphan, keeping recent
    r30 = client.request({"client": "set_retention", "days": 30})
    assert r30["retention_days"] == 30
    assert r30["deleted"] == 1
    assert r30["orphans_deleted"] >= 1
    assert r30["review_count"] == 1
    assert not (tmp_path / "artifacts" / old["id"]).exists()
    assert not orphan.exists()
    assert (tmp_path / "artifacts" / recent["id"]).exists()

    # Clear all wipes remaining review
    r_all = client.request({"client": "prune_history", "clear_all": True})
    assert r_all["deleted"] == 1 and r_all["review_count"] == 0


def test_client_rpc_endpoint(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from agentreview import server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(discovery, "scan", list)
    monkeypatch.setattr(client.inbox, "available", list)
    client.invalidate_caches(storage=True, sessions=True)

    tc = TestClient(server.app)
    # Missing X-Review header must be rejected
    assert tc.post("/api/client/rpc", json={"client": "history"}).status_code == 403

    r_hist = tc.post(
        "/api/client/rpc", json={"client": "history"}, headers=access.headers()
    )
    assert r_hist.status_code == 200 and r_hist.json()["items"] == []

    r_cat = tc.post(
        "/api/client/rpc",
        json={"client": "catalog", "force": True},
        headers=access.headers(),
    )
    assert r_cat.status_code == 200 and "agents" in r_cat.json()

    r_boot = tc.post(
        "/api/client/rpc", json={"bootstrap": True}, headers=access.headers()
    )
    assert r_boot.status_code == 200 and "label" in r_boot.json()


def test_claude_sessions_incremental_cache(monkeypatch, tmp_path):
    import os
    from pathlib import Path

    root = tmp_path / ".claude" / "projects"
    proj = root / "demo"
    proj.mkdir(parents=True)
    sid = "11111111-1111-1111-1111-111111111111"
    f = proj / f"{sid}.jsonl"
    f.write_text(
        json.dumps({"cwd": "/tmp/demo", "customTitle": "first title"}) + "\n",
        encoding="utf-8",
    )
    discovery._CLAUDE_CACHE.clear()

    opens = []
    orig_open = Path.open

    def tracked_open(self, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if str(self) == str(f) and "r" in mode:
            opens.append(self)
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracked_open)

    first = list(discovery.claude_sessions(root))
    assert len(first) == 1 and first[0][0] == sid and first[0][2] == "first title"
    assert len(opens) == 1

    # Unchanged file must hit incremental (mtime_ns, size) cache with zero file opens
    second = list(discovery.claude_sessions(root))
    assert len(second) == 1 and second[0][2] == "first title"
    assert len(opens) == 1

    # Updating content + bumping mtime must immediately invalidate cache
    f.write_text(
        json.dumps({"cwd": "/tmp/demo", "customTitle": "updated title"}) + "\n",
        encoding="utf-8",
    )
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
    third = list(discovery.claude_sessions(root))
    assert len(third) == 1 and third[0][2] == "updated title"
    assert len(opens) == 2


def test_sessions_swr_cache_and_force_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTREVIEW_T3", "mock-t3")
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    client.invalidate_caches(sessions=True)
    calls = []

    def fake_cmd(*args, **kwargs):
        calls.append(args)
        return json.dumps([{"threadId": f"t{len(calls)}", "title": f"run {len(calls)}"}])

    monkeypatch.setattr(discovery.t3, "command", fake_cmd)
    r1 = client.request({"client": "sessions", "agent": "t3", "folder": str(tmp_path)})[
        "sessions"
    ]
    assert r1[0]["id"] == "t1" and len(calls) == 1

    # Immediate repeat hits warm SWR cache without re-invoking CLI
    r2 = client.request({"client": "sessions", "agent": "t3", "folder": str(tmp_path)})[
        "sessions"
    ]
    assert r2[0]["id"] == "t1" and len(calls) == 1

    # Explicit force=True bypasses SWR cache
    r3 = client.request(
        {"client": "sessions", "agent": "t3", "folder": str(tmp_path), "force": True}
    )["sessions"]
    assert r3[0]["id"] == "t2" and len(calls) == 2


def test_secret_redaction_and_rich_context(monkeypatch, tmp_path):
    import base64

    from test_review import img

    from agentreview import desktop, messages

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456ghi789"
    res = desktop.send(
        {
            "application": "Brave",
            "text": "修复按钮对齐",
            "ocr_text": f"token={jwt} db=postgres://user:pass@localhost/prod",
            "size_pt": [320, 48],
            "scale": 2.0,
            "appearance": "dark",
            "png": base64.b64encode(img()[1]).decode(),
        },
        None,
    )
    md = res["markdown"]
    assert "320×48 pt @2x · Dark Mode" in md
    assert jwt not in md and "postgres://user:pass" not in md
    assert md.count("[REDACTED]") >= 2
    assert messages.redact_secrets("sk-proj-1234567890abcdef1234") == "[REDACTED]"

    # Resend history batch to a new receiver
    delivered = []

    def fake_deliver(tid, state, batch):
        delivered.append((tid, state["id"], batch))
        return "sent", None

    monkeypatch.setattr(agents, "deliver_with_reason", fake_deliver)
    resend_res = client.request(
        {"client": "resend_history", "id": res["id"], "target": "t3-demo-thread"}
    )
    assert resend_res["ok"] is True and resend_res["delivery"] == "sent"
    assert len(delivered) == 1 and delivered[0][0] == "t3-demo-thread"

    # Delete single history item
    hist = client.request({"client": "history", "limit": 10})["items"]
    assert len(hist)==2 and hist[0]["delivery"]=="sent"
    assert hist[0]["id"]==resend_res["id"] and hist[1]["id"]==res["id"]
    assert hist[1]["status"]=="transferred"
    del_res=client.request({"client":"delete_history","id":res["id"]})
    assert del_res["deleted"]==1
    assert client.history()["items"][0]["id"]==resend_res["id"]
    assert client.request({"client":"delete_history","id":resend_res["id"]})["deleted"]==1
    assert client.request({"client":"history","limit":10})["items"]==[]


def test_windsurf_and_opencode_mcp_integration(monkeypatch, tmp_path):
    from agentreview import install as installer

    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path))
    r_ws = client.request({"client": "connect_agent", "target": "windsurf"})
    assert r_ws["integrations"]["windsurf"] is True
    assert (tmp_path / ".codeium/windsurf/mcp_config.json").is_file()

    r_oc = client.request({"client": "connect_agent", "target": "opencode"})
    assert r_oc["integrations"]["opencode"] is True
    oc_data = json.loads((tmp_path / ".config/opencode/opencode.json").read_text())
    assert oc_data["mcp"]["agentreview"]["type"] == "local"

    installer.disconnect("windsurf")
    installer.disconnect("opencode")
    st = installer.integration_status()
    assert st["windsurf"] is False and st["opencode"] is False


def test_copy_only_skips_session_discovery_and_delivery(monkeypatch,tmp_path):
    from test_safety import shot

    from agentreview import desktop
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.setenv("T3CODE_THREAD_ID","previous")
    def unexpected(*args,**kw):
        raise AssertionError("copy-only mode must not scan or deliver")
    for module,name in [(client,"project_for_target"),(client.inbox,"available"),
                        (discovery,"scan"),(agents,"deliver_with_reason")]:
        monkeypatch.setattr(module,name,unexpected)
    result=client.request({"client":"catalog","target":"old","manual_only":True})
    assert result["active"]=="manual" and [r["id"] for r in result["agents"]]==["manual"]
    submission=desktop.send(dict(shot(),manual_only=True),"old")
    assert submission["delivery"]=="local" and submission["markdown"]

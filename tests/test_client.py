import json

import pytest

from agentreview import agents, client, discovery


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
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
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
    orphan = tmp_path / "artifacts" / "orphaned-id"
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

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

    from test_review import img

    from agentreview import desktop

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    res = desktop.send(
        {
            "application": "Brave",
            "text": "调整按钮圆角",
            "png": base64.b64encode(img()[1]).decode(),
        },
        None,
    )
    hist = client.request({"client": "history", "limit": 10})["items"]
    assert len(hist) == 1
    assert hist[0]["id"] == res["id"]
    assert hist[0]["preview"] == "调整按钮圆角"
    assert "# AgentReview 桌面批注" in hist[0]["markdown"]

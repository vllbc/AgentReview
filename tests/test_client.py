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

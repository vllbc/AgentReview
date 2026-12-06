import base64
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_review import client, img  # noqa: F401

from agentreview import agents, desktop, live, t3


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setenv("T3CODE_THREAD_ID", "original")
    monkeypatch.setattr(
        t3, "command", lambda *a, **k: pytest.fail("unexpected T3 request")
    )
    root = tmp_path / "user's project $(false)"
    root.mkdir()

    def binary(name):
        return str(tmp_path / name)

    for name in agents.CLIENTS:
        path = Path(binary(name))
        path.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$PWD" "$@" > "$AGENTREVIEW_HOME/received"\n'
        )
        path.chmod(0o700)
    monkeypatch.setattr(agents, "installed", binary)
    return root


def test_modes(project, monkeypatch):
    assert agents.resolve() == "original"
    assert agents.configure("manual") == agents.settings()
    assert agents.resolve() is None
    with pytest.raises(ValueError):
        agents.configure("claude")
    assert agents.settings()["agent"] == "manual"
    agents.configure("codex", project)
    target = agents.resolve()
    assert agents.label(target) == "Codex" and agents.resolve(local=True) is None
    project.rmdir()
    with pytest.raises(ValueError):
        agents.resolve()
    assert agents.deliver(target, {"id": "doc", "version": 1}, "batch") == "blocked"
    monkeypatch.delenv("T3CODE_THREAD_ID")
    assert agents.resolve(cfg={"agent": "auto"}) is None
    with pytest.raises(ValueError):
        agents.resolve(cfg={"agent": "t3"})


@pytest.mark.parametrize("name", agents.CLIENTS)
@pytest.mark.skipif(os.name != "posix", reason="POSIX executable fixture")
def test_cli_handoff(client, project, monkeypatch, name):  # noqa: F811
    agents.configure(name, project)
    monkeypatch.setattr(sys, "platform", "darwin")
    run = subprocess.run

    def terminal(args, **kwargs):
        assert args[:3] == ["/usr/bin/open", "-a", "Terminal"]
        return run(["/bin/sh", args[-1]], **kwargs)

    monkeypatch.setattr(subprocess, "run", terminal)
    target = agents.resolve()
    doc = client.post(
        "/api/reviews", files={"file": img()}, data={"use_default": "true"}
    ).json()
    assert (
        doc["linked"]
        and doc["agent"] == agents.CLIENTS[name]
        and "project" not in str(doc)
    )
    agents.configure("manual")
    api = "/api/reviews/" + doc["id"]
    client.post(
        api + "/comments",
        json={"version": 1, "page": 1, "box": [0, 0, 1, 1], "text": "private"},
    ).raise_for_status()
    s = client.post(api + "/submit", json={"version": 1, "notify": True}).json()
    assert s["delivery"] == "launched"

    def verify(rid, cmd, turn, claude_sid=None):
        lines = (project.parent / "received").read_text().splitlines()
        assert Path(lines[0]) == project.resolve()
        flags = lines[1:-1]
        if name == "claude":
            if turn == 1:
                assert len(flags) == 2 and flags[0] == "--session-id" and flags[1]
            else:
                assert flags == ["--resume", claude_sid]
            returned_sid = flags[1]
        elif name == "pi":
            assert flags[:1] == ["--extension"] and flags[1].endswith("pi-bridge.ts")
            flags = flags[2:]
            assert flags[0] == "--session-id" and flags[1]
            if turn > 1:
                assert flags[1] == claude_sid
            returned_sid = flags[1]
        elif name == "agy":
            assert flags == ["--prompt-interactive"]
            returned_sid = None
        elif name == "codex":
            assert flags == [] and turn == 1
            returned_sid = None
        else:
            assert flags == ["--prompt-interactive"] and turn == 1
            returned_sid = None
        assert rid in lines[-1] and cmd in lines[-1] and "private" not in lines[-1]
        assert not list(project.parent.glob("*.command"))
        return returned_sid

    sid = verify(doc["id"], "revision", turn=1)
    assert s["batch"] in (project.parent / "received").read_text()
    rev = client.post(
        api + "/revision",
        files={"file": img()},
        data={"version": 1, "batch": s["batch"]},
    ).json()
    assert rev["version"] == 2 and rev["agent"] == agents.CLIENTS[name]
    unpinned = name in ("codex", "gemini", "agy")
    result = desktop.send(
        {"png": base64.b64encode(img()[1]).decode(), "text": "private"}, target
    )
    if unpinned:
        assert result["delivery"] == "blocked"
    else:
        verify(result["id"], "desktop-done", turn=2, claude_sid=sid)
    rid = live.create("https://example.com/private", target)
    live.annotate(rid, {"box": [0, 0, 1, 1]}, "private", img()[1])
    state = live.submit(rid, live.Submission(version=1, notify=True))
    if unpinned:
        assert state["delivery"] == "blocked"
    else:
        verify(rid, "web-done", turn=3, claude_sid=sid)

    # Resetting the workspace session starts a brand-new conversation on next turn
    cfg_obj = {"agent": name, "project": str(project.resolve())}
    fresh = agents.reset_session(cfg_obj)
    assert fresh["turns"] == 0 and (name != "claude" or fresh["session_id"] != sid)
    result2 = desktop.send(
        {"png": base64.b64encode(img()[1]).decode(), "text": "private"}, target
    )
    new_sid = verify(result2["id"], "desktop-done", turn=1)
    if name == "claude":
        assert new_sid and new_sid != sid


@pytest.mark.skipif(os.name != "posix", reason="POSIX executable fixture")
def test_codex_queue_explicit_session(project, monkeypatch):
    cfg = agents.configure("codex", project, session_id="thr_demo_99")
    monkeypatch.setattr(sys, "platform", "darwin")
    target = agents.resolve(cfg=cfg)
    result = desktop.send(
        {"png": base64.b64encode(img()[1]).decode(), "text": "private"}, target
    )
    assert result["delivery"] == "sent"
    lines = (project.parent / "received").read_text().splitlines()
    assert Path(lines[0]) == project.resolve()
    assert lines[1:5] == ["queue", "--thread", "thr_demo_99", "--message"]
    assert result["id"] in lines[5] and "private" not in lines[5]
    assert agents.get_session(cfg)["turns"] == 1


def test_agent_http_api_and_unified_listing(client, project):  # noqa: F811
    res = client.get("/api/agent").raise_for_status().json()
    assert res["configured"]["agent"] == "auto"
    assert set(res["installed"]) == set(agents.CLIENTS)

    saved = (
        client.post(
            "/api/agent",
            json={"agent": "claude", "project": str(project)},
        )
        .raise_for_status()
        .json()
    )
    assert saved["configured"]["agent"] == "claude"
    assert saved["configured"]["project"] == str(project.resolve())
    first_sid = saved["session"]["session_id"]
    assert saved["session"]["turns"] == 0

    reset = (
        client.post("/api/agent", json={"reset_session": True})
        .raise_for_status()
        .json()
    )
    assert reset["session"]["session_id"] != first_sid

    doc = client.post("/api/reviews", files={"file": img()}).raise_for_status().json()
    web_id = live.create("https://example.com/app", None)
    plain = client.get("/api/reviews").raise_for_status().json()
    assert [r["id"] for r in plain] == [doc["id"]]
    unified = client.get("/api/reviews?all=1").raise_for_status().json()
    kinds = {r["id"]: r["kind"] for r in unified}
    assert kinds == {doc["id"]: "document", web_id: "web"}


def test_desktop_multi_item_batch_and_ax_element(client, project):  # noqa: F811
    b64 = base64.b64encode(img()[1]).decode()
    res = desktop.send(
        {
            "items": [
                {
                    "application": "Brave Browser",
                    "url": "http://localhost:3000/dashboard",
                    "kind": "desktop_element",
                    "element": {
                        "role": "AXButton",
                        "title": "Submit",
                        "dom_id": "submit-btn",
                        "dom_classes": ["btn", "btn-primary"],
                    },
                    "text": "把按钮改成浅蓝色",
                    "png": b64,
                },
                {
                    "application": "Brave Browser",
                    "url": "http://localhost:3000/dashboard",
                    "kind": "desktop_region",
                    "text": "这块留白太多",
                    "png": b64,
                },
            ]
        },
        None,
    )
    assert res["count"] == 2
    fb = client.get(f"/api/reviews/{res['id']}/feedback").raise_for_status().json()
    assert fb["name"] == "Desktop · Brave Browser"
    assert len(fb["comments"]) == 2
    m0 = fb["comments"][0]["matched_elements"][0]
    assert m0["kind"] == "desktop_element"
    assert m0["url"] == "http://localhost:3000/dashboard"
    assert m0["element"]["dom_id"] == "submit-btn"
    assert m0["element"]["role"] == "AXButton"


def test_choose_cancel_and_bind(project, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    from agentreview import discovery

    monkeypatch.setattr(
        discovery,
        "scan",
        lambda: [{"id": "claude", "name": "Claude Code", "mode": "终端续接"}],
    )
    monkeypatch.setattr(discovery, "recent", lambda *a: [])
    results = iter([2, 0, 2, 0, 0])
    folders = iter([None, str(project)])
    monkeypatch.setattr(agents, "pick", lambda *a: next(results))
    monkeypatch.setattr(agents, "pick_folder_gui", lambda: next(folders))
    assert agents.choose(True) is None
    assert agents.settings() == {"agent": "auto"}
    assert agents.choose(True) == agents.settings()
    assert agents.label(agents.resolve()) == "Claude Code"


def test_status_reports_configured_agent(project, monkeypatch):
    from agentreview import install as installer

    agents.configure("codex", project)
    st = installer.status(port=19999)
    assert st["agent"]["configured"]["agent"] == "codex"
    assert st["agent"]["configured"]["project"] == str(project.resolve())
    assert set(st["agent"]["available"]) == set(agents.CLIENTS)

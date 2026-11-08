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

    def verify(rid, cmd):
        lines = (project.parent / "received").read_text().splitlines()
        assert Path(lines[0]) == project.resolve()
        assert lines[1:-1] == (["--prompt-interactive"] if name == "gemini" else [])
        assert rid in lines[-1] and cmd in lines[-1] and "private" not in lines[-1]
        assert not list(project.parent.glob("*.command"))

    verify(doc["id"], "revision")
    assert s["batch"] in (project.parent / "received").read_text()
    rev = client.post(
        api + "/revision",
        files={"file": img()},
        data={"version": 1, "batch": s["batch"]},
    ).json()
    assert rev["version"] == 2 and rev["agent"] == agents.CLIENTS[name]
    result = desktop.send(
        {"png": base64.b64encode(img()[1]).decode(), "text": "private"}, target
    )
    verify(result["id"], "desktop-done")
    rid = live.create("https://example.com/private", target)
    live.annotate(rid, {"box": [0, 0, 1, 1]}, "private", img()[1])
    live.submit(rid, live.Submission(version=1, notify=True))
    verify(rid, "web-done")


def test_choose_cancel_and_bind(project, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    results = iter(["Claude Code", "", "Claude Code", str(project)])

    def pick(*args, **kwargs):
        return subprocess.CompletedProcess([], 0, stdout=next(results) + "\n")

    monkeypatch.setattr(subprocess, "run", pick)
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

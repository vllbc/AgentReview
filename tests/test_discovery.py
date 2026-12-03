import base64
import json
import sqlite3
import subprocess
import uuid

import pytest
from test_review import img

from agentreview import agents, desktop, discovery, t3


def test_local_metadata(tmp_path, monkeypatch):
    sid = str(uuid.uuid4())
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "projects" / "demo"
    path.mkdir(parents=True)
    with sqlite3.connect(tmp_path / "state_5.sqlite") as con:
        con.execute("create table threads(id,cwd,title,updated_at,archived)")
        con.executemany(
            "insert into threads values (?,?,?,?,?)",
            [
                (sid, str(path), "demo", 1, 0),
                (str(uuid.uuid4()), str(path), "old", 2, 1),
            ],
        )
    (path / (sid + ".jsonl")).write_text(
        json.dumps({"cwd": str(path), "message": "PRIVATE"})
        + "\n"
        + json.dumps({"customTitle": "demo"})
    )
    for name in ("codex", "claude"):
        assert discovery.recent(name) == [
            {"id": sid, "title": "demo", "project": str(path)}
        ]
        assert discovery.recent(name, tmp_path) == []


def test_t3_picker_without_inherited_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    monkeypatch.setattr(
        discovery, "scan", lambda: [{"id": "t3", "name": "T3", "mode": "原对话"}]
    )

    def command(*args, **kwargs):
        if args[1] == "list":
            return json.dumps(
                [
                    {"threadId": "old", "settled": True},
                    {"threadId": "chosen", "title": "right"},
                ]
            )
        assert args[1:3] == ("show", "chosen")
        return json.dumps({"thread": {"threadId": "chosen"}})

    monkeypatch.setattr(t3, "command", command)
    monkeypatch.setattr(agents, "pick", lambda *a: 1)
    agents.choose_receiver()
    monkeypatch.setenv("T3CODE_THREAD_ID", "different")
    assert agents.resolve() == "chosen"


@pytest.mark.parametrize(
    "name,flag",
    [
        ("codex", "resume"),
        ("claude", "--resume"),
        ("pi", "--session-id"),
        ("agy", "--conversation"),
        ("gemini", "--resume"),
    ],
)
def test_exact_target(name, flag):
    cfg = {"agent": name, "binary": name, "session_id": "chosen"}
    argv = agents.build_cli_argv(cfg, "note", {"turns": 22, "session_id": "wrong"})
    assert argv[1:3] == [flag, "chosen"]


def test_queue_timeout_never_resends(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(agents, "installed", lambda name: "/bin/sh")
    cfg = agents.configure("codex", tmp_path, session_id="chosen")

    def timeout(*args, **kwargs):
        assert args[0][1] == "queue"
        raise subprocess.TimeoutExpired("queue", 10)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert (
        agents.deliver(agents.resolve(cfg=cfg), {"id": "doc", "version": 1}, "batch")
        == "uncertain"
    )


def test_mixed_queue_falls_back_to_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(t3, "command", lambda *a: pytest.fail("misdirected send"))
    entry = {"png": base64.b64encode(img()[1]).decode(), "text": "note"}
    assert (
        desktop.send(
            {"items": [dict(entry, target="first"), dict(entry, target="second")]},
            "second",
        )["delivery"]
        == "local"
    )

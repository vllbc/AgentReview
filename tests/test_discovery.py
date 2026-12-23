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
    from agentreview import client as client_api

    monkeypatch.setenv("AGENTREVIEW_T3", "mock-t3")
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)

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
    rows = client_api.request({"client": "sessions", "agent": "t3"})["sessions"]
    assert any(r["id"] == "chosen" for r in rows)
    client_api.request({"client": "bind", "agent": "t3", "session": "chosen"})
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


def test_claude_large_jsonl_midfile_title_and_codex_meta(tmp_path, monkeypatch):
    sid = str(uuid.uuid4())
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "projects" / "big"
    path.mkdir(parents=True)
    # Place aiTitle beyond the initial 32KB head and before the final 8KB tail.
    pad_line = json.dumps({"cwd": str(path), "blob": "x" * 5000})
    mid_title = json.dumps({"cwd": str(path), "aiTitle": "修复深层标题解析"})
    (path / (sid + ".jsonl")).write_text(
        "\n".join([pad_line] * 10 + [mid_title] + [pad_line] * 6), encoding="utf-8"
    )
    rows = discovery.recent("claude", include_meta=True)
    assert len(rows) == 1
    assert rows[0]["title"] == "修复深层标题解析"
    assert rows[0]["updated_at"] > 0

    with sqlite3.connect(tmp_path / "state_6.sqlite") as con:
        con.execute("create table threads(id,cwd,title,updated_at,archived,git_branch)")
        con.execute(
            "insert into threads values (?,?,?,?,?,?)",
            (sid, str(path), "codex chat", 1700000000, 0, "feat/ui"),
        )
    crows = discovery.recent("codex", include_meta=True)
    assert crows[0]["branch"] == "feat/ui" and crows[0]["updated_at"] == 1700000000.0


def test_codex_queue_fallback_to_resume(tmp_path, monkeypatch):
    import sys

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(agents, "installed", lambda name: "/bin/sh")
    monkeypatch.setattr(sys, "platform", "darwin")
    cfg = agents.configure("codex", tmp_path, session_id="chosen")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            assert cmd[1] == "queue"
            return subprocess.CompletedProcess(cmd, 1, "", "no active daemon")
        assert cmd[:3] == ["/usr/bin/open", "-a", "Terminal"]
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert (
        agents.deliver(agents.resolve(cfg=cfg), {"id": "doc", "version": 1}, "batch")
        == "launched"
    )
    assert len(calls) == 2

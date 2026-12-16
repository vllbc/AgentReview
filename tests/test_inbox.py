import base64
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_review import img

from agentreview import agents, desktop, inbox

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Unix sockets")


def wait_online():
    for _ in range(150):
        if rows := inbox.available():
            return rows[0]
        time.sleep(0.02)
    raise AssertionError("no listener")


def test_cli_current_chat(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(agents.discovery, "scan", list)
    monkeypatch.setattr(
        agents,
        "pick",
        lambda title, labels: next(
            i for i, l in enumerate(labels) if l.startswith("在线 · test")
        ),
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agentreview.cli",
            "listen",
            "--name",
            "test",
            "--wait",
            "6",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        row = wait_online()
        cfg = agents.choose_receiver()
        assert cfg == row
        target = agents.resolve(cfg=cfg)
        result = desktop.send(
            {"png": base64.b64encode(img()[1]).decode(), "text": "private"}, target
        )
        assert result["delivery"] == "sent"
        reply = json.loads(proc.communicate(timeout=4)[0])
        assert (
            reply["receiver"] == row["session_id"] and result["id"] in reply["message"]
        )
        assert "private" not in reply["message"]
        assert not inbox.available()
        assert agents.launch_terminal(cfg, "note") == "blocked"
        with ThreadPoolExecutor() as pool:
            again = pool.submit(inbox.listen, "test", 3, reply["receiver"])
            wait_online()
            assert agents.launch_terminal(cfg, "second") == "sent"
            assert again.result()["message"] == "second"
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=4)


def test_expiry(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    result = inbox.listen("test", 1)
    assert result["status"] == "timeout" and not inbox.available()
    assert inbox.send(result["receiver"], "late") == "blocked"
    assert not list(inbox.folder().glob("*.sock"))


def test_stale_socket_and_malformed_payload_recovery(tmp_path, monkeypatch):
    import socket
    import uuid

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    key = uuid.uuid4().hex
    stale = inbox.folder() / f"{key}.sock"
    # Create an orphaned socket file with nobody listening
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(str(stale))
    assert stale.exists()

    with ThreadPoolExecutor() as pool:
        fut = pool.submit(inbox.listen, "recover", 4, key)
        wait_online()
        # Send malformed garbage first; listener must survive and accept next valid message
        with socket.socket(socket.AF_UNIX) as bad:
            bad.connect(str(stale))
            bad.sendall(b"not-json\n")
        assert inbox.send(key, "valid-msg") == "sent"
        res = fut.result(timeout=4)
        assert res["status"] == "received" and res["message"] == "valid-msg"

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_review import client, img, post  # noqa: F401

from agentreview import t3
from agentreview.server import db


def test_t3(client, tmp_path, monkeypatch):  # noqa: F811
    messages = []
    pending = True

    def cli(*a, **kwargs):
        if a[1] == "show":
            return json.dumps(
                {"thread": {"threadId": "owner", "pendingRequestCount": int(pending)}}
            )
        messages.append(a)
        return "{}"

    monkeypatch.setattr(t3, "command", cli)
    path = tmp_path / "a.png"
    path.write_bytes(img()[1])
    rid = post(client, "", img())["id"]
    t3.bind(rid, path, "owner")
    api = "/api/reviews/" + rid
    with pytest.raises(ValueError):
        t3.bind(rid, path, "owner")

    def submit(**opts):
        return client.post(api + "/submit", json={"version": 1, **opts})

    client.post(
        api + "/comments",
        json={"version": 1, "page": 1, "text": "raw input", "box": [0, 0, 0.4, 0.4]},
    ).raise_for_status()
    assert submit().status_code == 409
    s = submit(notify=True).json()
    assert s["delivery"] == "blocked" and not messages
    pending = False
    assert submit(notify=True, retry=s["batch"]).json()["delivery"] == "sent"
    assert submit(notify=True, retry=s["batch"]).status_code == 409
    assert len(messages) == 1 and messages[0][:3] == ("thread", "send", "owner")
    assert "raw input" not in messages[0][3] and rid in messages[0][3]
    for stale in ("", "obsolete"):
        assert (
            client.post(
                api + "/revision",
                files={"file": img()},
                data={"version": 1, "batch": stale},
            ).status_code
            == 409
        )
    client.post(
        api + "/comments",
        json={"version": 1, "page": 1, "text": "later", "box": [0.8, 0.8, 0.1, 0.1]},
    ).raise_for_status()
    data = (
        client.post(
            api + "/revision",
            files={"file": img(modified=True)},
            data={"version": 1, "batch": s["batch"]},
        )
        .raise_for_status()
        .json()
    )
    assert data["status"] == "draft"
    assert [c["status"] for c in data["comments"]] == ["review", "open"]
    assert data["linked"] and "batch" not in data
    with db() as con:
        name = con.execute(
            "SELECT path FROM bindings WHERE id=? AND v=2", (rid,)
        ).fetchone()[0]
    assert Path(name).read_bytes() == img(modified=True)[1]
    assert submit(notify=True).status_code == 409


def test_no_blind_retry(monkeypatch):
    monkeypatch.setattr(t3, "inspect_thread", lambda _: {"pendingRequestCount": 0})

    def fail(*a, **kw):
        raise subprocess.TimeoutExpired("send", 1)

    monkeypatch.setattr(t3, "command", fail)
    assert t3.deliver("owner", "a", 1, "b") == "uncertain"


def test_replace_and_cancel_batch(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(t3, "inspect_thread", lambda tid: {})
    monkeypatch.setattr(t3, "deliver", lambda *args: "sent")
    path = tmp_path / "a.png"
    path.write_bytes(img()[1])
    rid = post(client, "", img())["id"]
    t3.bind(rid, path, "owner")
    api = "/api/reviews/" + rid

    def send(route, **fields):
        return (
            client.post(api + route, json={"version": 1, **fields})
            .raise_for_status()
            .json()
        )

    def revise(batch):
        return client.post(
            api + "/revision",
            files={"file": img()},
            data={"version": 1, "batch": batch},
        )

    batches = []
    for text in ["first", "second"]:
        send("/comments", text=text, page=1, box=[0, 0, 0.3, 0.3])
        state = send("/submit", notify=True)
        batches.append(state["batch"])
    assert batches[0] != batches[1]
    assert revise(batches[0]).status_code == 409
    for comment in state["comments"]:
        result = send("/comments/" + comment["id"], status="accepted")
    assert "batch" not in result and result["status"] == "approved"
    assert revise(batches[1]).status_code == 409


def test_interrupted_delivery(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(t3, "inspect_thread", lambda tid: {})
    path = tmp_path / "a.png"
    path.write_bytes(img()[1])
    rid = post(client, "", img())["id"]
    t3.bind(rid, path, "owner")
    api = "/api/reviews/" + rid
    client.post(
        api + "/comments",
        json={"version": 1, "page": 1, "text": "a", "box": [0, 0, 0.5, 0.5]},
    ).raise_for_status()

    def interrupted(*args):
        raise RuntimeError("process interrupted")

    monkeypatch.setattr(t3, "deliver", interrupted)
    body = {"version": 1, "notify": True}
    # A hard process exit after the durable write cannot execute exception
    # handlers. The subprocess exits before any external message can be sent.
    result = subprocess.run([sys.executable,"-c", """
import os,sys
from agentreview import agents, server
agents.deliver_with_reason = lambda *args: os._exit(42)
server.submit(sys.argv[1],server.Submission(version=1,notify=True))
""",rid],timeout=8,check=False)
    assert result.returncode==42
    state = client.get(api).json()
    assert state["delivery"] == "sending"
    body["retry"] = state["batch"]
    assert client.post(api + "/submit", json=body).status_code == 409
    from agentreview.server import get, save

    with db(True) as con:
        state = get(con, rid)
        state["sending_at"] -= 91
        save(con, state)
    assert client.get(api).json()["delivery"] == "uncertain"
    # A caught transport failure can be reported immediately. Retrying is
    # always explicit and keeps the exact submitted batch.
    failed=client.post(api+"/submit",json=body).raise_for_status().json()
    assert failed["delivery"]=="uncertain" and failed["batch"]==body["retry"]
    assert "核对" in failed["delivery_error"]
    monkeypatch.setattr(t3, "deliver", lambda *args: "sent")
    assert client.post(api + "/submit", json=body).json()["delivery"] == "sent"

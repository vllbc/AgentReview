"""Recovery at the boundary between transport and a batch-aware consumer."""

import json
import subprocess
import sys
import uuid

import pytest
from test_safety import shot
from test_service import running  # noqa: F401

from agentreview import client, desktop, live, server, t3, work


@pytest.fixture
def transport(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    sent = []

    def command(*args, **kwargs):
        if args[1] == "show":
            return json.dumps(
                {"thread": {"threadId": args[2], "pendingRequestCount": 0}}
            )
        sent.append(args[3])
        raise subprocess.TimeoutExpired("send", 1)

    monkeypatch.setattr(t3, "command", command)
    return sent


def submission(**extra):
    return {
        "request_id": uuid.uuid4().hex,
        "target": "test",
        "items": [shot(target="test", **extra)],
    }


@pytest.mark.parametrize("action", ["claim", "progress"])
def test_batch_activity_confirms_uncertain_transport(transport, action):
    request = submission()
    reply = desktop.send(request, "test")
    rid, batch = reply["id"], reply["batch"]
    assert reply["delivery"] == "uncertain"
    note = server.feedback(rid)["comments"][0]
    assert client.history()["items"][0]["delivery"] == "uncertain"
    if action == "claim":
        work.claim(rid, batch, "worker")
    else:
        live.report_progress(rid, batch, note["id"], "working")
    item = client.history()["items"][0]
    assert item["delivery"] == "received" and not item["delivery_error"]
    assert desktop.send(request, "test")["delivery"] == "received"
    assert len(transport) == 1


@pytest.mark.parametrize("action", ["progress", "done"])
def test_fast_receiver_wins_over_late_transport_error(transport, monkeypatch, action):
    def receive(target, state, batch):
        if action == "progress":
            live.report_progress(
                state["id"], batch, state["comments"][0]["id"], "received"
            )
        else:
            live.complete(state["id"], batch, "desktop")
        return "uncertain", "timeout after dispatch"

    monkeypatch.setattr(desktop.agents, "deliver_with_reason", receive)
    request = submission()
    reply = desktop.send(request, "test")
    assert reply["delivery"] == "received" and not reply.get("delivery_error")
    assert desktop.send(request, "test")["delivery"] == "received"
    item = client.history()["items"][0]
    assert not item["delivery_error"]
    assert item["completed"] == (action == "done")


def test_only_exact_cli_read_acknowledges_and_disables_blind_retry(transport, running):  # noqa: F811
    request = submission()
    reply = desktop.send(request, "test")
    rid, batch = reply["id"], reply["batch"]
    cmd = [sys.executable, "-I", "-m", "agentreview.cli", "feedback", rid]
    assert json.loads(subprocess.check_output(cmd))["delivery"] == "uncertain"
    stale = subprocess.run(
        [*cmd, "--batch", uuid.uuid4().hex],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert stale.returncode and "批次" in stale.stderr and not stale.stdout
    assert server.feedback(rid)["delivery"] == "uncertain"
    for _ in range(2):
        result = json.loads(subprocess.check_output([*cmd, "--batch", batch]))
        assert result["delivery"] == "received" and result["comments"][0]["crop_path"]
    events = [e["action"] for e in work.activity(rid)["events"]]
    assert events.count("delivery_received") == 1
    assert f"feedback {rid} --batch {batch}" in transport[0]
    assert "review_get_feedback" in transport[0]
    assert (
        desktop.receipts([request])["receipts"][request["request_id"]]["delivery"]
        == "received"
    )
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="409"):
        server.submit(rid, server.Submission(version=1, notify=True, retry=batch))
    assert len(transport) == 1


def test_process_exit_during_bound_dispatch_keeps_the_exact_receipt(transport):
    rid = live.create_native_web("https://example.org", "test")
    request = submission(review_context={"review_id": rid, "version": 1, "kind": "web"})
    # Hard exit at the first external operation after commit. No finally runs.
    worker = """
import json, os, sys
from agentreview import agents, desktop
agents.deliver_with_reason = lambda *args: os._exit(42)
desktop.send(json.load(sys.stdin), "test")
"""
    run = subprocess.run(
        [sys.executable, "-I", "-c", worker],
        input=json.dumps(request),
        text=True,
        timeout=10,
        check=False,
    )
    assert run.returncode == 42
    fb = server.feedback(rid)
    receipt = desktop.receipts([request])["receipts"][request["request_id"]]
    assert receipt.get("batch") == fb["batch"] and receipt["delivery"] == "sending"
    live.report_progress(rid, fb["batch"], fb["comments"][0]["id"], "received")
    retry = desktop.send(request, "test")
    assert retry["recovered"] and retry["delivery"] == "received"
    assert "[AgentReview Web]" in retry["message"]
    assert not transport and len(server.feedback(rid)["comments"]) == 1


@pytest.mark.parametrize("manual", [True, False])
def test_copy_from_bound_dock_stays_local(transport, manual):
    rid = live.create_native_web("https://example.org", "test")
    ctx = {"review_id": rid, "version": 1, "kind": "web"}
    request = submission(review_context=ctx)
    request["target"] = request["items"][0]["target"] = ""
    result = desktop.send(dict(request, manual_only=manual, copy_markdown=True), None)
    assert result["delivery"] == "local" and result["markdown"]
    assert not transport and not server.feedback(rid)["comments"]


def test_busy_document_keeps_unsubmitted_items_out_of_the_review(
    transport, tmp_path, monkeypatch
):
    from fastapi import HTTPException

    rid = live.create_native_web("https://example.org", "test")
    ctx = {"review_id": rid, "version": 1, "kind": "web"}
    first = desktop.send(submission(review_context=ctx), "test")
    claim = work.claim(rid, first["batch"], "busy")
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"test clip")
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    second = submission(review_context=ctx)
    second["items"][0]["text"] = "new idea"
    second["items"].append(
        {"video_path": str(clip), "target": "test", "review_context": ctx}
    )
    with pytest.raises((HTTPException, ValueError), match="领取"):
        desktop.send(second, "test")
    feedback = server.feedback(rid)
    assert [c["text"] for c in feedback["comments"]] == ["check"] and not feedback[
        "recordings"
    ]
    assert not list((tmp_path / "artifacts" / rid).rglob("*.mov"))
    work.handback(rid, first["batch"], claim["ticket"])
    assert len(transport) == 1


def test_reconnected_inbox_retries_original_batch_not_current_selection(transport):
    from concurrent.futures import ThreadPoolExecutor

    from test_inbox import wait_online

    from agentreview import agents, inbox

    sid = uuid.uuid4().hex
    target = json.dumps({"agent": "inbox", "name": "receiver", "session_id": sid})
    request = {
        "request_id": uuid.uuid4().hex,
        "target": target,
        "items": [shot(target=target)],
    }
    first = desktop.send(request, target)
    assert first["delivery"] == "blocked"
    agents.configure("manual")
    item = client.history()["items"][0]
    retry = {
        "client": "retry_delivery",
        "id": first["id"],
        "batch": first["batch"],
        "revision": item["revision"],
        "target": "different",
    }
    with ThreadPoolExecutor() as pool:
        waiter = pool.submit(inbox.listen, "back", 2, sid)
        wait_online()
        second = client.request(retry)
        assert second["delivery"] == "sent" and second["batch"] == first["batch"]
        assert first["batch"] in waiter.result()["message"]
    assert not transport and agents.resolve() is None
    assert desktop.send(request, target)["delivery"] == "sent"
    with pytest.raises(ValueError, match="刷新"):
        client.request(retry)


def test_retry_requires_confirmation_and_is_cancelled_on_late_receipt(transport):
    first = desktop.send(submission(), "test")
    item = client.history()["items"][0]
    retry = {
        "client": "retry_delivery",
        "id": first["id"],
        "batch": first["batch"],
        "revision": item["revision"],
    }
    with pytest.raises(ValueError, match="核对"):
        client.request(retry)
    live.report_progress(
        first["id"], first["batch"], item["entries"][0]["comment_id"], "received"
    )
    with pytest.raises(ValueError, match="刷新"):
        client.request(dict(retry, confirmed=True))
    assert len(transport) == 1


def test_offline_at_submit_preserves_a_retryable_batch(transport, monkeypatch):
    initial = t3.command

    def offline(*args, **kwargs):
        raise FileNotFoundError("offline")

    monkeypatch.setattr(t3, "command", offline)
    request = submission()
    reply = desktop.send(request, "test")
    assert reply["delivery"] == "blocked" and not transport
    item = client.history()["items"][0]
    monkeypatch.setattr(t3, "command", initial)
    second = client.request(
        {
            "client": "retry_delivery",
            "id": reply["id"],
            "batch": reply["batch"],
            "revision": item["revision"],
        }
    )
    assert second["batch"] == reply["batch"] and len(transport) == 1


@pytest.mark.parametrize("case", ["wrong", "deleted", "transfer", "mixed"])
def test_changed_document_destination_never_becomes_a_standalone_send(transport, case):
    rid = live.create_native_web("https://example.org", "test")
    request = submission(review_context={"review_id": rid, "version": 1, "kind": "web"})
    if case == "deleted":
        request["items"][0]["review_context"]["review_id"] = uuid.uuid4().hex
    if case == "transfer":
        with server.db(True) as con:
            state = server.get(con, rid)
            state["status"] = "transferred"
            server.save(con, state)
    if case == "mixed":
        request["items"].append(shot(target="test"))
    if case == "wrong":
        request["target"] = request["items"][0]["target"] = "wrong"
    with pytest.raises(ValueError, match="审阅|接收"):
        desktop.send(request, request["target"])
    assert not transport and not server.feedback(rid)["comments"]


def test_receipt_notification_follows_commit_and_is_idempotent(transport, monkeypatch):
    from agentreview import deliverable

    reply = desktop.send(submission(), "test")
    rid, batch = reply["id"], reply["batch"]
    events = []
    monkeypatch.setattr(
        deliverable,
        "post_native_notification",
        lambda name: events.append((name, server.feedback(rid)["delivery"])),
    )
    work.acknowledge(rid, batch)
    work.acknowledge(rid, batch)
    assert events == [("local.agentreview.activity", "received")]


@pytest.mark.parametrize("managed", [True, False])
def test_unlinked_document_copy_recovers_the_same_selection(transport, managed):
    import base64
    import io

    from fastapi import UploadFile

    doc = server.add(
        UploadFile(io.BytesIO(base64.b64decode(shot()["png"])), filename="sample.png"),
        managed=managed,
    )
    rid = doc["id"]
    ctx = {"review_id": rid, "version": 1, "kind": "file"}
    request = {
        "copy_markdown": True,
        "request_id": uuid.uuid4().hex,
        "target": "",
        "items": [shot(review_context=ctx, text="只复制这条意见", target="")],
    }
    first = desktop.send(request, None)
    assert first["delivery"] == "local" and first["batch"]
    assert (first["id"] == rid) is managed
    retry = desktop.send(request, None)
    assert retry["recovered"] and retry["batch"] == first["batch"]
    assert "只复制这条意见" in retry["markdown"]
    assert len(server.feedback(first["id"])["comments"]) == 1
    assert not transport


def test_recovered_clipboard_does_not_include_previous_notes(transport):
    rid = live.create_native_web("https://example.org", None)
    ctx = {"review_id": rid, "version": 1, "kind": "web"}

    def local(text):
        return {
            "copy_markdown": True,
            "request_id": uuid.uuid4().hex,
            "target": "",
            "items": [shot(review_context=ctx, text=text, target="")],
        }

    older = local("甲方内部手稿")
    latest = local("乙方只看这一条")
    a, b = desktop.send(older, None), desktop.send(latest, None)
    assert a["id"] == b["id"] == rid and a["batch"] != b["batch"]
    recovered = desktop.send(latest, None)
    assert recovered["recovered"] and recovered["batch"] == b["batch"]
    for message in [b["markdown"], recovered["markdown"]]:
        assert "乙方只看这一条" in message and "甲方内部手稿" not in message
    with pytest.raises(ValueError, match="更新"):
        desktop.send(older, None)
    assert not transport

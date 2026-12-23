"""Recent selections must revalidate, and two new chats in one folder must not collide."""
import json

import pytest

from agentreview import agents, client, discovery, terminal_bridge


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path/"settings"))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    monkeypatch.setattr(agents,"installed",lambda name:"/bin/sh")
    root=tmp_path/"app"
    root.mkdir()
    return root


def test_new_conversations_do_not_reset_one_another_on_reselection(project):
    create={"client":"bind","agent":"claude","folder":str(project),"session":""}
    a=client.request(create)
    a_cfg=json.loads(a["target"])
    turn=agents.record_turn(a_cfg,"worker-a")
    b=client.request(create)
    assert b["target"]!=a["target"] and b["label"]!=a["label"]
    b_cfg=json.loads(b["target"])
    assert agents.get_session(b_cfg)["turns"]==0
    assert agents.get_session(a_cfg)==turn
    agents.record_turn(b_cfg,"worker-b")
    reply=client.request({"client":"bind_recent","target":a["target"]})
    assert reply["target"]==a["target"]==agents.resolve()
    assert agents.get_session(a_cfg)==turn
    assert agents.get_session(b_cfg)["session_id"]=="worker-b"
    assert client.request({"client":"bind_recent","target":""})["target"]==""
    assert agents.resolve() is None


def test_recent_target_metadata_is_not_allowed_to_change_destination(project,monkeypatch):
    choice=client.request({"client":"bind","agent":"codex","folder":str(project),"session":"chat-id"})
    agents.configure("manual")
    reply=client.request({"client":"bind_recent","target":choice["target"],"agent":"t3","session":"not-this","folder":"/"})
    assert reply["target"]==choice["target"]==agents.resolve()
    assert reply["agent"]=="codex" and reply["session"]=="chat-id"
    assert agents.settings()["project"]==str(project)
    monkeypatch.setattr(agents,"installed",lambda name:"/bin/echo")
    agents.configure("manual")
    with pytest.raises(ValueError,match="变化|重新选择"):
        client.request({"client":"bind_recent","target":choice["target"]})
    assert agents.resolve() is None


def test_t3_uses_current_worktree_and_failed_switch_leaves_previous_default(project,monkeypatch):
    def inspect(tid):
        if tid=="gone":
            raise ValueError("会话已归档")
        return {"threadId":tid,"projectPath":str(project.parent),"worktreePath":str(project)}
    monkeypatch.setattr(discovery.t3,"inspect_thread",inspect)
    assert client.request({"client":"bind_recent","target":"thread-A","folder":str(project.parent)})["target"]=="thread-A"
    assert agents.settings()["project"]==str(project)
    with pytest.raises(ValueError,match="归档"):
        client.request({"client":"bind_recent","target":"gone"})
    assert agents.resolve()=="thread-A"
    with pytest.raises(ValueError):
        client.request({"client":"bind_recent","target":json.dumps({"agent":"inbox","session_id":"gone"})})
    assert agents.resolve()=="thread-A"


def test_recent_terminal_tied_to_original_process(project,monkeypatch):
    monkeypatch.delenv("AGENTREVIEW_NO_LIVE_TERMINAL",raising=False)
    row={"pid":123,"started":234,"tty":"/dev/ttys011","host":"tmux","cwd":str(project)}
    monkeypatch.setattr(terminal_bridge,"_scan_live_procs",lambda *_:[row])
    match=terminal_bridge.list_live_sessions("claude")[0]
    result=client.request({"client":"bind","agent":"claude","folder":str(project),"session":match["id"]})
    agents.configure("manual")
    row["started"]+=1
    with pytest.raises(ValueError,match="重新选择"):
        client.request({"client":"bind_recent","target":result["target"]})
    assert agents.resolve() is None

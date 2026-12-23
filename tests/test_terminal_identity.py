"""Synthetic process and host fixtures. Never interact with a user's terminals."""
import ctypes
import json
import os
import struct

import pytest

from agentreview import agents
from agentreview import terminal_bridge as bridge


@pytest.fixture
def terminals(monkeypatch,tmp_path):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path/"data"))
    monkeypatch.delenv("AGENTREVIEW_NO_LIVE_TERMINAL",raising=False)
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    project=tmp_path/"workspace"
    project.mkdir()
    proc={"tty":"/dev/ttys018","pid":234,"started":876000001,"host":"tmux",
          "cwd":str(project),"argv":["claude","--resume","chat-A"]}
    processes=[proc]
    monkeypatch.setattr(bridge,"_scan_live_procs",lambda agent:[dict(p) for p in processes])
    monkeypatch.setattr(bridge,"TUI_SUBMIT_DELAY_SEC",0)
    monkeypatch.setattr(bridge.shutil,"which",lambda cmd:"/not-a-real-tool/"+cmd)
    monkeypatch.setattr(agents,"installed",lambda agent:"/bin/sh")
    def blocked(*a,**kw):
        pytest.fail("Unexpected external command")
    monkeypatch.setattr(bridge,"_exec_cmd",blocked)
    monkeypatch.setattr(agents.subprocess,"run",blocked)
    return project,processes


@pytest.mark.skipif(os.name!="posix",reason="uses POSIX proc identity")
def test_macos_scan_counts_records_and_rejects_background_and_other_users(monkeypatch,tmp_path):
    class Lib:
        def proc_listallpids(self,arr,size):
            if arr is not None:
                for idx in range(8):
                    arr[idx]=100+idx
            return 8
        def proc_pidinfo(self,pid,kind,_,buffer,size):
            data=bytearray(size)
            struct.pack_into("<I",data,16,100 if pid>100 else 1)
            for offset in (20,28):
                struct.pack_into("<I",data,offset,os.getuid()+(pid==104))
            struct.pack_into("<IIII",data,100,pid,0,100+pid if pid>=104 else 0xffffffff,pid if pid!=105 else 99)
            struct.pack_into("<QQ",data,120,123,6)
            data[64:71]=b"Ghostty" if pid==100 else b"cli-app"
            ctypes.memmove(buffer,bytes(data),size)
            return size
        def devname(self,dev,mode):
            return f"ttys{dev}".encode()
    monkeypatch.setattr(bridge,"_macos_lib",lambda:Lib())
    monkeypatch.setattr(bridge,"_macos_proc_args",lambda lib,pid:["claude"] if pid!=106 else ["zsh"])
    monkeypatch.setattr(bridge,"_macos_proc_cwd",lambda *_:str(tmp_path))
    rows=bridge._scan_macos_live_procs("claude")
    assert [p["pid"] for p in rows]==[107]
    assert rows[0]["host"]=="Ghostty" and rows[0]["started"]==123000006


def test_inexact_title_or_same_project_never_substitutes_for_session(terminals):
    project,processes=terminals
    for argv in (["claude","--resume","chat-AB"],["claude","chat-A"],["claude","--resume","chat-B"]):
        processes[0]["argv"]=argv
        assert not bridge.deliver_live_terminal("claude",str(project),"check",session_id="chat-A")
    processes[0]["argv"]=["claude","--resume","chat-A"]
    processes.append({**processes[0],"pid":235,"tty":"/dev/ttys020"})
    assert not bridge.deliver_live_terminal("claude",str(project),"check",session_id="chat-A")
    assert not bridge.deliver_live_terminal("claude",str(project),"check")


@pytest.mark.parametrize("field,new", [("pid",432),("started",877000001),("host","Kitty"),("tty","/dev/ttys002")])
def test_closed_or_reused_tab_never_picks_another_process(terminals,field,new):
    project,processes=terminals
    row=bridge.list_live_sessions("claude")[0]
    cfg=agents.configure("claude",str(project),session_id=row["id"])
    assert agents.desktop_label(agents.resolve(cfg=cfg)).endswith("ttys018")
    processes[0][field]=new
    with pytest.raises(ValueError,match="重新选择|重新绑定"):
        agents.launch_terminal(cfg,"check")
    with pytest.raises(ValueError,match="重新选择|重新绑定"):
        agents.configure("claude",str(project),session_id=row["id"])


def test_legacy_live_binding_requires_one_explicit_reselection(terminals):
    project,_=terminals
    cfg={"agent":"claude","binary":"/bin/sh","project":str(project),"session_id":"live-tty:/dev/ttys018"}
    with pytest.raises(ValueError,match="重新选择"):
        agents.launch_terminal(cfg,"check")
    assert bridge.list_live_sessions("claude")[0]["id"]!=cfg["session_id"]


@pytest.mark.parametrize("phase",["before","during","unknown","success"])
def test_two_stage_delivery_rechecks_and_never_substitutes_a_second_tab(terminals,monkeypatch,phase):
    project,processes=terminals
    row=bridge.list_live_sessions("claude")[0]
    cfg=agents.configure("claude",str(project),session_id=row["id"])
    calls=[]
    def command(argv,**kw):
        calls.append(argv)
        if "list-panes" in argv:
            if phase=="before":
                processes[0]["started"]+=10
            return 0,"%5\t/dev/ttys018\t0\n"
        if "-l" in argv:
            if phase=="during":
                processes[0]["started"]+=10
            return 0,""
        return (-1 if phase=="unknown" else 0),""
    monkeypatch.setattr(bridge,"_exec_cmd",command)
    state={"id":"qa","desktop":True,"version":1}
    delivery,error=agents.deliver_with_reason(json.dumps(cfg),state,"batch")
    assert delivery=={"before":"blocked","during":"uncertain","unknown":"uncertain","success":"sent"}[phase]
    assert sum("-l" in c for c in calls)==(0 if phase=="before" else 1)
    assert sum("Enter" in c for c in calls)==(1 if phase in ("unknown","success") else 0)
    assert not error if phase=="success" else bool(error)


@pytest.mark.parametrize("name",["Unknown","VS Code","Cursor","Warp","",None])
def test_never_probe_alternate_hosts_for_unrecognized_terminals(terminals,name):
    project,processes=terminals
    processes[0]["host"]=name
    assert bridge.list_live_sessions("claude")==[]
    assert not bridge.deliver_live_terminal("claude",str(project),"hi",session_id="chat-A")

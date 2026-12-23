"""Isolated service lifecycle using a fresh loopback port and a private data directory."""
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from agentreview import access, cli, install


@pytest.fixture
def running(tmp_path,monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    home=tmp_path/"owner"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("AGENTREVIEW_HOME",str(home))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME",str(tmp_path/"config"))
    monkeypatch.setenv("AGENTREVIEW_PORT",str(port))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)
    monkeypatch.setattr(cli,"PORT",port)
    monkeypatch.setattr(cli,"BASE",f"http://127.0.0.1:{port}")
    server=subprocess.Popen([sys.executable,"-I","-m","agentreview.cli","serve"])
    try:
        with httpx.Client(base_url=cli.BASE,trust_env=False) as http:
            for _ in range(100):
                try:
                    health=http.get("/api/health").raise_for_status().json()
                    break
                except httpx.ConnectError:
                    time.sleep(.05)
            else:
                pytest.fail("isolated startup failed")
            yield server,port,http,health
    finally:
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=6)


def test_running_service_is_not_a_conflict(running):
    server,port,http,health=running
    assert health["rpc"]==access.RPC_VERSION
    cli.ensure_server()
    status=install.status(port)["server"]
    assert status["running"] and not status["conflict"] and status["reviews"]==0
    assert http.post("/api/client/stop",headers=access.headers(),json={"instance":health.get("instance")}).status_code==403
    assert server.poll() is None


@pytest.mark.skipif(os.name!="posix",reason="POSIX private service")
def test_switching_installations_never_stops_the_other_service(running,tmp_path,monkeypatch):
    server,port,http,_health=running
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path/"other"))
    monkeypatch.setattr(cli.updater,"current_version",lambda:"new")
    with monkeypatch.context() as isolated:
        isolated.setattr(cli.os,"kill",lambda *args:pytest.fail("sent a signal to a different installation"))
        with pytest.raises(ValueError,match="AGENTREVIEW_PORT"):
            cli.ensure_server()
        assert not cli._stop_outdated_server(port)
    assert server.poll() is None and http.get("/api/health").status_code==200
    assert not (tmp_path/"other"/"rpc.key").exists()


@pytest.mark.skipif(os.name!="posix",reason="POSIX private service")
def test_only_current_instance_can_be_stopped(running):
    server,port,_http,health=running
    assert health.get("instance")
    assert not cli._stop_outdated_server(port,expected={**health,"instance":"replaced"})
    assert server.poll() is None
    assert cli._stop_outdated_server(port,expected=health)
    assert server.wait(timeout=4)==0
    with pytest.raises(FileNotFoundError):
        access.socket_path(port)

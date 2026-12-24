import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentreview import agents, discovery, providers, terminal_bridge


def test_unified_identity_is_scoped():
    sid = "12345678-1111-4222-8333-123456789abc"
    history = {"id": sid, "project": "/a", "title": "same"}
    live = {
        **history,
        "id": "tty1",
        "live_tty": "one",
        "title": "running",
        **terminal_bridge._explicit_resume("codex", ["codex", "resume", sid]),
    }
    other = {**history, "project": "/b"}
    hosted = {**history, "source": "t3", "route_agent": "t3"}
    merge = providers.unify_sessions
    rows = merge("codex", [live, history, other, hosted])
    assert len(rows) == 3 and rows[0]["title"] == "same" and rows[0]["id"] == "tty1"
    assert rows[0]["history_id"] == sid
    assert len(merge("codex", [live, {**live, "id": "tty2"}, history])) == 3
    assert not terminal_bridge._explicit_resume("codex", ["codex", "--", "resume", sid])
    hosted.update(id="host", provider_session_id=sid)
    assert merge("codex", [history, hosted, other]) == [hosted, other]
    assert len(merge("agy", [history, {**history, "id": "copy"}])) == 2


def test_codex_warning_and_unknown_failure_never_relaunch(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(agents, "installed", lambda _: "/bin/sh")
    cfg = agents.configure("codex", tmp_path, session_id="session")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[1])
        return subprocess.CompletedProcess(
            cmd,
            len(calls) - 1,
            "",
            "Warning: message was queued, but could not resume thread",
        )

    monkeypatch.setattr(subprocess, "run", run)
    assert agents.launch_terminal(cfg, "one") == "queued"
    assert agents.launch_terminal(cfg, "two") == "uncertain"
    assert calls == ["queue", "queue"]


def test_opencode_current_protocol_and_no_double_post(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "home"))
    project = tmp_path / "中文 project"
    project.mkdir()
    posted = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "data": [
                            {
                                "id": "ses_demo",
                                "title": "example",
                                "location": {"directory": str(project)},
                            }
                        ],
                        "cursor": {},
                    }
                ).encode()
            )

        def do_POST(self):
            posted.append(
                (
                    self.path,
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            self.send_response(200 if len(posted) == 1 else 503)
            self.end_headers()
            self.wfile.write(b"{}")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            monkeypatch.setattr(discovery, "opencode_server_url", lambda: url)
            (row,) = discovery.opencode_live_http_sessions()
            cfg = agents.configure(
                "opencode",
                project,
                session_id=row["id"],
                surface=row["surface"],
                server_url=url,
            )
            assert agents.launch_terminal(cfg, "one") == "queued"
            assert agents.launch_terminal(cfg, "two") == "uncertain"
            with pytest.raises(ValueError):
                agents.launch_terminal({**cfg, "project": str(tmp_path)}, "wrong")
            assert [p for p, _ in posted] == ["/api/session/ses_demo/prompt"] * 2
            assert posted[0][1]["parts"][0]["text"] == "one"
        finally:
            http.shutdown()


@pytest.mark.parametrize("stdout, stderr", [
    ("queued", "connection reset while waiting for reply"),
    ("", "unexpected EOF"),
    ("", "message queued but no active daemon"),
])
def test_unknown_queue_failure_does_not_fall_through_to_second_delivery(tmp_path, monkeypatch, stdout, stderr):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(agents, "installed", lambda _: "/bin/sh")
    cfg = agents.configure("codex", tmp_path, session_id="session")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd[1])
        return subprocess.CompletedProcess(cmd, 1, stdout, stderr)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(terminal_bridge, "deliver_live_terminal", lambda *a, **kw: "simulated")
    assert agents.launch_terminal(cfg, "one") == "uncertain"
    assert calls == ["queue"]

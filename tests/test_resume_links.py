from pathlib import Path

import pytest


def _review(rid, path):
    return {
        "id": rid,
        "name": Path(path).name,
        "version": 1,
        "versions": [{"version": 1, "name": Path(path).name, "pages": 1, "changes": []}],
        "comments": [],
        "status": "draft",
        "linked": True,
        "deliverable": {
            "kind": "file",
            "name": Path(path).name,
            "version": 1,
            "path": str(path),
        },
    }


def test_resume_link_restores_original_binding(tmp_path, monkeypatch):
    from agentreview import agents, deliverable, server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path / "config"))
    (tmp_path / "home").mkdir()
    rid = "a" * 32
    source = tmp_path / "paper.pdf"
    source.write_bytes(b"pdf fixture")
    with server.db(True) as con:
        server.save(con, _review(rid, source))
        con.execute("INSERT INTO bindings(id,thread,path) VALUES(?,?,?)", (rid, "original-thread", str(source)))

    opened = []
    monkeypatch.setattr(deliverable, "open_deliverable", lambda target, **kw: opened.append((target, kw)) or {
        "viewer_mode": "native", "opened_with": "Preview", "opened": True
    })
    monkeypatch.setattr(deliverable, "summon_native_dock", lambda: True)
    monkeypatch.setenv("T3CODE_THREAD_ID", "different-current-thread")
    agents.configure("manual")

    result = deliverable.resume_link(rid)
    assert result["bound_target"] == "original-thread"
    assert opened[0][0] == str(source)
    state = deliverable.get_active_review()
    assert state["target"] == "original-thread"


def test_resume_link_rejects_untrusted_id(tmp_path, monkeypatch):
    from agentreview import deliverable

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "home"))
    with pytest.raises(ValueError, match="无效"):
        deliverable.resume_link("../review")

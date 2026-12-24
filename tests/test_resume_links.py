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


def test_late_revision_cannot_switch_dock_or_reopen_closed_review(tmp_path, monkeypatch):
    from agentreview import deliverable, server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("AGENTREVIEW_NO_NATIVE_OPEN", "1")
    first = _review("a"*32, tmp_path / "a.pdf")
    second = _review("b"*32, tmp_path / "b.pdf")
    with server.db(True) as con:
        for review, target in [(first, "agent-one"), (second, "agent-two")]:
            server.save(con, review)
            con.execute("INSERT INTO bindings VALUES(?,?,1,?)", (review["id"], target, review["deliverable"]["path"]))
    deliverable.set_active_review(second["id"], name="b.pdf", target="agent-two", linked=True, summon=False)
    deliverable.notify_revision(first, deliverable_path=str(tmp_path / "new-a.pdf"))
    current = deliverable.get_active_review()
    assert (current["review_id"], current["target"]) == (second["id"], "agent-two")
    assert current["deliverable_path"] == str(tmp_path / "b.pdf")
    deliverable.clear_active_review(second["id"])
    deliverable.notify_revision(second)
    assert deliverable.get_active_review() is None


def test_stale_exit_or_edit_cannot_replace_a_new_selection(tmp_path, monkeypatch):
    from agentreview import deliverable, server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    first = _review("c" * 32, tmp_path / "a.pdf")
    with server.db(True) as con:
        server.save(con, first)
        con.execute("INSERT INTO bindings VALUES(?,?,1,?)", (first["id"], "bound-one", first["deliverable"]["path"]))
    before = deliverable.set_active_review(first["id"], name="a.pdf", version=2, target="outdated", linked=True, summon=False)
    assert deliverable.get_active_review()["target"] == "bound-one"
    assert not deliverable.notify_revision(first)
    after = deliverable.set_active_review("d" * 32, name="b.pdf", summon=False)
    assert not deliverable._write_state(None, expected=before)
    assert not deliverable._write_state(before, expected=before)
    assert deliverable._read_state() == after


def test_failed_open_preserves_active_review(tmp_path, monkeypatch):
    from agentreview import cli, deliverable, live, server

    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(cli, "ensure_server", lambda: None)
    monkeypatch.setattr(cli.agents, "resolve_caller", lambda **kw: None)
    monkeypatch.setattr(deliverable, "open_deliverable", lambda *a, **kw: {"opened": False})
    monkeypatch.setattr(live, "create_native_web", lambda *a, **kw: pytest.fail("orphan review"))
    rid = "e" * 32
    source = tmp_path / "paper.pdf"
    source.write_bytes(b"pdf fixture")
    with server.db(True) as con:
        server.save(con, _review(rid, source))
    deliverable.set_active_review(rid, name=source.name, summon=False)
    before = deliverable.get_active_review()
    with pytest.raises(ValueError, match="无法用系统应用打开"):
        cli.launch_web("https://example.org")
    assert deliverable.get_active_review() == before
    with pytest.raises(ValueError, match="无法用系统应用打开"):
        deliverable.reopen_active_review(rid)
    deliverable.set_active_review(rid, name="Web", kind="web", deliverable_url="https://example.org", summon=False)
    with pytest.raises(ValueError, match="无法用系统应用打开"):
        deliverable.reopen_active_review(rid)

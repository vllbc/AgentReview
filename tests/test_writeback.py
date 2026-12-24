from io import BytesIO
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile

from agentreview import deliverable, revisions, server


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(deliverable, "notify_revision", lambda *a, **k: None)
    path = tmp_path / "项目.py"
    path.write_bytes(b"x=0")
    return path


def send(path, content, base=None, **opts):
    return server.add(
        UploadFile(BytesIO(content), filename=path.name),
        source_path=str(path),
        local=True,
        managed=not base,
        allow_native_fallback=True,
        rid=base and base["id"],
        version=base and base["version"],
        **opts,
    )


def change(s, action):
    return revisions.change(s["id"], s["version"], action, s["file_policy"])[
        "file_policy"
    ]


def test_apply_restore_and_reapply(project):
    original = send(project, project.read_bytes())
    revised = send(project.parent / "temp.py", b"x=1", original)
    assert project.read_bytes() == b"x=0"
    revised["file_policy"] = change(revised, "apply")
    assert project.read_bytes() == b"x=1"
    revised["file_policy"] = change(revised, "restore")
    assert project.read_bytes() == b"x=0"
    change(revised, "apply")
    assert project.read_bytes() == b"x=1"
    with pytest.raises(HTTPException):
        change(revised, "apply")


def test_repeated_auto_and_conflict(project):
    original = send(project, project.read_bytes())
    change(original, "auto")
    temp = project.parent / "temp.py"
    second = send(temp, b"x=1", original)
    third = send(temp, b"x=2", second)
    assert project.read_bytes() == b"x=2"
    assert third["deliverable"]["path"] == str(project)
    project.write_bytes(b"manual")
    with pytest.raises(HTTPException):
        change(third, "restore")
    with pytest.raises(HTTPException):
        send(temp, b"x=3", third)
    assert project.read_bytes() == b"manual"
    project.write_bytes(b"x=2")
    change(third, "restore")
    assert project.read_bytes() == b"x=1"


def test_no_write_on_db_failure(project, monkeypatch):
    original = send(project, project.read_bytes())

    def fail(*a):
        raise OSError("disk full")

    monkeypatch.setattr(server, "save", fail)
    with pytest.raises(HTTPException):
        send(project.parent / "temp.py", b"x=2", original, overwrite=True)
    assert project.read_bytes() == b"x=0"
    with server.db() as con:
        assert server.get(con, original["id"])["version"] == 1


def test_external_link_or_modified_snapshot(project):
    original = send(project, project.read_bytes())
    other = project.parent / "other"
    other.hardlink_to(project)
    with pytest.raises(HTTPException):
        change(original, "auto")
    other.unlink()
    Path(original["deliverable"]["snapshot_path"]).write_bytes(b"x=9")
    with pytest.raises(HTTPException):
        change(original, "auto")


def test_adopt_old_file_requires_matching_contents(project):
    original = send(project, project.read_bytes())
    revised = send(project.parent / "draft.py", b"x=2", original)
    rid = revised["id"]
    with server.db(True) as con:
        revised.pop("file_policy")
        for meta in revised["versions"]:
            meta.pop("snapshot_digest")
        server.save(con, revised)
    project.write_bytes(b"unrelated")
    with pytest.raises(HTTPException):
        revisions.register(rid, 2, str(project))
    project.write_bytes(b"x=0")
    revisions.register(rid, 2, str(project))
    with server.db() as con:
        current = server.get(con, rid)
    assert not current["file_policy"]["auto"]
    current["file_policy"] = change(current, "apply")
    assert project.read_bytes() == b"x=2"
    change(current, "restore")
    assert project.read_bytes() == b"x=0"


def test_manual_review_without_window_or_page(project):
    from agentreview import verify

    original = send(project, project.read_bytes())
    cid = "f" * 32
    with server.db(True) as con:
        original["comments"] = [
            {
                "id": cid,
                "text": "change value",
                "version": 1,
                "page": 1,
                "box": [0, 0, 1, 1],
                "desktop_capture": {"minimal": True},
                "status": "open",
            }
        ]
        server.save(con, original)
    revised = send(project.parent / "update.py", b"x=1", original)
    rid = revised["id"]
    assert "auto_report" not in verify.pending_verification(review_id=rid)
    with pytest.raises(ValueError):
        verify.accept_verification(rid, cid, version=1)
    assert verify.accept_verification(rid, cid, version=2)["ok"]
    assert verify.pending_verification(review_id=rid) is None


def test_reopen_real_file_after_apply_undo_and_cleanup(project):
    original = send(project, project.read_bytes())
    temp = project.parent / "temp.py"
    temp.write_bytes(b"x=1")
    revised = send(temp, temp.read_bytes(), original)
    assert deliverable.resolve_review_file(revised) == str(temp)
    temp.unlink()
    assert (
        deliverable.resolve_review_file(revised)
        == revised["deliverable"]["snapshot_path"]
    )
    for action in ("apply", "restore", "apply"):
        change(revised, action)
        with server.db() as con:
            revised = server.get(con, revised["id"])
        assert deliverable.resolve_review_file(revised) == str(project)
        assert project.read_bytes() == (b"x=0" if action == "restore" else b"x=1")


def test_history_open_uses_exact_file_without_switching_session(project, monkeypatch):
    from agentreview import client

    original = send(project, project.read_bytes())
    change(original, "auto")
    revised = send(project.parent / "tmp.py", b"x=1", original)
    opened = []
    monkeypatch.setattr(
        deliverable, "open_deliverable", lambda path, **kw: opened.append(path) or {"opened": True}
    )
    req = {"client": "reopen_review", "id": revised["id"], "version": 2}
    assert not client.request(req)["snapshot_only"]
    with pytest.raises(HTTPException):
        client.request({**req, "version": 1})
    assert opened == [str(project)]
    assert not deliverable.active_review_path().exists()

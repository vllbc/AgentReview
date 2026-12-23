"""History, automatic cleanup and confirmation must agree on the exact scope."""
import json
import os
import subprocess
import sys
import time

import pytest
from test_safety import shot

from agentreview import client, desktop, server, work


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)


def add(project=None,age=60):
    rid=desktop.send(shot(),None)["id"]
    with server.db(True) as con:
        s=server.get(con,rid)
        s["comments"][0]["created"]=time.time()-86400*age
        if project:
            s["project"]=str(project.resolve())
        server.save(con,s)
    return rid


def test_cli_dry_run_covers_protections_and_orphans(tmp_path):
    expired=add()
    active=add()
    lease=work.claim(active,server.review(active)["batch"],"QA")
    orphan=tmp_path/"artifacts"/("b"*32)
    orphan.mkdir()
    (orphan/"old.png").write_bytes(b"old")
    preview=json.loads(subprocess.check_output(
        [sys.executable,"-m","agentreview.cli","prune","--dry-run","--all"],
        env=os.environ.copy(),text=True,timeout=10))
    assert preview["would_delete"]==1 and preview["protected"]==1
    assert preview["orphan_count"]==1 and preview["file_count"]>=2
    assert (orphan/"old.png").exists() and server.review(expired)
    assert lease["ticket"] not in json.dumps(preview)
    result=client.request({"client":"prune_history","clear_all":True,"snapshot":preview["snapshot"]})
    assert result["deleted"]==1 and result["protected"]==1
    assert not orphan.exists() and server.feedback(active)["comments"]


def test_stale_preview_and_history_cannot_delete_new_or_updated_records(tmp_path):
    rid=add()
    command={"client":"prune_history","clear_all":True}
    preview=client.request(dict(command,dry_run=True))
    first=client.history()["items"][0]
    add()
    with pytest.raises(ValueError,match="重新预览"):
        client.request(dict(command,snapshot=preview["snapshot"]))
    assert server.storage_stats()["review_count"]==2
    with server.db(True) as con:
        s=server.get(con,rid)
        work.event(s,"question",text="please confirm")
        server.save(con,s)
    with pytest.raises(ValueError,match="刷新"):
        client.request({"client":"delete_history","id":rid,"revision":first["revision"]})
    assert server.review(rid)["activity"][-1]["action"]=="question"


def test_retention_preview_does_not_change_settings_or_destroy_new_work(tmp_path):
    rid=add(age=15)
    settings={"client":"set_retention","days":7}
    preview=client.request(dict(settings,dry_run=True))
    assert preview["would_delete"]==1
    assert server.retention_config()["days"]==30
    with server.db(True) as con:
        s=server.get(con,rid)
        s["pending_verify"]=True
        server.save(con,s)
    with pytest.raises(ValueError,match="重新预览"):
        client.request(dict(settings,snapshot=preview["snapshot"]))
    assert server.retention_config()["days"]==30
    assert client.request(settings)["protected"]==1
    assert client.history()["items"][0]["retention"]["state"]=="pending"
    assert server.review(rid)


def test_never_and_new_retention_reflect_immediately_in_history(tmp_path):
    add(age=1)
    assert client.history()["items"][0]["retention"]["state"]=="scheduled"
    client.request({"client":"set_retention","days":0})
    assert client.history()["items"][0]["retention"]["state"]=="keep"
    server.set_retention_days(90)
    deadline=client.history()["items"][0]["retention"]["eligible_at"]
    assert abs(deadline-time.time()-89*86400)<10


def test_project_cleanup_protects_active_and_skips_unrelated_artifacts(tmp_path):
    project=tmp_path/"项目 和 空格"
    add(project)
    other=add(tmp_path/"other")
    active=add(project)
    work.claim(active,server.review(active)["batch"],"QA")
    extra=tmp_path/"artifacts"/("c"*32)
    extra.mkdir()
    command={"client":"prune_history","clear_all":True,"project":str(project)}
    preview=client.request(dict(command,dry_run=True))
    assert preview["would_delete"]==1 and preview["protected"]==1 and preview["orphan_count"]==0
    assert client.request(dict(command,snapshot=preview["snapshot"]))["deleted"]==1
    assert extra.is_dir() and server.review(other) and server.review(active)

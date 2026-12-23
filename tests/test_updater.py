import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentreview import client as client_mod
from agentreview import updater


def test_parse_version_ordering():
    assert updater.parse_version("v0.4.2") > updater.parse_version("0.4.1")
    assert updater.parse_version("0.10.0") > updater.parse_version("0.4.9")
    assert updater.parse_version("0.4.1") > updater.parse_version("0.4.1b1")
    assert updater.parse_version("0.4.1rc1") > updater.parse_version("0.4.1b2")
    assert updater.parse_version("v0.4.1") == updater.parse_version("0.4.1")


def test_check_update_caches_and_force_refreshes(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "current_version", lambda: "0.4.1")
    calls = []

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "tag_name": "v0.4.2",
                "html_url": "https://github.com/vllbc/AgentReview/releases/tag/v0.4.2",
                "body": "Bug fixes and improvements",
                "published_at": "2026-12-25T00:00:00Z",
            }

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            calls.append(url)
            return FakeResp()

    monkeypatch.setattr(updater.httpx, "Client", FakeClient)

    first = updater.check_update(force=False, repo="vllbc/AgentReview")
    assert first["has_update"] is True
    assert first["latest"] == "0.4.2"
    assert first["cached"] is False
    assert len(calls) == 1

    # Second call within TTL hits cache without network
    second = updater.check_update(force=False, repo="vllbc/AgentReview")
    assert second["has_update"] is True
    assert second["cached"] is True
    assert len(calls) == 1

    # Force bypasses cache
    third = updater.check_update(force=True, repo="vllbc/AgentReview")
    assert third["cached"] is False
    assert len(calls) == 2

    # Client IPC route works
    ipc = client_mod.request({"client": "check_update", "force": False})
    assert ipc["latest"] == "0.4.2"


def test_check_update_handles_404_gracefully(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))

    class Fake404:
        status_code = 404

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            return Fake404()

    monkeypatch.setattr(updater.httpx, "Client", FakeClient)
    res = updater.check_update(force=True, repo="vllbc/AgentReview")
    assert res["has_update"] is False
    assert "error" in res


def test_check_update_rate_limit_falls_back_to_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "current_version", lambda: "0.4.1")

    class FakeResp:
        def __init__(self, status_code, headers=None):
            self.status_code = status_code
            self.headers = headers or {}

    class FakeClient:
        def __init__(self, follow_redirects=True, **kwargs):
            self.follow_redirects = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            if "api.github.com" in url:
                return FakeResp(403)
            return FakeResp(
                302,
                {"location": "https://github.com/vllbc/AgentReview/releases/tag/v0.5.0"},
            )

    monkeypatch.setattr(updater.httpx, "Client", FakeClient)
    res = updater.check_update(force=True, repo="vllbc/AgentReview")
    assert res["has_update"] is True
    assert res["latest"] == "0.5.0"
    assert res["release_url"].endswith("/releases/tag/v0.5.0")


def test_apply_update_rejects_bad_tag_and_dirty_repo(monkeypatch):
    with pytest.raises(ValueError, match="非法版本标签"):
        updater.apply_update("v1.0.0; rm -rf /")

    monkeypatch.setattr(
        updater,
        "detect_install",
        lambda: {
            "install_kind": "git_checkout",
            "repo_dir": "/tmp/fake-repo",
            "dirty": True,
            "can_auto_update": False,
        },
    )
    with pytest.raises(RuntimeError, match="未提交修改"):
        updater.apply_update("v0.4.2")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "releases"
    root.mkdir()
    def git(*args):
        return updater._git(root,*args)
    git("init","-b","main")
    git("config","user.email","qa@example.invalid")
    git("config","user.name","AgentReview QA")
    git("config","commit.gpgsign","false")
    (root / ".gitignore").write_text(".venv/\n")
    for version in ("0.4.1","0.4.2","0.4.3"):
        (root / "pyproject.toml").write_text(f'[project]\nname="agentreview-local"\nversion="{version}"\n')
        git("add",".")
        git("commit","-m",version)
        git("tag","v"+version)
    clone = tmp_path / "test checkout"
    subprocess.run(["git","clone","--depth","1","--branch","v0.4.1",root.as_uri(),str(clone)],check=True,capture_output=True)
    env = clone / ".venv"
    py = env / ("Scripts/python.exe" if sys.platform=="win32" else "bin/python")
    py.parent.mkdir(parents=True)
    py.write_text("original")
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path / "home"))
    monkeypatch.setattr(updater,"detect_install",lambda: {"install_kind":"git_checkout","repo_dir":str(clone),"dirty":False})
    monkeypatch.setattr(updater,"current_version",lambda:"0.4.1")
    monkeypatch.setattr(updater.sys,"prefix",str(env))
    monkeypatch.setattr(updater,"_check_origin",lambda repo, slug: None)
    monkeypatch.setattr(updater,"_installed_extras",lambda:["docs","web"])
    return clone,py


@pytest.mark.parametrize("fail",["sync","compile",None])
def test_exact_release_and_recovery(checkout,monkeypatch,fail):
    clone, py = checkout
    def sync(repo,extras,python):
        assert extras == ["docs","web"] and python == py
        assert '0.4.2' in (clone/"pyproject.toml").read_text()
        py.write_text("new")
        if fail=="sync":
            raise OSError("no space")
    def verify(python, version, extras):
        assert version=="0.4.2"
        if fail=="compile":
            raise RuntimeError("signature")
        return True
    monkeypatch.setattr(updater,"_sync_checkout",sync)
    monkeypatch.setattr(updater,"_check_new_install",verify)
    if fail:
        with pytest.raises(RuntimeError,match="已恢复"):
            updater.apply_update("v0.4.2")
        assert py.read_text()=="original"
        assert '0.4.1' in (clone / "pyproject.toml").read_text()
    else:
        result = updater.apply_update("v0.4.2")
        assert result["rebuilt_app"] and result["retained_extras"]==["docs","web"]
        assert py.read_text()=="new"
        assert '0.4.2' in (clone/"pyproject.toml").read_text()
    assert not list(clone.parent.glob(".agentreview-rollback-*"))


def test_unexpected_origin_rejected(tmp_path,monkeypatch):
    monkeypatch.setattr(updater,"_git",lambda *args:"https://github.com/user/other.git")
    with pytest.raises(RuntimeError,match="更新源"):
        updater._check_origin(tmp_path,"vllbc/AgentReview")


def test_update_lock(monkeypatch,tmp_path):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    with updater._update_lock(), pytest.raises(RuntimeError,match="其他更新"):
        updater.apply_update("v1.0.0")


def test_uv_tool_and_checkout_keep_optional_modules(monkeypatch,tmp_path):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.setattr(updater,"current_version",lambda:"0.4.1")
    monkeypatch.setattr(updater,"detect_install",lambda: {"install_kind":"uv_tool"})
    monkeypatch.setattr(updater,"_installed_extras",lambda:["docs","web"])
    monkeypatch.setattr(updater.install,"_find_uv_binary",lambda:"/usr/bin/uv")
    calls=[]
    def run(cmd,**kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0,stdout="",stderr="")
    monkeypatch.setattr(updater.subprocess,"run",run)
    monkeypatch.setattr(updater,"_check_new_install",lambda *args:False)
    cache=tmp_path/"update_cache.json"
    cache.write_text(json.dumps({"latest":"0.4.3"}))
    assert updater.apply_update("v0.4.3")["ok"] and not cache.exists()
    assert calls[0][:4]==["/usr/bin/uv","tool","install","--force"]
    assert "[docs,web]" in calls[0][4] and calls[0][4].endswith("@v0.4.3")
    updater._sync_checkout(tmp_path,["docs","web"],Path(sys.executable))
    assert calls[-1][1:8]==["sync","--frozen","--no-dev","--extra","docs","--extra","web"]

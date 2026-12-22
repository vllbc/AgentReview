import json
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


def test_apply_update_git_checkout_and_uv_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(updater, "current_version", lambda: "0.4.1")
    monkeypatch.setattr(updater.sys, "platform", "linux")
    ran = []

    def fake_run(cmd, **kwargs):
        ran.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    monkeypatch.setattr(updater.shutil, "which", lambda name: f"/usr/bin/{name}")

    # 1. Clean git checkout path
    monkeypatch.setattr(
        updater,
        "detect_install",
        lambda: {
            "install_kind": "git_checkout",
            "repo_dir": str(tmp_path),
            "dirty": False,
            "can_auto_update": True,
        },
    )
    res = updater.apply_update("v0.4.2")
    assert res["ok"] is True and res["updated_to"] == "0.4.2"
    assert any("fetch" in c for c in ran)
    assert any("pull" in c for c in ran)
    assert any("sync" in c for c in ran)

    # 2. uv tool path
    ran.clear()
    monkeypatch.setattr(
        updater,
        "detect_install",
        lambda: {
            "install_kind": "uv_tool",
            "repo_dir": "",
            "dirty": False,
            "can_auto_update": True,
        },
    )
    res2 = updater.apply_update("v0.4.3")
    assert res2["ok"] is True and res2["updated_to"] == "0.4.3"
    assert ran[0][:4] == ["/usr/bin/uv", "tool", "install", "--force"]
    assert ran[0][4].endswith("@v0.4.3")

    # Verify cache file was cleaned up if present
    cache = tmp_path / "update_cache.json"
    cache.write_text(json.dumps({"latest": "0.4.3"}), encoding="utf-8")
    updater.apply_update("v0.4.3")
    assert not cache.exists()

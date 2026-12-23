"""Installation boundary tests. No real processes, system apps or configuration."""
import json
import os
import plistlib
from pathlib import Path

import pytest

from agentreview import install


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))


@pytest.mark.parametrize("mode", ["file", "dir", "broken"])
def test_linked_skill_is_not_a_writable_install_destination(tmp_path, mode):
    repo = tmp_path / "project"
    repo.mkdir()
    source = repo / "SKILL.md"
    source.write_text("personal notes")
    dest = tmp_path / ".agents/skills/agentreview"
    dest.parent.mkdir(parents=True)
    if mode == "file":
        dest.mkdir()
        (dest / "SKILL.md").symlink_to(source)
    else:
        dest.symlink_to(repo if mode == "dir" else tmp_path / "unavailable")
    install.install("skill")
    assert source.read_text() == "personal notes"
    assert not (tmp_path / "unavailable").exists()
    preview = install.disconnect("skill", dry_run=True)
    assert preview["actions"][0]["changed"]
    assert dest.is_symlink() or (dest / "SKILL.md").is_symlink()
    install.disconnect("skill")
    assert not os.path.lexists(dest)
    assert source.read_text() == "personal notes"


def test_bad_config_never_leaves_half_an_install(tmp_path):
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini/settings.json").write_text("{")
    with pytest.raises(ValueError):
        install.install("all")
    assert not (tmp_path / ".agents/skills/agentreview/SKILL.md").exists()
    assert not (tmp_path / ".claude.json").exists()


def test_uninstall_does_not_follow_data_link_or_delete_siblings(tmp_path, monkeypatch):
    data = tmp_path / "data"
    unrelated = tmp_path / "documents"
    unrelated.mkdir()
    marker = unrelated / "review.db"
    marker.write_text("not ours")
    data.symlink_to(unrelated)
    with pytest.raises(ValueError, match="链接"):
        install.uninstall(purge=True, remove_app=False)
    assert marker.exists()
    data.unlink()
    data.mkdir()
    (data / "review.db").write_text("local")
    (data / "artifacts").symlink_to(unrelated)
    keep = data / "project.notes"
    keep.write_text("keep")
    install.uninstall(purge=True, remove_app=False)
    assert marker.exists() and keep.exists() and not (data / "review.db").exists()
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    with pytest.raises(ValueError):
        install.uninstall(purge=True, remove_app=False)
    assert keep.exists()


def test_dry_run_preserves_foreign_cli_app_and_unrelated_servers(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "_app_locations", lambda home: [home / "Applications/AgentReview.app"])
    cli = tmp_path / ".local/bin/agentreview"
    cli.parent.mkdir(parents=True)
    cli.write_text("not installed by us")
    app = tmp_path / "Applications/AgentReview.app/Contents"
    app.mkdir(parents=True)
    (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "org.other"}))
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected subprocess"))
    install.uninstall(dry_run=True)
    install.uninstall()
    assert cli.exists() and app.exists()


def test_reinstall_rejects_remote_named_server_before_edit(tmp_path):
    cfg = tmp_path / ".claude.json"
    entry = {"mcpServers": {"agentreview": {"url": "https://other.invalid"}}}
    cfg.write_text(json.dumps(entry))
    with pytest.raises(ValueError):
        install.install("claude")
    install.disconnect("claude")
    assert json.loads(cfg.read_text()) == entry


def test_failed_publish_restores_original(tmp_path, monkeypatch):
    from agentreview import desktop
    bundle = tmp_path / "installed.app"
    bundle.mkdir()
    (bundle / "version").write_text("old")
    stage = tmp_path / "stage/new.app"
    stage.mkdir(parents=True)
    real = Path.rename
    def rename(path, target):
        if path == stage:
            raise OSError("cannot replace")
        return real(path, target)
    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(OSError):
        desktop._publish_bundle(stage, bundle)
    assert (bundle / "version").read_text() == "old"


def test_codex_disconnect_removes_only_owned_subtables(tmp_path):
    config = tmp_path / ".codex/config.toml"
    config.parent.mkdir()
    config.write_text('[mcp_servers.agentreview]\ncommand = "agentreview"\nargs = ["mcp"]\n[mcp_servers.agentreview.env]\nX = "demo"\n[mcp_servers.other]\ncommand = "keep"\n')
    install.disconnect("codex")
    assert "agentreview" not in config.read_text() and "keep" in config.read_text()


def test_existing_persistent_signature_cannot_be_downgraded(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from agentreview import desktop
    app = tmp_path / "AgentReview.app"
    (app/"Contents").mkdir(parents=True)
    (app/"Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier":"local.agentreview.desktop","CFBundleExecutable":"AgentReview"}))
    monkeypatch.setattr(desktop.sys,"platform","darwin")
    monkeypatch.setattr(desktop,"_signing_requirement",lambda bundle:"identifier \"old\"")
    monkeypatch.setattr(desktop,"_compile_bundle",lambda bundle,*a,**kw:bundle.mkdir())
    def verify(cmd, **kwargs):
        assert '-R=identifier "old"' in cmd
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(desktop.subprocess,"run",verify)
    with pytest.raises(RuntimeError,match="保留原应用"):
        desktop.build(app,force=True)
    assert (app/"Contents/Info.plist").exists()


def test_mismatched_portable_build_never_replaces_app(tmp_path, monkeypatch):
    from agentreview import desktop
    source = tmp_path / "disk/AgentReview.app"
    bundle = tmp_path / "Applications/AgentReview.app"
    (source / "Contents").mkdir(parents=True)
    (source / "Contents/Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier":"local.agentreview.desktop","CFBundleExecutable":"AgentReview",
        "CFBundleShortVersionString":"0.1.0","ARNativeDigest":"bad",
    }))
    monkeypatch.setattr(desktop.sys,"platform","darwin")
    monkeypatch.setattr(desktop,"default_app_bundle",lambda:bundle)
    with pytest.raises(ValueError,match="版本不匹配"):
        desktop.install_portable(source)
    assert not bundle.exists()

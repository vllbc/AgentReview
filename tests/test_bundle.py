"""Portable packaging must be relocatable and must not alter a signed app."""

import json
import sys

import pytest

from agentreview import desktop, install, messages, updater


@pytest.fixture
def embedded(tmp_path, monkeypatch):
    app = tmp_path / "A folder with spaces" / "AgentReview.app"
    prefix = app / "Contents/Resources/Runtime/arm64"
    python = prefix / "bin/python3"
    helper = app / "Contents/Helpers/agentreview"
    pdf = app / "Contents/Helpers/agentreview-pdf"
    for file in [python, helper, pdf]:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("fixture")
        file.chmod(0o755)
    (prefix.parent / "manifest.json").write_text(
        json.dumps({"version": updater.current_version(), "arches": ["arm64"]})
    )
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "profile"))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "executable", str(python))
    return app


def test_embedded_cli_beats_an_unrelated_path_and_is_shell_quoted(
    embedded, monkeypatch
):
    monkeypatch.setattr(install.shutil, "which", lambda _: "/other/bin/agentreview")
    helper = embedded / "Contents/Helpers/agentreview"
    assert install._executable_path() == str(helper)
    assert messages.cli_command() == "'" + str(helper) + "'"
    assert updater.detect_install()["install_kind"] == "standalone"
    assert not updater.detect_install()["can_auto_update"]


def test_cannot_recompile_a_drag_install_on_a_signing_request(embedded, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        desktop,
        "_resolve_codesign_identity",
        lambda **kwargs: desktop.LOCAL_SIGNING_CERT,
    )
    monkeypatch.setattr(
        desktop,
        "build",
        lambda **kwargs: pytest.fail("must preserve the bundled runtime"),
    )
    with pytest.raises(ValueError, match="独立"):
        desktop.setup_local_signing()


def test_extension_install_without_uv_leaves_the_app_intact(embedded, monkeypatch):
    monkeypatch.setattr(install, "_find_uv_binary", lambda: None)
    monkeypatch.setattr(install, "extras_status", lambda: {"docs": False, "web": False})
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda *a, **k: pytest.fail("must not install into the app"),
    )
    with pytest.raises(ValueError, match="uv"):
        install.install_extras("docs")


def test_notarization_requires_developer_id_before_output_is_changed(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("AGENTREVIEW_NOTARY_PROFILE", "not-real")
    monkeypatch.setenv("AGENTREVIEW_CODESIGN_ID", "-")
    monkeypatch.setattr(
        desktop, "build", lambda *a, **k: pytest.fail("should stop before build")
    )
    out = tmp_path / "prior.dmg"
    out.write_bytes(b"good")
    with pytest.raises(ValueError, match="Developer ID"):
        desktop.build_dmg(out)
    assert out.read_bytes() == b"good"


def test_failed_packaging_preserves_previous_dmg(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("AGENTREVIEW_NOTARY_PROFILE", raising=False)

    def fail(**kw):
        assert kw["standalone"] and kw["portable"] and kw["universal"]
        raise RuntimeError("toolchain")

    monkeypatch.setattr(desktop, "build", fail)
    out = tmp_path / "prior.dmg"
    out.write_bytes(b"good")
    with pytest.raises(RuntimeError, match="toolchain"):
        desktop.build_dmg(out)
    assert out.read_bytes() == b"good"


def test_doctor_fix_json_explains_service_conflict(monkeypatch, capsys):
    from agentreview import cli

    def conflict():
        raise ValueError("端口被占用，请迁移到空闲端口")

    monkeypatch.setattr(cli, "ensure_server", conflict)
    monkeypatch.setattr(sys, "argv", ["agentreview", "doctor", "--fix", "--json"])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    output = capsys.readouterr()
    assert caught.value.code != 0 and not output.err
    data = json.loads(output.out)
    assert not data["ok"] and "端口" in data["fix_error"]


def test_own_standalone_build_never_replaces_its_running_app(embedded, monkeypatch):
    import plistlib

    monkeypatch.setattr(sys, "platform", "darwin")
    binary = embedded / "Contents/MacOS/AgentReview"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"original")
    (embedded / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {
                "ARStandalone": True,
                "CFBundleExecutable": "AgentReview",
                "CFBundleIdentifier": "local.agentreview.desktop",
                "ARNativeDigest": "earlier",
            }
        )
    )
    monkeypatch.setattr(desktop, "_verify_replacement", lambda *args: None)
    monkeypatch.setattr(
        desktop,
        "_compile_bundle",
        lambda *args, **kw: pytest.fail("recompiling signed app"),
    )
    assert desktop.build() == binary
    with pytest.raises(ValueError, match="独立"):
        desktop.build(force=True)
    assert binary.read_bytes() == b"original"


def test_extension_timeout_keeps_current_version_and_shows_recovery(
    embedded, monkeypatch
):
    import subprocess

    from agentreview import standalone

    runtime = embedded / "Contents/Resources/Runtime"
    (runtime / "agentreview_local-1-py3-none-any.whl").write_bytes(b"test")
    root = standalone._extension_root(embedded)
    root.mkdir(mode=0o700, parents=True)
    active = root / "active.json"
    active.write_text('{"env":"saved"}')

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(["uv", "pip"], 160)

    monkeypatch.setattr(standalone.subprocess, "run", slow)
    with pytest.raises(RuntimeError, match="超时.*保留.*重试"):
        standalone.install_extensions(embedded, "web", {"docs": True}, "uv")
    assert list(root.iterdir()) == [active] and json.loads(active.read_text()) == {
        "env": "saved"
    }


def test_extensions_require_current_build_and_complete_environment(embedded):
    from agentreview import standalone

    root = standalone._extension_root(embedded)
    folder = root / ("a" * 32)
    python = folder / "bin/python"
    python.parent.mkdir(parents=True)
    python.write_text("test")
    python.chmod(0o755)
    (folder / ".agentreview-extension").write_text("docs")
    (root / "active.json").write_text(json.dumps({"env": folder.name}))
    assert standalone.selected_python(embedded) is None
    (root / "active.json").write_text(
        json.dumps({"env": folder.name, "build": standalone.build_id(embedded)})
    )
    assert standalone.selected_python(embedded) is None
    packages = folder / "lib/python3.13/site-packages"
    packages.mkdir(parents=True)
    for module in (
        "agentreview/standalone",
        "agentreview/cli",
        "agentreview/desktop",
        "pptx/__init__",
        "pypdfium2/__init__",
    ):
        file = packages / f"{module}.py"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    assert standalone.selected_python(embedded) == python
    manifest = embedded / "Contents/Resources/Runtime/manifest.json"
    manifest.write_text(
        json.dumps({"version": updater.current_version(), "wheel": "different"})
    )
    assert standalone.selected_python(embedded) is None


def test_embedded_doctor_checks_own_backend_and_never_proposes_resigning(
    embedded, monkeypatch
):
    import subprocess

    from agentreview import discovery

    executable = embedded / "Contents/MacOS/AgentReview"
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(install, "_owned_app", lambda p: p == embedded)
    monkeypatch.setattr(
        install,
        "status",
        lambda **kw: {
            "server": {"running": False, "url": "fixture", "conflict": False},
            "capabilities": {
                "pdf_and_images": False,
                "pptx_and_docx_render": False,
                "html_reports": False,
            },
            "agent": {"configured": {}},
            "integrations": {},
        },
    )
    monkeypatch.setattr(install, "browser_ready", lambda: False)
    monkeypatch.setattr(discovery, "scan", list)
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda *args, **kw: subprocess.CompletedProcess([], 0, "", ""),
    )
    monkeypatch.setattr(
        desktop, "check_bundle", lambda p: {"displays": 1, "backend": False}
    )
    checks = {c["name"]: c for c in install.doctor()["checks"]}
    assert not checks["mac_app"]["ok"] and "独立版" in checks["mac_app"]["fix"]
    assert "setup-signing" not in str(checks["signing"])


def test_other_checkout_cannot_strip_a_standalone_runtime(tmp_path, monkeypatch):
    import plistlib

    app = tmp_path / "Applications/AgentReview.app"
    binary = app / "Contents/MacOS/AgentReview"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"intact")
    (app / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "local.agentreview.desktop",
                "CFBundleExecutable": "AgentReview",
                "ARStandalone": True,
                "ARNativeDigest": "different-build",
            }
        )
    )
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "default_app_bundle", lambda: app)
    monkeypatch.setattr(desktop, "_signing_requirement", lambda *_: "")
    monkeypatch.setattr(
        desktop, "_compile_bundle", lambda *a, **kw: pytest.fail("overwriting runtime")
    )
    monkeypatch.setattr(
        desktop,
        "_resolve_codesign_identity",
        lambda **kw: pytest.fail("creating a certificate"),
    )
    for command in [
        desktop.build,
        lambda: desktop.build(force=True),
        desktop.setup_local_signing,
    ]:
        with pytest.raises(ValueError, match="独立版"):
            command()
    assert binary.read_bytes() == b"intact"


@pytest.mark.parametrize("failure", ["rejected", "staple", "validate", "verify"])
def test_notary_or_disk_failure_does_not_publish_a_partial_image(
    tmp_path, monkeypatch, failure
):
    """Exercise the release failure paths without credentials or network calls."""
    import subprocess
    from pathlib import Path

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("AGENTREVIEW_NOTARY_PROFILE", "fixture")
    monkeypatch.setattr(
        desktop,
        "_resolve_codesign_identity",
        lambda **kw: "Developer ID Application: Test",
    )
    output = tmp_path / "existing.dmg"
    output.write_bytes(b"previous")
    monkeypatch.setattr(desktop, "build", lambda app_dir, **kw: app_dir.mkdir())
    events = []

    def execute(cmd, **kwargs):
        assert output.read_bytes() == b"previous"
        name = Path(cmd[0]).name
        action = cmd[2] if name == "xcrun" else cmd[1]
        events.append(action)
        if name == "hdiutil" and action == "convert":
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"candidate")
        if name == "codesign":
            assert "--timestamp" in cmd and kwargs["timeout"] == 25
        if action == "submit":
            assert "--wait" in cmd and "--keychain-profile" in cmd
            status = "Invalid" if failure == "rejected" else "Accepted"
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"status": status}))
        if action == failure:
            assert kwargs["check"]
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0, "")

    monkeypatch.setattr(desktop.subprocess, "run", execute)
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        desktop.build_dmg(output)
    assert events[-1] == ("submit" if failure == "rejected" else failure)
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]


def test_finder_path_finds_recording_tools_without_touching_the_shell(
    tmp_path, monkeypatch
):
    import os

    from agentreview import media

    tools = tmp_path / ".local/bin"
    tools.mkdir(parents=True)
    ff = tools / "ffmpeg"
    ff.write_text(
        '#!/bin/sh\nfor last do :; done\n/usr/bin/head -c 600 /dev/zero > "$last"\n'
    )
    ff.chmod(0o755)
    probe = tools / "ffprobe"
    probe.write_text("#!/bin/sh\necho 3.75\n")
    probe.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(sys, "platform", "darwin")
    original = install.shutil.which
    # CI may already provide both tools in /usr/bin.
    monkeypatch.setattr(
        install.shutil,
        "which",
        lambda name: None if name in ("ffmpeg", "ffprobe") else original(name),
    )
    assert install.extras_status()["ffmpeg"]
    assert media.duration(tmp_path / "in.mov") == 3.75
    assert media.render(tmp_path / "in.mov", {"mute": True}, tmp_path / "out.mp4")
    assert os.environ["PATH"] == "/usr/bin:/bin"

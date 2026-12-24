"""Black-box the public POSIX installer without network, macOS apps or host configs."""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "install.sh"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX installer")


@pytest.fixture
def sandbox(tmp_path):
    home = tmp_path / "home with spaces"
    dest = home / "test install"
    tools = home / "bin"
    tools.mkdir(parents=True)
    origin = tmp_path / "test-remote"
    origin.mkdir()
    env = {
        **os.environ, "HOME": str(home), "AGENTREVIEW_HOME": str(home / "data"),
        "AGENTREVIEW_CONFIG_HOME": str(home), "AGENTREVIEW_BIN_DIR": str(tools),
        "AGENTREVIEW_INSTALL_DIR": str(dest), "AGENTREVIEW_REPO": str(origin),
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "GIT_CONFIG_GLOBAL": os.devnull,
    }

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=origin, env=env, text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (origin / "pyproject.toml").write_text('[project]\nname = "agentreview-local"\nversion = "1.0.0"\n')
    (origin / "uv.lock").touch()
    (origin / ".gitignore").write_text(".venv/\n*.local\n")
    (origin / "agentreview").mkdir()
    (origin / "agentreview/cli.py").touch()
    git("add", ".")
    git("commit", "-qm", "first")
    git("tag", "v1.0.0")
    stub = tools / "uv"
    stub.write_text("""#!/bin/sh
set -eu
[ "$1" != --version ] || exit 0
printf '%s\\n' "$*" >> "$HOME/sync.log"
mkdir -p .venv/bin
if [ -f "$HOME/bad-sync" ]; then
    echo broken > .venv/bin/agentreview
    exit 6
fi
cat > .venv/bin/agentreview <<'END'
#!/bin/sh
echo "$*" >> "$HOME/cli.log"
if [ "$1" = uninstall ] && [ -e "$HOME/bad-uninstall" ]; then exit 7; fi
END
printf '#!/bin/sh\\necho docs\\n' > .venv/bin/python
chmod +x .venv/bin/agentreview .venv/bin/python
""")
    stub.chmod(0o755)
    uname = tools / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n")
    uname.chmod(0o755)

    def run(*args, ok=True):
        r = subprocess.run(["sh", str(SCRIPT), "--cli-only", *args], cwd=home, env=env,
                           capture_output=True, text=True, timeout=25,check=False)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r

    return run, home, dest, git


def test_repeat_preserves_docs_and_uninstalls_only_owned_files(sandbox):
    run, home, dest, _git = sandbox
    run("--extras", "docs")
    assert (home / "bin/agentreview").is_symlink()
    run("--extras", "web")
    sync = (home / "sync.log").read_text().splitlines()[-1]
    assert "--extra docs" in sync and "--extra web" in sync
    (home / "bad-uninstall").touch()
    run("--uninstall", ok=False)
    assert dest.exists() and (home / "bin/agentreview").exists()
    (home / "bad-uninstall").unlink()
    run("--uninstall", "--purge")
    assert not dest.exists() and not (home / "bin/agentreview").is_symlink()
    assert "uninstall --purge" in (home / "cli.log").read_text()


def test_installer_preserves_ignored_user_files_and_foreign_executables(sandbox):
    run, home, dest, _git = sandbox
    cli = home / "bin/agentreview"
    cli.write_text("mine")
    run(ok=False)
    assert cli.read_text() == "mine" and not dest.exists()
    cli.unlink()
    run()
    (dest / "notes.local").write_text("important")
    cli.unlink()
    cli.write_text("other application")
    run("--uninstall")
    assert (dest / "notes.local").read_text() == "important" and cli.read_text() == "other application"


def test_preserve_dirty_unrelated_and_linked_checkout(sandbox):
    run, home, dest, _git = sandbox
    dest.symlink_to(home, target_is_directory=True)
    run("--uninstall", ok=False)
    dest.unlink()
    run()
    original = (home / "sync.log").read_text()
    (dest / "notes").write_text("hello")
    run(ok=False)
    (dest / "notes").unlink()
    run("--repo", "https://example.invalid/other.git", ok=False)
    assert (home / "sync.log").read_text() == original


def test_reinstall_failure_restores_checkout_and_environment(sandbox):
    run, home, dest, git = sandbox
    run("--ref", "v1.0.0")
    path = dest / ".venv/bin/agentreview"
    before = path.read_bytes()
    git("commit", "--allow-empty", "-qm", "next")
    git("tag", "v1.0.1")
    (home / "bad-sync").touch()
    run("--ref", "v1.0.1", ok=False)
    assert path.read_bytes() == before
    assert git("-C", str(dest), "rev-parse", "HEAD") == git("rev-parse", "v1.0.0")


def test_legacy_linux_checkout_can_still_be_uninstalled(sandbox):
    run, home, dest, _git = sandbox
    run()
    (home / "bin/uname").write_text("#!/bin/sh\necho Linux\n")
    assert "requires macOS" in run(ok=False).stderr
    run("--uninstall")
    assert not dest.exists()
    assert not (home / "bin/agentreview").is_symlink()

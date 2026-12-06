"""Isolated CLI integration tests. No accounts, model calls or real conversations."""

import datetime
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from agentreview import agents, inbox


def codex(root):
    sid = str(uuid.uuid4())
    dt = datetime.datetime.now(datetime.UTC)
    path = root / dt.strftime("sessions/%Y/%m/%d/rollout-%Y-%m-%dT%H-%M-%S-")
    f = path.with_name(path.name + sid + ".jsonl")
    f.parent.mkdir(parents=True)
    stamp = dt.isoformat().replace("+00:00", "Z")
    f.write_text(
        json.dumps(
            {
                "timestamp": stamp,
                "type": "session_meta",
                "payload": {
                    "id": sid,
                    "timestamp": stamp,
                    "cwd": str(root),
                    "originator": "codex_cli_rs",
                    "cli_version": "0.179.0",
                    "source": "cli",
                    "model_provider": "openai",
                },
            }
        )
        + "\n"
    )
    # Only test the native queue, never wake a daemon or run an inference.
    result = subprocess.run(
        ["codex", "queue", "--thread", sid, "--message", "[AgentReview] isolated test"],
        cwd=root,
        env={"PATH": os.environ["PATH"], "HOME": str(root), "CODEX_HOME": str(root)},
        check=True,
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert sid in result.stdout
    print("Codex isolated queue OK")


def pi(root):
    sid = str(uuid.uuid4())
    fake = root / "test.ts"
    fake.write_text(r"""import fs from "node:fs";
    export default function(pi) {
      pi.on("input", async event=>{
        fs.appendFileSync("got",event.text+"\n");
        return {action:"handled"};
      });
    }""")
    binary = shutil.which("pi")
    env = {
        "HOME": str(root),
        "PATH": os.environ["PATH"],
        "AR_SOCKET_DIR": str(inbox.folder()),
        "PI_CODING_AGENT_DIR": str(root / ".pi"),
        "PI_SKIP_VERSION_CHECK": "1",
    }
    proc = subprocess.Popen(
        [
            binary,
            "--mode",
            "rpc",
            "--session-id",
            sid,
            "--no-tools",
            "--no-extensions",
            "-e",
            str(Path(agents.__file__).with_name("pi-bridge.ts")),
            "-e",
            str(fake),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=root,
    )
    try:
        path = inbox.folder() / ("pi-" + uuid.UUID(sid).hex + ".sock")
        for _ in range(100):
            if path.exists():
                break
            time.sleep(0.08)
        assert path.exists()
        got = root / "got"
        expected = []
        for msg in ("[AgentReview] one", "[AgentReview] two"):
            expected.append(msg)
            assert (
                agents.launch_terminal(
                    {
                        "agent": "pi",
                        "session_id": sid,
                        "binary": binary,
                        "project": str(root),
                    },
                    msg,
                )
                == "sent"
            )
            for _ in range(100):
                if got.exists() and got.read_text().splitlines() == expected:
                    break
                time.sleep(0.03)
            assert got.read_text().splitlines() == expected
        print("Pi two messages in one process OK")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ["AGENTREVIEW_HOME"] = str(root)
        codex(root)
        pi(root)

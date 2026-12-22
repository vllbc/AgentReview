"""Interactive Mac smoke test. Uses only synthetic events, a test image and a fake T3."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


def run(folder):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    fake = folder / "t3"
    fake.write_text("""#!/bin/sh
if [ "$2" = show ]; then
 echo '{"thread":{"threadId":"test","pendingRequestCount":0}}'
else
 echo "$4" >> "$AGENTREVIEW_HOME/messages"
fi
""")
    fake.chmod(0o700)
    env = {
        **os.environ,
        "AR_PYTHON": sys.executable,
        "T3CODE_THREAD_ID": "test",
        "AGENTREVIEW_HOME": str(folder),
        "AGENTREVIEW_T3": str(fake),
        "AGENTREVIEW_PORT": port,
    }
    native = folder / "test"
    flags = [
        "clang",
        "-fobjc-arc",
        "-Wno-deprecated-declarations",
        "-framework",
        "Cocoa",
        "-framework",
        "Carbon",
        "-framework",
        "AVFoundation",
        "-framework",
        "CoreMedia",
        "-framework",
        "Vision",
        "-framework",
        "ServiceManagement",
        "-framework",
        "QuartzCore",
        "-framework",
        "ImageIO",
        "-weak_framework",
        "ScreenCaptureKit",
    ]
    for source in ("client_native", "desktop_native"):
        subprocess.run([*flags, f"tests/{source}.m", "-o", native], check=True)
        if source == "client_native":
            subprocess.run([native], env=env, check=True, timeout=12)
    server = subprocess.Popen(
        [sys.executable, "-m", "agentreview.cli", "serve"], env=env
    )
    try:
        with httpx.Client(
            base_url="http://127.0.0.1:" + port, trust_env=False
        ) as client:
            for _ in range(100):
                try:
                    client.get("/api/health").raise_for_status()
                    break
                except httpx.ConnectError:
                    time.sleep(0.05)
            else:
                raise RuntimeError("No test server")
            subprocess.run([native], env=env, check=True, timeout=12)
            messages = (folder / "messages").read_text().splitlines()
            assert len(messages) == 1
            rid = messages[0].split("桌面批注 ")[1].split("，")[0]
            c = client.get(f"/api/reviews/{rid}/feedback").json()["comments"][0]
            assert c["text"] == "shorten the title" and client.get(
                c["crop"]
            ).content.startswith(b"\x89PNG")
            print("Native overlay, cancel, dialog, IPC, T3 handoff and PNG OK")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))

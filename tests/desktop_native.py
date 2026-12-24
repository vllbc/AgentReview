"""Interactive Mac smoke test. Uses only synthetic events, a test image and a fake T3."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx


def native_flags():
    return [
        "clang",
        "-O2",
        "-fobjc-arc",
        "-Wno-deprecated-declarations",
        "-framework",
        "Cocoa",
        "-framework",
        "Security",
        "-framework",
        "Carbon",
        "-framework",
        "AVFoundation",
        "-framework",
        "AVKit",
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
        "CFFIXED_USER_HOME": str(folder),
        "AGENTREVIEW_CONFIG_HOME": str(folder / "config"),
        "T3CODE_THREAD_ID": "test",
        "AGENTREVIEW_HOME": str(folder),
        "AGENTREVIEW_T3": str(fake),
        "AGENTREVIEW_PORT": port,
    }
    if ffmpeg := shutil.which("ffmpeg"):
        clip = folder / (str(uuid.uuid4())+".mov")
        subprocess.run([ffmpeg,"-v","error","-y","-f","lavfi","-i",
                        "testsrc=duration=2:size=640x200:rate=10","-c:v","libx264",
                        "-pix_fmt","yuv420p",str(clip)],check=True,timeout=10)
        env["AR_TEST_CLIP"]=str(clip)
    native = folder / "test"
    flags=native_flags()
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
            # macOS hosted runners can spend extra time tearing down AppKit and
            # the local service after the native assertions have passed.
            subprocess.run([native], env=env, check=True, timeout=45)
            messages = (folder / "messages").read_text().splitlines()
            assert len(messages) == 2
            previous,rid=[m.split("桌面批注 ")[1].split("，")[0] for m in messages]
            assert previous!=rid
            # An unrelated process listening on the public web port must never get native data.
            assert client.get(f"/api/reviews/{rid}/feedback").status_code == 403
            from agentreview import access
            os.environ["AGENTREVIEW_HOME"] = str(folder)
            with access.client(int(port)) as reader:
                assert reader.get(f"/api/reviews/{previous}/feedback").json()["comments"][0]["text"]=="recover receipt"
                c = reader.get(f"/api/reviews/{rid}/feedback").json()["comments"][0]
                assert c["text"] == "shorten the title" and reader.get(c["crop"]).content.startswith(b"\x89PNG")
            print("Native overlay, cancel, dialog, IPC, T3 handoff and PNG OK")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))

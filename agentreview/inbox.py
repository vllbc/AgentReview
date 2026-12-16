"""One-shot local rendezvous for a running CLI or MCP call. No HTTP exposure."""

import hashlib
import json
import os
import re
import socket
import stat
import time
import uuid
from pathlib import Path

from . import agents


def folder():
    # Short paths also work on macOS (104-byte sockaddr_un).
    key = hashlib.sha256(os.fsencode(agents.home())).hexdigest()[:16]
    root = Path(f"/tmp/ar-{os.getuid()}-{key}")
    root.mkdir(mode=0o700, exist_ok=True)
    meta = root.lstat()
    if (
        not stat.S_ISDIR(meta.st_mode)
        or meta.st_uid != os.getuid()
        or meta.st_mode & 0o077
    ):
        raise ValueError("接收目录权限异常")
    return root


def available():
    if os.name != "posix":
        return []
    receivers = []
    for file in folder().glob("*.json"):
        try:
            data = json.loads(file.read_text())
            if (
                file.with_suffix(".sock").is_socket()
                and float(data["until"]) > time.time()
            ):
                receivers.append(data)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return receivers


def listen(name, seconds=90, receiver=None):
    if os.name != "posix":
        raise ValueError("实时接收需要 macOS 或 Linux")
    key = uuid.UUID(receiver).hex if receiver else uuid.uuid4().hex
    seconds = max(1, min(300, int(seconds)))
    data = {
        "agent": "inbox",
        "session_id": key,
        "name": " ".join(name.split())[:36] or "Agent",
        "until": time.time() + seconds,
    }
    path = folder() / f"{key}.sock"
    meta = path.with_suffix(".json")
    if path.exists():
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(0.2)
            try:
                probe.connect(str(path))
                raise ValueError("该接收者已在其他会话中等待")
            except (FileNotFoundError, ConnectionRefusedError):
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise ValueError("该接收者已在其他会话中等待") from exc
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        try:
            server.listen(4)
            deadline = time.monotonic() + seconds
            meta.write_text(json.dumps(data))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"receiver": key, "status": "timeout"}
                server.settimeout(remaining)
                try:
                    conn, _ = server.accept()
                except TimeoutError:
                    return {"receiver": key, "status": "timeout"}
                with conn:
                    conn.settimeout(5)
                    try:
                        with conn.makefile("rb") as stream:
                            raw = stream.readline(65536)
                        if not raw:
                            continue
                        body = json.loads(raw)
                        if not isinstance(body, dict) or not isinstance(
                            body.get("message"), str
                        ):
                            continue
                        conn.sendall(b"ok\n")
                        return {
                            "receiver": key,
                            "status": "received",
                            "message": body["message"],
                        }
                    except (OSError, ValueError, KeyError):
                        continue
        finally:
            meta.unlink(missing_ok=True)
            path.unlink(missing_ok=True)


def send(key, prompt):
    if not re.fullmatch(r"(?:pi-)?[a-f0-9]{32}", key):
        raise ValueError("无效接收者")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        try:
            client.connect(str(folder() / f"{key}.sock"))
        except (FileNotFoundError, ConnectionRefusedError):
            return "blocked"
        try:
            client.sendall(json.dumps({"message": prompt}).encode() + b"\n")
            with client.makefile("rb") as stream:
                return "sent" if stream.readline(16) == b"ok\n" else "uncertain"
        except OSError:
            return "uncertain"

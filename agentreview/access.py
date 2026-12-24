"""Private local credential for the AgentReview desktop service."""

import os
import re
import secrets
import stat
import tempfile
from pathlib import Path

from . import agents

RPC_VERSION=6

def token():
    home = agents.home()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "rpc.key"
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=home) as f:
            f.write(secrets.token_hex(32).encode())
            f.flush()
            try:
                os.link(f.name, path)
            except FileExistsError:
                pass
    if path.is_symlink() or not path.is_file() or (
        os.name == "posix" and (path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid())
    ):
        raise PermissionError("rpc.key 必须仅当前用户可读写")
    value = path.read_text()
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("本地凭据损坏")
    return value


def headers():
    return {"X-Review": "1", "X-AgentReview-Key": token()}


def _endpoint(port):
    return agents.home() / f"service-{int(port)}.path"


def socket_path(port):
    """A short per-process directory also works with very long user home paths."""
    endpoint = _endpoint(port)
    info = endpoint.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_size>4096 or info.st_mode & 0o077:
        raise PermissionError("本地通信配置无效，请重启 AgentReview")
    path = Path(endpoint.read_text(encoding="utf-8"))
    directory = path.parent.lstat()
    if (not path.is_absolute() or not path.is_socket() or path.is_symlink() or path.stat().st_uid != os.getuid()
            or directory.st_uid != os.getuid() or directory.st_mode & 0o077
            or not path.parent.is_dir() or path.parent.is_symlink()):
        raise PermissionError("本地通信目录权限不安全，请重启 AgentReview")
    return str(path)


def client(port, timeout=15):
    """Never send user data or a reusable desktop key to an arbitrary loopback listener."""
    import httpx

    transport = httpx.HTTPTransport(uds=socket_path(port)) if os.name == "posix" else None
    return httpx.Client(transport=transport, base_url=f"http://127.0.0.1:{int(port)}",
                        headers=headers(), trust_env=False, timeout=timeout)


def serve(port):
    import socket

    import uvicorn

    from .install import atomic_write
    from .server import app

    token()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, proxy_headers=False)
    server = uvicorn.Server(config)
    if os.name != "posix":
        return server.run()
    # Bind TCP first. A second launcher cannot steal a running server's private socket.
    with socket.socket() as public, socket.socket(socket.AF_UNIX) as private:
        public.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        public.bind(("127.0.0.1", port))
        public.listen()
        with tempfile.TemporaryDirectory(prefix="agentreview-", dir="/tmp") as folder:
            pathname = str(Path(folder) / "service.sock")
            private.bind(pathname)
            private.listen()
            endpoint = _endpoint(port)
            atomic_write(endpoint, pathname)
            app.state.private_transport = pathname
            app.state.service = server
            try:
                server.run(sockets=[public, private])
            finally:
                app.state.service = None
                app.state.private_transport = None
                if endpoint.exists() and endpoint.read_text() == pathname:
                    endpoint.unlink(missing_ok=True)

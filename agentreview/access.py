"""Separate desktop credentials from short-lived browser sessions."""

import os
import re
import secrets
import stat
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from . import agents

RPC_VERSION=5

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


def _pair_directory(folder):
    info=folder.lstat()
    return stat.S_ISDIR(info.st_mode) and (os.name!="posix" or
        (info.st_uid==os.getuid() and not info.st_mode&0o077))


def issue_pairing(review_id=None):
    if review_id is not None and not re.fullmatch("[0-9a-f]{32}", review_id):
        raise ValueError("无效审阅编号")
    folder=agents.home()/"pair"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _pair_directory(folder):
        raise ValueError("配对目录必须仅当前用户可读写，不能使用符号链接")
    now=time.time()
    for item in folder.iterdir():
        if not re.fullmatch(r"[a-f0-9]{48}\.(code|used)",item.name):
            continue
        with suppress(FileNotFoundError):
            info=item.lstat()
            if stat.S_ISREG(info.st_mode) and now-info.st_mtime>120:
                item.unlink(missing_ok=True)
    code=secrets.token_hex(24)
    path=folder/(code+".code")
    with os.fdopen(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"w") as f:
        f.write(review_id or "*")
    return code


def consume(code):
    """A unique rename grants exactly one reader ownership, including across processes."""
    if not isinstance(code,str) or not re.fullmatch("[a-f0-9]{48}",code):
        return False
    folder=agents.home()/"pair"
    source=folder/(code+".code")
    claimed=folder/(secrets.token_hex(24)+".used")
    try:
        if not _pair_directory(folder) or not stat.S_ISREG(source.lstat().st_mode):
            return False
        source.rename(claimed)
    except OSError:
        return False
    try:
        info=claimed.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size not in (1,32)
                or (os.name=="posix" and (info.st_mode & 0o077 or info.st_uid!=os.getuid()))
                or not 0 <= time.time()-info.st_mtime <= 120):
            return False
        scope=claimed.read_text(encoding="ascii")
        return scope if scope=="*" or re.fullmatch("[a-f0-9]{32}",scope) else False
    except (OSError,UnicodeError):
        return False
    finally:
        with suppress(OSError):
            claimed.unlink(missing_ok=True)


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

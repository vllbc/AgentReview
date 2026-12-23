"""Single-file writeback. Only local uploads can register a destination."""

import hashlib
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from . import agents, artifacts


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _snapshot(s, version):
    meta = s["versions"][version - 1]
    path = artifacts.folder(s["id"]) / (
        f"v{version}" + Path(meta["name"]).suffix.lower()
    )
    if not artifacts.trusted_file(s["id"], str(path)):
        raise ValueError("找不到用于恢复的审阅快照，未覆盖文件")
    data = path.read_bytes()
    if digest(data) != meta.get("snapshot_digest"):
        raise ValueError("审阅快照有变化，未覆盖文件")
    return data


def _identity(path):
    st = path.lstat()
    if (
        not path.is_absolute()
        or path.resolve() != path
        or path.is_relative_to(agents.home().resolve())
        or not stat.S_ISREG(st.st_mode)
        or st.st_nlink != 1
        or (hasattr(os, "getuid") and st.st_uid != os.getuid())
        or st.st_size > 50 * 1024 * 1024
    ):
        raise ValueError("仅支持本人拥有的独立本地文件，无法覆盖目录、链接或审阅缓存")
    return st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_mode


def _replace(path, expected, data):
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".ar-write-") as tmp:
        stage = Path(tmp) / path.name
        with stage.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        stage.chmod(expected[-1] & 0o777)
        if _identity(path) != expected:
            raise ValueError("原稿已变化，已停止覆盖。请重新审阅最新文件。")
        os.replace(stage, path)


@contextmanager
def transaction():
    from . import server

    undo = []
    try:
        with server.db(True) as con:
            yield con, undo
    except Exception as exc:
        for path, identity, data in undo:
            _replace(path, identity, data)
        if isinstance(exc, (ValueError, OSError)):
            raise HTTPException(409, str(exc)) from exc
        raise


def _write(s, policy, version, undo, *, submitted=None):
    path = Path(policy["path"])
    if (
        not path.suffix
        or path.suffix.lower()
        != Path(s["versions"][version - 1]["name"]).suffix.lower()
    ):
        raise ValueError("修订稿与目标文件格式不同，未覆盖原稿")
    old = _snapshot(s, policy["disk"])
    new = _snapshot(s, version)
    identity = _identity(path)
    current = path.read_bytes()
    if current == old:
        if new != old:
            _replace(path, identity, new)
            undo.append((path, _identity(path), old))
    elif submitted != str(path) or current != new:
        raise ValueError("原稿已变化，已停止覆盖。请重新审阅最新文件。")
    policy.update(previous=policy["disk"], disk=version, restored=False)
    s["file_policy"] = policy


def preflight(s, source, data):
    policy = s.get("file_policy", {})
    last = s["versions"][-1]
    if policy.get("auto"):
        path, version = Path(policy["path"]), policy["disk"]
    elif last.get("local_source"):
        path, version = Path(last["source_path"]), s["version"]
    else:
        raise ValueError("未登记本机原稿，请重新打开交付物")
    _identity(path)
    old = _snapshot(s, version)
    current = path.read_bytes()
    if current != old and (source != str(path) or current != data):
        raise ValueError("原稿已变化，已停止覆盖。请重新审阅最新文件。")


def submit(s, source, overwrite, undo, local):
    v = s["version"]
    policy = s.get("file_policy")
    if not local:
        if policy and policy.get("auto"):
            raise ValueError("已开启原稿覆盖，请从本机提交修订或先关闭覆盖")
        return
    if not policy and source and v == 1 and s["deliverable"].get("snapshot_path"):
        try:
            _identity(Path(source))
        except (OSError, ValueError):
            return
        s["file_policy"] = {"path": source, "disk": 1, "auto": False}
        return
    if v < 2:
        return
    # Explicit CLI overwrite historically targets the most recently presented file.
    if overwrite and not (policy and policy.get("auto")):
        last = s["versions"][-2]
        if not last.get("local_source"):
            raise ValueError("未登记本机原稿，请重新打开交付物")
        policy = {"path": last["source_path"], "disk": v - 1, "auto": False}
    if policy and (overwrite or policy.get("auto") or source == policy["path"]):
        _write(s, policy, v, undo, submitted=source)
        path = policy["path"]
        s["versions"][-1].update(
            source_path=path, name=Path(path).name, local_source=True
        )
        s["deliverable"].update(path=path, name=Path(path).name)


def change(rid, version, action, expected):
    from . import server

    with transaction() as (con, undo):
        s = server.get(con, rid, version)
        policy = s.get("file_policy")
        if action in ("restore", "apply") and (s.get("batch") or s.get("lease")):
            raise ValueError("有批注正在处理，请等修订提交后再操作")
        if not version or not policy or expected != policy:
            raise ValueError("文件状态已变化，请重新打开文件菜单")
        if (
            action == "restore"
            and policy.get("previous")
            and not policy.get("restored")
        ):
            _write(s, policy, policy["previous"], undo)
            policy.update(restored=True, auto=False)
            s["deliverable"]["path"] = policy["path"]
        elif action == "apply" and policy["disk"] != version:
            _write(s, policy, version, undo)
            s["deliverable"]["path"] = policy["path"]
            s["versions"][-1].update(source_path=policy["path"], local_source=True)
        elif action in ("auto", "keep"):
            if action == "auto":
                path = Path(policy["path"])
                _identity(path)
                if path.read_bytes() != _snapshot(s, policy["disk"]):
                    raise ValueError("原稿已变化，请重新审阅最新文件")
            policy["auto"] = action == "auto"
        else:
            raise ValueError("这项操作已失效，请刷新")
        server.save(con, s)
    return {"ok": True, "file_policy": policy}


def register(rid, version, filename):
    """Adopt an older review only after the user selects a matching local file."""
    from . import server

    path = Path(filename)
    with transaction() as (con, _):
        s = server.get(con, rid, version)
        if (
            not version
            or s.get("file_policy")
            or s.get("deliverable", {}).get("kind") != "file"
        ):
            raise ValueError("原稿设置已变化，请重新打开文件菜单")
        _identity(path)
        selected = digest(path.read_bytes())
        disk = None
        for number, meta in enumerate(s["versions"], 1):
            suffix = Path(meta["name"]).suffix.lower()
            if suffix != path.suffix.lower() or not suffix:
                continue
            snap = artifacts.folder(rid) / f"v{number}{suffix}"
            if (
                not artifacts.trusted_file(rid, snap)
                or snap.stat().st_size > 50 * 1024 * 1024
            ):
                continue
            actual = digest(snap.read_bytes())
            if actual != meta.setdefault("snapshot_digest", actual):
                raise ValueError("审阅快照有变化，请重新创建审阅")
            if actual == selected:
                disk = number
        if disk is None:
            raise ValueError(
                "文件内容与审阅中的任何一版都不相同。请重新打开该文件开始审阅。"
            )
        s["file_policy"] = {"path": str(path), "disk": disk, "auto": False}
        server.save(con, s)
    return {"ok": True}

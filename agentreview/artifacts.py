"""Only operate on private files inside this review's artifact directory."""

import os
import re
import tempfile
from pathlib import Path

from . import agents


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def folder(rid: str, *children: str) -> Path:
    if not valid_id(rid):
        raise ValueError("无效的记录 ID")
    path = agents.home()
    for part in ("artifacts", rid, *children):
        if not isinstance(part, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", part):
            raise ValueError("存储位置无效")
        path = path / part
        if path.is_symlink():
            raise ValueError("存储目录是符号链接，已停止读写")
    return path


def trusted_file(rid, value, *children):
    if not isinstance(value, (str, Path)) or not value:
        return False
    path = Path(value)
    try:
        return (path.parent == folder(rid, *children) and
                not path.is_symlink() and path.is_file())
    except (OSError, ValueError):
        return False


def attachment_missing(rid, item):
    """Only on-disk evidence can go missing independently of the SQLite row."""
    capture = item.get("desktop_capture")
    if isinstance(capture, dict):
        return not trusted_file(rid, capture.get("crop_path"), "crops")
    if "duration_ms" in item:
        return not trusted_file(rid, item.get("path"), "recordings") or any(
            not trusted_file(rid, frame, "recordings") for frame in item.get("keyframe_paths", ())
        )
    return False


def write(path: Path, data: bytes):
    """Don't expose partially written files, including after a disk-full failure."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_path=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
            tmp_path=Path(tmp.name)
            tmp.write(data)
        os.replace(tmp_path,path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

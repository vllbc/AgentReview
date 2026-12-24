"""Local recording edits. Export once, then deliver the exact confirmed clip."""

from __future__ import annotations

import hashlib
import math
import os
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import artifacts, privacy
from .tool_paths import find_tool

MAX_BYTES = 50 * 1024 * 1024


def native_folder():
    return Path(os.getenv("AGENTREVIEW_HOME", Path.home() / "Library/Application Support/AgentReview")).expanduser()


def _private(info,*,directory=False):
    kind=stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink==1
    return kind and info.st_uid==os.geteuid() and not info.st_mode & 0o022


def _owned(path, extension):
    try:
        uuid.UUID(path.stem)
        return (path.suffix==extension and path.parent.resolve()==native_folder().resolve()
                and _private(native_folder().lstat(),directory=True) and _private(path.lstat()))
    except (OSError,ValueError):
        return False


def filters(entry):
    masks=privacy.regions(entry.get("masks"))
    start=float(entry.get("trim_start") or 0)
    end=float(entry.get("trim_end") or 0)
    if not (0 <= start < 86400 and (end == 0 or start < end <= 86400)):
        raise ValueError("录屏起止时间无效")
    options=(["-ss",str(start)] if start else [])+(["-t",str(end-start)] if end else [])
    if entry.get("mute"):
        options.append("-an")
    # Compute in source pixels, before any scaling. Round out and include a guard
    # band to avoid exposing glyph edges through chroma subsampling.
    video=[]
    for x,y,right,bottom in masks:
        video.append(
            f"drawbox=x=floor(iw*{x:.9f})-4:y=floor(ih*{y:.9f})-4:"
            f"w=ceil(iw*{right-x:.9f})+9:h=ceil(ih*{bottom-y:.9f})+9:"
            "color=0x18191d:t=fill")
    video.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    required=bool(options or masks or entry.get("minimal"))
    return options,",".join(video),required


def render(src,entry,output,*,require_export=False):
    options,video,required=filters(entry)
    ffmpeg=find_tool("ffmpeg")
    if not ffmpeg:
        if required or require_export:
            raise ValueError("裁剪、静音或遮挡需要 FFmpeg，未发送原片")
        return False
    command=[ffmpeg,"-nostdin","-v","error","-y","-i",str(src),*options,
             "-map","0:v:0"]
    if not entry.get("mute"):
        command.extend(["-map","0:a:0?","-c:a","aac"])
    command.extend(["-map_metadata","-1","-map_chapters","-1","-sn","-dn","-vf",video,
                    "-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",
                    "-movflags","+faststart",str(output)])
    try:
        result=subprocess.run(command,capture_output=True,check=False,timeout=90)
    except (OSError,subprocess.TimeoutExpired) as exc:
        raise ValueError("录屏导出失败或超时，请缩短选区时间后重试。未发送原片") from exc
    if not result.returncode and output.is_file() and output.stat().st_size>512:
        return True
    if required or require_export:
        raise ValueError("录屏编辑失败，请检查裁剪范围和 FFmpeg。未发送原片")
    return False


def duration(video_path, fallback_ms=0):
    probe=find_tool("ffprobe")
    if probe:
        try:
            out=subprocess.check_output([probe,"-v","error","-show_entries","format=duration",
                "-of","default=noprint_wrappers=1:nokey=1",str(video_path)],
                text=True,stderr=subprocess.DEVNULL,timeout=8)
            seconds=float(out.strip())
            if math.isfinite(seconds) and seconds>0:
                return seconds
        except (OSError,ValueError,subprocess.SubprocessError):
            pass
    return max(0.5,float(fallback_ms or 0)/1000.0)


def prepare(entry):
    src=Path(entry.get("video_path") or "")
    if not _owned(src,".mov"):
        raise ValueError("请重新打开本次录屏")
    with tempfile.TemporaryDirectory() as temp:
        exported=Path(temp)/"edited.mp4"
        render(src,entry,exported,require_export=True)
        if exported.stat().st_size>MAX_BYTES:
            raise ValueError("导出录屏超过 50 MB，请缩短片段再试")
        content=exported.read_bytes()
        start=float(entry.get("trim_start") or 0)
        end=float(entry.get("trim_end") or 0)
        fallback_ms=max(0,(end*1000 or float(entry.get("duration_ms") or 0))-start*1000)
        seconds=duration(exported,fallback_ms)
        output=src.with_name(str(uuid.uuid4()).upper()+".mp4")
        artifacts.write(output,content)
    return {"video_path":str(output),"prepared_digest":hashlib.sha256(content).hexdigest(),
            "duration_ms":round(seconds*1000),"owned_recording":True,
            "minimal":bool(entry.get("masks") or entry.get("minimal")),
            "masked_count":len(entry.get("masks") or []),"muted":bool(entry.get("mute")),
            "trim_offset":start}


def read_preview(src,entry):
    if not _owned(src,".mp4") or src.stat().st_size>MAX_BYTES:
        raise ValueError("录屏预览不存在或过大，请重新导出")
    if entry.get("masks") or entry.get("trim_start") or entry.get("trim_end") or entry.get("mute"):
        raise ValueError("预览后设置发生变化，请重新导出")
    data=src.read_bytes()
    if not data or hashlib.sha256(data).hexdigest()!=entry.get("prepared_digest"):
        raise ValueError("录屏预览文件发生变化，请重新导出")
    return data


def read_queue_image(item,*,baseline=False):
    """Resolve an immutable native attachment by UUID. The caller can't choose a path."""
    key="baseline_id" if baseline else "media_id"
    digest=item.get("baseline_digest" if baseline else "image_digest")
    value=item.get(key)
    if not isinstance(value,str) or not isinstance(digest,str) or len(digest)!=64:
        raise ValueError("队列附件信息不完整，请重新选择")
    try:
        if str(uuid.UUID(value))!=value.lower():
            raise ValueError
    except ValueError as exc:
        raise ValueError("队列截图编号无效") from exc
    root=native_folder()
    folder=root/"queue-media"
    path=folder/f"{value}.png"
    try:
        if not (_private(root.lstat(),directory=True) and _private(folder.lstat(),directory=True)
                and _private(path.lstat())):
            raise ValueError("队列附件丢失或权限异常，请恢复原图后重试")
        # Verify the opened file too. Never follow a replaced link.
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as file:
            if not _private(os.fstat(file.fileno())):
                raise ValueError("队列附件权限异常，请恢复原图后重试")
            content=file.read(128 * 1024 * 1024 + 1)
    except OSError as exc:
        raise ValueError("队列附件丢失，请恢复原图后重试") from exc
    if (len(content)>128*1024*1024 or not content.startswith(b"\x89PNG\r\n\x1a\n")
            or hashlib.sha256(content).hexdigest()!=digest):
        raise ValueError("队列截图已变化或损坏，已停止发送。请核对后移除或恢复原图")
    return content

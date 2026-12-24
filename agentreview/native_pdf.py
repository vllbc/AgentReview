"""Use the standalone application's PDFKit helper when PDFium isn't installed."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image


def helper() -> Path | None:
    from .standalone import app_path

    if app := app_path():
        path = app / "Contents/Helpers/agentreview-pdf"
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def read(data: bytes, *, raster: bool = False):
    """Send only PDF bytes. The helper never sees the user's source filename."""
    from .structure import _norm_box

    binary = helper()
    if not binary:
        raise ValueError(
            "渲染 PDF / Office 文档需要安装可选扩展，请运行 agentreview install-extras docs"
        )
    if not data or len(data) > 100_000_000:
        raise ValueError("PDF 为空或超过 100 MB")
    try:
        with tempfile.TemporaryDirectory(prefix="ar-pdf-") as scratch:
            result = subprocess.run(
                [str(binary), *(["--render"] if raster else [])],
                input=data,
                capture_output=True,
                cwd=scratch,
                timeout=60 if raster else 15,
                check=True,
            )
            lines = json.loads(result.stdout)
            images, pages = [], {}
            for num, page in enumerate(lines, 1):
                pages[num] = [
                    {
                        "kind": "pdf_text",
                        "page": num,
                        "block_index": i,
                        "text": row["text"],
                        "box": _norm_box(*row["box"]),
                    }
                    for i, row in enumerate(page)
                ]
                if raster:
                    with Image.open(Path(scratch) / f"{num}.png") as image:
                        images.append(image.convert("RGB"))
            return images, pages
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "PDF 无法读取，请检查文件是否加密、损坏或超过 100 页，也可安装 agentreview install-extras docs"
        ) from exc

"""Multimodal vision token optimizer, keyframe deduplicator, and savings tracker."""

from __future__ import annotations

import io
import json
import math
import os
import struct
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageChops

from . import agents

_PREFS_LOCK = threading.Lock()
_PNG_SIG = b"\x89PNG\r\n\x1a\n"

VISION_MODES: dict[str, int | None] = {
    "eco": 756,       # 27 * 28 — ~75% Claude token savings, still crisp for UI text
    "balanced": 1008, # 36 * 28 — ~60% Claude token savings, razor-sharp 11px text (default)
    "original": None, # No downscaling (full Retina pixels)
}
DEFAULT_VISION_MODE = "balanced"


def _prefs_path() -> Path:
    return agents.home() / "prefs.json"


def _load_prefs() -> dict:
    p = _prefs_path()
    if p.is_file():
        with suppress(OSError, ValueError):
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    return {}


def _save_prefs(data: dict) -> None:
    p = _prefs_path()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", dir=p.parent, prefix=".prefs-", suffix=".tmp", delete=False, encoding="utf-8"
        ) as f:
            tmp_path = Path(f.name)
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp_path, p)
    except OSError:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
        raise


def vision_mode() -> str:
    mode = _load_prefs().get("vision_mode")
    return mode if mode in VISION_MODES else DEFAULT_VISION_MODE


def set_vision_mode(mode: str) -> dict:
    if mode not in VISION_MODES:
        raise ValueError(f"不支持的省 Token 模式: {mode}")
    with _PREFS_LOCK:
        prefs = _load_prefs()
        prefs["vision_mode"] = mode
        _save_prefs(prefs)
    return {"ok": True, "vision_mode": mode, **token_savings_stats()}


def estimate_vision_tokens(width: int, height: int) -> dict[str, int]:
    """Estimate vision input tokens for Claude (28px patches) and OpenAI (512px tiles)."""
    w, h = max(1, int(width)), max(1, int(height))
    # Claude: server-side cap 1568 long edge, 28x28 patch grid
    long_edge = max(w, h)
    if long_edge > 1568:
        scale = 1568.0 / long_edge
        cw, ch = max(1, round(w * scale)), max(1, round(h * scale))
    else:
        cw, ch = w, h
    claude_tokens = math.ceil(cw / 28) * math.ceil(ch / 28)

    # OpenAI high-detail: fit 2048x2048, then shortest side <= 768, 512px tiles
    ow, oh = w, h
    if max(ow, oh) > 2048:
        s = 2048.0 / max(ow, oh)
        ow, oh = max(1, round(ow * s)), max(1, round(oh * s))
    if min(ow, oh) > 768:
        s = 768.0 / min(ow, oh)
        ow, oh = max(1, round(ow * s)), max(1, round(oh * s))
    openai_tokens = 85 + 170 * math.ceil(ow / 512) * math.ceil(oh / 512)

    return {"claude": claude_tokens, "openai": openai_tokens}


def _fast_png_size(raw: bytes) -> tuple[int, int] | None:
    """Read PNG dimensions from IHDR in O(1) without allocating a PIL decoder."""
    if len(raw) >= 33 and raw[:8] == _PNG_SIG and raw[12:16] == b"IHDR":
        w, h = struct.unpack(">II", raw[16:24])
        if w > 0 and h > 0 and b"IEND" in raw[-16:]:
            return w, h
    return None


def _resolve_orig_size(orig_size, cur_w: int, cur_h: int) -> tuple[int, int]:
    if (
        isinstance(orig_size, (list, tuple))
        and len(orig_size) == 2
        and int(orig_size[0]) >= cur_w
        and int(orig_size[1]) >= cur_h
    ):
        return int(orig_size[0]), int(orig_size[1])
    return cur_w, cur_h


def optimize_image_for_ai(
    raw_png_bytes: bytes,
    mode: str | None = None,
    *,
    orig_size: tuple[int, int] | list[int] | None = None,
) -> tuple[bytes, dict]:
    """Downscale Retina captures to 28px-aligned dimensions while keeping UI text crisp."""
    active_mode = mode if mode in VISION_MODES else vision_mode()
    max_side = VISION_MODES[active_mode]
    fast_dims = _fast_png_size(raw_png_bytes)
    if fast_dims is not None and (not max_side or max(fast_dims) <= max_side):
        cur_w, cur_h = fast_dims
        if cur_w * cur_h > 32_000_000:
            raise ValueError("请选择较小的截图")
        new_w, new_h = cur_w, cur_h
        out_bytes = raw_png_bytes
    else:
        with Image.open(io.BytesIO(raw_png_bytes)) as im:
            if im.format != "PNG" or im.width * im.height > 32_000_000:
                raise ValueError("请选择较小的截图")
            cur_w, cur_h = im.size
            new_w, new_h = cur_w, cur_h
            if max_side and max(cur_w, cur_h) > max_side:
                rgb = im.convert("RGB")
                ratio = max_side / float(max(cur_w, cur_h))
                # Align to the patch grid only if it will not distort a narrow crop.
                # Keep this in sync with pngForAIImage in Desktop.m.
                def dimension(edge):
                    scaled = max(1, math.floor(edge * ratio + 0.5))
                    rounded = scaled // 28 * 28
                    return rounded if rounded >= scaled * 0.98 else scaled

                new_w, new_h = dimension(cur_w), dimension(cur_h)
                rgb = rgb.resize((new_w, new_h), Image.Resampling.BICUBIC)
                out = io.BytesIO()
                rgb.save(out, "PNG", optimize=False, compress_level=1)
                out_bytes = out.getvalue()
            else:
                out_bytes = raw_png_bytes
    orig_w, orig_h = _resolve_orig_size(orig_size, cur_w, cur_h)
    before_tok = estimate_vision_tokens(orig_w, orig_h)
    after_tok = estimate_vision_tokens(new_w, new_h)
    return out_bytes, {
        "mode": active_mode,
        "orig_size": [orig_w, orig_h],
        "ai_size": [new_w, new_h],
        "tokens_before": before_tok["claude"],
        "tokens_after": after_tok["claude"],
        "tokens_saved": max(0, before_tok["claude"] - after_tok["claude"]),
        "openai_saved": max(0, before_tok["openai"] - after_tok["openai"]),
        "bytes_before": len(raw_png_bytes),
        "bytes_after": len(out_bytes),
    }


def _thumb64(im: Image.Image) -> Image.Image:
    return im.convert("L").resize((64, 64), Image.Resampling.BILINEAR, reducing_gap=2.0)


def _thumb_mad(ga: Image.Image, gb: Image.Image) -> float:
    diff = ImageChops.difference(ga, gb)
    hist = diff.histogram()
    return sum(i * c for i, c in enumerate(hist)) / float(sum(hist) or 1)


def dedup_keyframes(
    frames_bytes: list[bytes], *, max_side: int = 756, mad_threshold: float = 3.0
) -> tuple[list[bytes], dict]:
    """Optimize recording keyframes and drop visually redundant duplicate frames."""
    kept_bytes: list[bytes] = []
    last_thumb: Image.Image | None = None
    tokens_before = 0
    tokens_after = 0
    dropped = 0

    for raw in frames_bytes:
        with suppress(OSError, ValueError), Image.open(io.BytesIO(raw)) as im:
            tokens_before += estimate_vision_tokens(*im.size)["claude"]
            thumb = _thumb64(im)
            if last_thumb is not None and _thumb_mad(last_thumb, thumb) < mad_threshold:
                dropped += 1
                continue
            rgb = im.convert("RGB")
            if max(rgb.size) > max_side:
                ratio = max_side / float(max(rgb.size))
                nw = max(28, (round(rgb.width * ratio) // 28) * 28)
                nh = max(28, (round(rgb.height * ratio) // 28) * 28)
                rgb = rgb.resize((nw, nh), Image.Resampling.BICUBIC)
            buf = io.BytesIO()
            rgb.save(buf, "PNG", optimize=False, compress_level=1)
            kept_bytes.append(buf.getvalue())
            last_thumb = thumb
            tokens_after += estimate_vision_tokens(*rgb.size)["claude"]

    return kept_bytes, {
        "total": len(frames_bytes),
        "kept": len(kept_bytes),
        "dropped": dropped,
        "tokens_saved": max(0, tokens_before - tokens_after),
    }


def record_token_savings(
    *, vision_saved: int = 0, locator_saved: int = 0, keyframe_saved: int = 0
) -> None:
    add = max(0, int(vision_saved)) + max(0, int(locator_saved)) + max(0, int(keyframe_saved))
    if add <= 0:
        return
    with _PREFS_LOCK, suppress(OSError, ValueError):
        prefs = _load_prefs()
        stats = prefs.get("token_savings")
        if not isinstance(stats, dict):
            stats = {}
        stats["total_saved"] = int(stats.get("total_saved") or 0) + add
        stats["vision_saved"] = int(stats.get("vision_saved") or 0) + max(0, int(vision_saved))
        stats["locator_saved"] = int(stats.get("locator_saved") or 0) + max(0, int(locator_saved))
        stats["keyframe_saved"] = int(stats.get("keyframe_saved") or 0) + max(
            0, int(keyframe_saved)
        )
        prefs["token_savings"] = stats
        _save_prefs(prefs)


def format_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(max(0, int(n)))


def token_savings_stats() -> dict:
    prefs = _load_prefs()
    mode = prefs.get("vision_mode")
    if mode not in VISION_MODES:
        mode = DEFAULT_VISION_MODE
    stats = prefs.get("token_savings") if isinstance(prefs.get("token_savings"), dict) else {}
    total = int(stats.get("total_saved") or 0)
    return {
        "vision_mode": mode,
        "tokens_saved_total": total,
        "estimated_visual_savings": format_tokens(
            int(stats.get("vision_saved") or 0) + int(stats.get("keyframe_saved") or 0)
        ),
        "tokens_saved_formatted": format_tokens(total),
        "vision_saved": int(stats.get("vision_saved") or 0),
        "locator_saved": int(stats.get("locator_saved") or 0),
        "keyframe_saved": int(stats.get("keyframe_saved") or 0),
    }

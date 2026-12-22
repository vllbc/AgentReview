"""Desktop Before/After pixel-diff visual verification & regression loop."""

from __future__ import annotations

import io
import time
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from . import agents, desktop, messages, server


def _compute_ssim_fast(img_a: Image.Image, img_b: Image.Image) -> float:
    """Fast local 8x8 block luminance SSIM (0.0..1.0) in pure Python + PIL."""
    size = 96
    bs = 8
    ga = img_a.convert("L").resize((size, size), Image.Resampling.BILINEAR)
    gb = img_b.convert("L").resize((size, size), Image.Resampling.BILINEAR)
    pa = ga.tobytes()
    pb = gb.tobytes()
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    total_ssim = 0.0
    blocks = 0
    for by in range(0, size, bs):
        for bx in range(0, size, bs):
            sa = sb = sa2 = sb2 = sab = 0.0
            for dy in range(bs):
                row = (by + dy) * size + bx
                for dx in range(bs):
                    va = pa[row + dx]
                    vb = pb[row + dx]
                    sa += va
                    sb += vb
                    sa2 += va * va
                    sb2 += vb * vb
                    sab += va * vb
            n = bs * bs
            mu_a = sa / n
            mu_b = sb / n
            var_a = max(0.0, sa2 / n - mu_a * mu_a)
            var_b = max(0.0, sb2 / n - mu_b * mu_b)
            cov = sab / n - mu_a * mu_b
            num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
            den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
            total_ssim += 1.0 if den <= 0 else max(0.0, min(1.0, num / den))
            blocks += 1
    return total_ssim / max(1, blocks)


def compare_crops(
    before_bytes: bytes, after_bytes: bytes, *, diff_threshold: int = 18
) -> tuple[bytes, dict]:
    """Compare Before & After desktop crops and render a translucent diff heatmap PNG."""
    with Image.open(io.BytesIO(before_bytes)) as b_im, Image.open(
        io.BytesIO(after_bytes)
    ) as a_im:
        before = b_im.convert("RGB")
        after = a_im.convert("RGB")
        if before.size != after.size:
            after = after.resize(before.size, Image.Resampling.LANCZOS)

        w, h = before.size
        diff_rgb = ImageChops.difference(before, after)
        r, g, b = diff_rgb.split()
        max_ch = ImageChops.lighter(ImageChops.lighter(r, g), b)
        mask = max_ch.point(lambda v: 255 if v > diff_threshold else 0)

        hist = mask.histogram()
        changed_px = hist[255] if len(hist) > 255 else 0
        total_px = max(1, w * h)
        changed_ratio = changed_px / float(total_px)
        ssim = _compute_ssim_fast(before, after)

        bbox = mask.getbbox()
        changed_box = None
        if bbox:
            x0, y0, x1, y1 = bbox
            changed_box = [
                round(x0 / w, 4),
                round(y0 / h, 4),
                round((x1 - x0) / w, 4),
                round((y1 - y0) / h, 4),
            ]

        # Render crisp visual diff overlay: muted After + glowing emerald/crimson diff highlight
        base = after.convert("RGBA")
        # Dim unchanged background slightly so diffs pop
        dim = Image.new("RGBA", (w, h), (12, 16, 28, 64))
        overlay = Image.alpha_composite(base, dim)
        highlight_color = (16, 185, 129, 175) if changed_ratio >= 0.002 else (245, 158, 11, 150)
        hl = Image.new("RGBA", (w, h), highlight_color)
        overlay.paste(hl, (0, 0), mask)
        if bbox:
            draw = ImageDraw.Draw(overlay)
            pad = max(2, int(min(w, h) * 0.01))
            draw.rectangle(
                (
                    max(0, bbox[0] - pad),
                    max(0, bbox[1] - pad),
                    min(w - 1, bbox[2] + pad),
                    min(h - 1, bbox[3] + pad),
                ),
                outline=(52, 211, 153, 240),
                width=max(2, round(min(w, h) / 220.0)),
            )
        buf = io.BytesIO()
        overlay.convert("RGB").save(buf, "PNG", optimize=True, compress_level=5)
        diff_png = buf.getvalue()

        if changed_ratio < 0.002:
            verdict = "no_change"
            summary = "选区内像素几乎无变化（<0.2%），修改可能尚未生效或未刷新"
        elif changed_ratio > 0.85 and ssim < 0.25:
            verdict = "window_mismatch"
            summary = "画面差异过大（可能窗口已切换或滚动），请切回原页面后重新验收"
        else:
            verdict = "changed"
            summary = f"选区内变更 {changed_ratio * 100:.1f}% · 结构保持 {ssim * 100:.1f}%"

        return diff_png, {
            "changed_ratio": round(changed_ratio, 4),
            "changed_pct": round(changed_ratio * 100, 1),
            "ssim": round(ssim, 4),
            "similarity_pct": round(ssim * 100, 1),
            "changed_box": changed_box,
            "verdict": verdict,
            "summary": summary,
            "size": [w, h],
        }


def _before_crop_for_review(con, rid: str, s: dict) -> tuple[str, bytes, dict]:
    comments = s.get("comments") or []
    if not comments:
        raise ValueError("该记录没有截图批注可用于对比验收")
    c = comments[0]
    elems = server.page_elements(con, rid, c.get("version", 1), c.get("page", 1))
    el = elems[0] if elems else {}
    # Prefer clean pre-markup baseline so user arrows/boxes never trigger false diffs.
    for key in ("raw_before_path", "crop_path"):
        p = el.get(key) or ""
        if p and Path(p).is_file():
            return p, Path(p).read_bytes(), el
    raw = server.image(con, rid, c.get("version", 1), c.get("page", 1))
    out_dir = agents.home() / "artifacts" / rid / "crops"
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    fallback = out_dir / f"before-{c['id']}.png"
    fallback.write_bytes(raw)
    return str(fallback), raw, el


def _normalize_after_png(after_png_bytes: bytes, max_edge: int = 1600) -> bytes:
    """Proportionally cap After capture dimensions for crisp display and fast disk I/O."""
    with suppress(OSError, ValueError), Image.open(io.BytesIO(after_png_bytes)) as im:
        w, h = im.size
        if max(w, h) > max_edge:
            scale = max_edge / float(max(w, h))
            nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
            resized = im.convert("RGB").resize((nw, nh), Image.Resampling.BICUBIC)
            buf = io.BytesIO()
            resized.save(buf, "PNG", optimize=False, compress_level=3)
            return buf.getvalue()
    return after_png_bytes


def verify_desktop_capture(rid: str, after_png_bytes: bytes) -> dict:
    """Compare a newly captured After screenshot against the review's Before crop."""
    clean_after = _normalize_after_png(after_png_bytes)
    with server.db(True) as con:
        s = server.get(con, rid)
        before_path, before_bytes, el = _before_crop_for_review(con, rid, s)
        diff_png, metrics = compare_crops(before_bytes, clean_after)

        vdir = agents.home() / "artifacts" / rid / "verify"
        vdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        after_path = vdir / "after.png"
        diff_path = vdir / "diff.png"
        after_path.write_bytes(clean_after)
        diff_path.write_bytes(diff_png)

        verification = {
            **metrics,
            "before_path": before_path,
            "after_path": str(after_path),
            "diff_path": str(diff_path),
            "verified_at": time.time(),
            "accepted": False,
        }
        s["verification"] = verification
        s["pending_verify"] = False
        server.save(con, s)

    return {
        "ok": True,
        "id": rid,
        "name": s.get("name") or "Desktop",
        "note": (s.get("comments") or [{}])[0].get("text", ""),
        "agent": s.get("agent") or "",
        "application": el.get("application") or "",
        "screen_rect": el.get("screen_rect"),
        **verification,
    }


def pending_verification() -> dict | None:
    """Return the most recent completed desktop review awaiting visual verification."""
    db_file = agents.home() / "review.db"
    if not db_file.is_file():
        return None
    now = time.time()
    with server.db() as con:
        rows = con.execute(
            "SELECT data FROM reviews ORDER BY rowid DESC LIMIT 12"
        ).fetchall()
        for (raw,) in rows:
            with suppress(ValueError):
                s = server.json.loads(raw)
                if not s.get("desktop") or not s.get("pending_verify"):
                    continue
                completed_at = float(s.get("completed_at") or 0)
                if completed_at and (now - completed_at) > 900:
                    continue
                comments = s.get("comments") or []
                if not comments:
                    continue
                c = comments[0]
                elems = server.page_elements(
                    con, s["id"], c.get("version", 1), c.get("page", 1)
                )
                el = elems[0] if elems else {}
                rect = el.get("screen_rect")
                if not isinstance(rect, list) or len(rect) != 4:
                    continue
                return {
                    "id": s["id"],
                    "name": s.get("name") or "Desktop",
                    "note": c.get("text", ""),
                    "agent": s.get("agent") or "",
                    "application": el.get("application") or "",
                    "bundle_id": el.get("bundle_id") or "",
                    "screen_rect": rect,
                    "completed_at": completed_at,
                }
    return None


def accept_verification(rid: str) -> dict:
    with server.db(True) as con:
        s = server.get(con, rid)
        s["pending_verify"] = False
        if isinstance(s.get("verification"), dict):
            s["verification"]["accepted"] = True
        for item in s.get("comments", []) + s.get("recordings", []):
            item["status"] = "accepted"
        server.recompute_status(s)
        server.save(con, s)
    return {"ok": True, "id": rid, "status": s["status"]}


def reject_verification(rid: str, reason: str, target: str | None) -> dict:
    """Send Before/After/Diff + failure reason back into the active agent session."""
    with server.db() as con:
        s = server.get(con, rid)
        v = s.get("verification") or {}
        comments = s.get("comments") or []
        orig_note = comments[0].get("text", "") if comments else ""
        elems = (
            server.page_elements(
                con, rid, comments[0].get("version", 1), comments[0].get("page", 1)
            )
            if comments
            else []
        )
        el = elems[0] if elems else {}
    # Use clean after.png (not dimmed green diff.png) as Round 2's baseline image
    # so Round 2 visual verification compares clean pixels instead of green overlay.
    after_path = v.get("after_path") or ""
    diff_path = v.get("diff_path") or ""
    img_path = after_path if (after_path and Path(after_path).is_file()) else diff_path
    if not img_path or not Path(img_path).is_file():
        raise ValueError("缺少对比差异图，请重新截取验收")

    import base64

    note = (reason or "").strip()
    summary = v.get("summary") or ""
    combined = f"[视觉验收未通过，请继续修复] 原要求：{orig_note}"
    if summary:
        combined += f"\n自动像素检测：{summary}"
    if note:
        combined += f"\n补充说明：{note}"
    path_parts = []
    if v.get("before_path"):
        path_parts.append(f"Before: {v['before_path']}")
    if after_path:
        path_parts.append(f"After: {after_path}")
    if diff_path:
        path_parts.append(f"Diff: {diff_path}")
    if path_parts:
        combined += "\n" + " | ".join(path_parts)

    payload = {
        "text": combined[:4000],
        "application": el.get("application"),
        "bundle_id": el.get("bundle_id"),
        "url": el.get("url"),
        "window": el.get("window"),
        "document": el.get("document"),
        "ocr_text": el.get("ocr_text"),
        "screen_rect": el.get("screen_rect"),
        "window_rect": el.get("window_rect"),
        "relative_box": el.get("relative_box"),
        "size_pt": el.get("size_pt"),
        "scale": el.get("scale"),
        "appearance": el.get("appearance"),
        "element": el.get("element"),
        "png": base64.b64encode(Path(img_path).read_bytes()).decode("ascii"),
    }
    res = desktop.send(payload, target)
    with server.db(True) as con:
        s_old = server.get(con, rid)
        if isinstance(s_old.get("verification"), dict):
            s_old["verification"]["rejected"] = True
            s_old["verification"]["accepted"] = False
            s_old["verification"]["rejected_at"] = time.time()
        s_old["pending_verify"] = False
        server.save(con, s_old)
    delivered = True if not target else (res.get("delivery") in ("sent", "launched"))
    return {"ok": delivered, **res}


def review_verify_anchor(rid: str) -> dict | None:
    """Return capture anchor for a given review ID so History Detail can trigger 1-click Verify."""
    with server.db() as con:
        s = server.get(con, rid)
        comments = s.get("comments") or []
        if not comments:
            return None
        c = comments[0]
        elems = server.page_elements(con, rid, c.get("version", 1), c.get("page", 1))
        el = elems[0] if elems else {}
        rect = el.get("screen_rect")
        if not isinstance(rect, list) or len(rect) != 4:
            return None
        return {
            "id": rid,
            "name": s.get("name") or "Desktop",
            "note": c.get("text", ""),
            "screen_rect": rect,
            "application": el.get("application") or "",
            "verification": s.get("verification"),
        }


def format_verify_markdown(rep: dict) -> str:
    return (
        f"# AgentReview 视觉验收报告\n"
        f"- **结果**: {rep.get('summary', '')}\n"
        f"- **Before**: {messages._code_span(rep.get('before_path', ''))}\n"
        f"- **After**: {messages._code_span(rep.get('after_path', ''))}\n"
        f"- **Diff**: {messages._code_span(rep.get('diff_path', ''))}\n"
    )

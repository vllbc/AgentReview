"""Desktop Before/After pixel-diff visual verification & regression loop."""

from __future__ import annotations

import io
import math
import time
import uuid
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from . import agents, artifacts, desktop, evidence, messages, privacy, server, work


def _compute_ssim_fast(img_a: Image.Image, img_b: Image.Image, valid: Image.Image | None = None) -> float:
    """Fast local 8x8 block luminance SSIM (0.0..1.0) in pure Python + PIL."""
    size = 96
    bs = 8
    def thumbnail(image):
        grey = image.convert("L")
        if valid is None:
            return grey.resize((size,size),Image.Resampling.BILINEAR)
        # Let Pillow resample premultiplied alpha so excluded colors cannot
        # bleed into the luminance statistics of adjacent areas.
        grey.putalpha(valid)
        return grey.resize((size,size),Image.Resampling.BILINEAR).getchannel("L")
    ga,gb = thumbnail(img_a),thumbnail(img_b)
    weights = valid.resize((size,size),Image.Resampling.BILINEAR).tobytes() if valid is not None else None
    pa = ga.tobytes()
    pb = gb.tobytes()
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    total_ssim = 0.0
    blocks = 0
    for by in range(0, size, bs):
        for bx in range(0, size, bs):
            sa = sb = sa2 = sb2 = sab = n = 0.0
            for dy in range(bs):
                row = (by + dy) * size + bx
                for dx in range(bs):
                    va = pa[row + dx]
                    vb = pb[row + dx]
                    weight = weights[row + dx] / 255 if weights else 1
                    n += weight
                    sa += va * weight
                    sb += vb * weight
                    sa2 += va * va * weight
                    sb2 += vb * vb * weight
                    sab += va * vb * weight
            if not n:
                continue
            mu_a = sa / n
            mu_b = sb / n
            var_a = max(0.0, sa2 / n - mu_a * mu_a)
            var_b = max(0.0, sb2 / n - mu_b * mu_b)
            cov = sab / n - mu_a * mu_b
            num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
            den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
            total_ssim += n * (1.0 if den <= 0 else max(0.0, min(1.0, num / den)))
            blocks += n
    return total_ssim / max(1, blocks)


def _included(size,regions):
    if not regions:
        return None
    valid = Image.new("L",size,255)
    pen=ImageDraw.Draw(valid)
    w,h=size
    for x,y,r,b in regions:
        pen.rectangle((math.floor(w*x),math.floor(h*y),math.ceil(w*r)-1,math.ceil(h*b)-1),fill=0)
    if valid.getbbox() is None:
        raise ValueError("已忽略整个画面，请至少留下一处需要比较的区域")
    return valid


def compare_crops(
    before_bytes: bytes, after_bytes: bytes, *, diff_threshold: int = 18, ignore_regions=None, masks=None
) -> tuple[bytes, dict]:
    """Compare Before & After desktop crops and render a translucent diff heatmap PNG."""
    with (
        Image.open(io.BytesIO(before_bytes)) as b_im,
        Image.open(io.BytesIO(after_bytes)) as a_im,
    ):
        before = b_im.convert("RGB")
        after = a_im.convert("RGB")
        ignored=privacy.regions(ignore_regions)
        protected=privacy.regions(masks)
        # Padding is applied by the privacy renderer on both input resolutions.
        # Exclude those pixels from the denominator as well as from the heatmap.
        px=3/min(before.width,after.width)
        py=3/min(before.height,after.height)
        excluded=ignored+[(max(0,x-px),max(0,y-py),min(1,r+px),min(1,b+py))
                          for x,y,r,b in protected]
        valid=_included(before.size,excluded)
        if before.size != after.size:
            if excluded:
                after.putalpha(_included(after.size,excluded))
            after = after.resize(before.size, Image.Resampling.LANCZOS).convert("RGB")
        w,h=before.size
        diff_rgb = ImageChops.difference(before, after)
        r, g, b = diff_rgb.split()
        max_ch = ImageChops.lighter(ImageChops.lighter(r, g), b)
        mask = max_ch.point(lambda v: 255 if v > diff_threshold else 0)

        if valid is not None:
            mask=ImageChops.darker(mask,valid)
        hist = mask.histogram()
        changed_px = hist[255] if len(hist) > 255 else 0
        total_px = w*h if valid is None else valid.histogram()[255]
        changed_ratio = changed_px / float(total_px)
        ssim = _compute_ssim_fast(before, after, valid)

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

        # Color marks differences only. The user decides whether a fix is correct.
        base = after.convert("RGBA")
        # Dim unchanged background slightly so diffs pop
        dim = Image.new("RGBA", (w, h), (12, 16, 28, 64))
        overlay = Image.alpha_composite(base, dim)
        if valid is not None:
            overlay.paste((58,64,77,255),(0,0,w,h),ImageChops.invert(valid))
        highlight_color = (245,158,11,200)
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
                outline=(255, 181, 55, 240),
                width=max(2, round(min(w, h) / 220.0)),
            )
        buf = io.BytesIO()
        overlay.convert("RGB").save(buf, "PNG", compress_level=3)
        diff_png = buf.getvalue()

        if changed_ratio < 0.002:
            verdict = "no_change"
            summary = "选区内像素几乎无变化（<0.2%），修改可能尚未生效或未刷新"
        elif changed_ratio > 0.85 and ssim < 0.25:
            verdict = "window_mismatch"
            summary = "画面差异过大（可能窗口已切换或滚动），请切回原页面后重新验收"
        else:
            verdict = "changed"
            summary = (
                f"选区内变更 {changed_ratio * 100:.1f}% · 结构保持 {ssim * 100:.1f}%"
            )

        if protected:
            summary+=f" · 已排除 {len(protected)} 处遮挡"
        if ignored:
            summary+=f" · 已忽略 {len(ignored)} 处"
        return diff_png, {
            "compared_pixels":total_px,
            "masked_regions":len(protected),
            "ignored_pixels":w*h-total_px,
            "ignore_regions":[list(box) for box in ignored],
            "changed_pixels":changed_px,
            "changed_ratio": round(changed_ratio, 4),
            "changed_pct": round(changed_ratio * 100, 1),
            "ssim": round(ssim, 4),
            "similarity_pct": round(ssim * 100, 1),
            "changed_box": changed_box,
            "verdict": verdict,
            "summary": summary,
            "size": [w, h],
        }


def _select(s, cid=None, recordings=False):
    items = s["comments"] + (s.get("recordings", []) if recordings else [])
    if cid:
        for item in items:
            if item["id"] == cid:
                return item
        raise ValueError("批注已变化，请刷新历史")
    if len(items) != 1:
        raise ValueError("请选择一条批注进行验收")
    return items[0]


def _waiting(s):
    return [
        c
        for c in s["comments"] + s.get("recordings", [])
        if c["status"] != "accepted" and not c.get("follow_up")
    ]


def _comment_element(con, rid: str, c: dict) -> dict:
    if isinstance(c.get("desktop_capture"), dict):
        return c["desktop_capture"]
    elems = server.page_elements(con, rid, c.get("version", 1), c.get("page", 1))
    return elems[0] if elems else {}


def _before_crop_for_review(con, rid: str, c: dict) -> tuple[str, bytes, dict]:
    el = _comment_element(con, rid, c)
    # Prefer clean pre-markup baseline so user arrows/boxes never trigger false diffs.
    for key in (
        ("raw_before_path", "crop_path") if el.get("baseline_safe") else ("crop_path",)
    ):
        p = el.get(key) or ""
        if artifacts.trusted_file(rid,p,"crops"):
            return p, Path(p).read_bytes(), el
        if p and key=="raw_before_path":
            raise ValueError("验收底图已丢失，无法使用带标记的图片自动比较")
    raw = server.image(con, rid, c.get("version", 1), c.get("page", 1))
    out_dir = artifacts.folder(rid,"crops")
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    fallback = out_dir / f"before-{c['id']}.png"
    artifacts.write(fallback,raw)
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


def _validate_snapshot(s, item, expected=None):
    if s.get("status")=="transferred":
        raise ValueError("已转交的历史记录为只读，请查看新批次")
    if (
        not s.get("desktop")
        and not isinstance(item.get("desktop_capture"), dict)
        and not (item.get("verification") or {}).get("auto_document_diff")
    ):
        raise ValueError("只有桌面批注可进行截图验收")
    if item.get("follow_up"):
        raise ValueError("本条已打回，请验收后续批次")
    if s.get("tracked_batch") and item.get("status")=="submitted":
        raise ValueError("任务还在处理中，请等处理者提交结果后验收")
    if item.get("rejecting_until",0)>time.time():
        raise ValueError("本条正在打回，请稍候")
    if expected and (item.get("verification") or {}).get("report_id") != expected:
        raise ValueError("验收报告已更新，请重新打开后再操作")


def _revision(s,c):
    return (s["version"],s.get("batch"),s.get("completed"),c.get("version"),
        c["status"],c.get("follow_up"),(c.get("verification") or {}).get("report_id"))


def anchor_info(el, c):
    # Never expose the window title or source metadata in the recapture request.
    previous=c.get("verification") or {}
    return {**{k:previous.get(k,el.get(k)) for k in
             ("screen_rect","window_rect","window_id","scale") if previous.get(k,el.get(k))},
            "bundle_id":el.get("bundle_id") or "",
            "has_masks":bool(el.get("masks")), "masks":el.get("masks") or [],
            "ignore_regions":previous.get("ignore_regions",[])}


def _delete_outputs(rid,cid,v):
    for key in ("before_path","after_path","diff_path"):
        path=v.get(key)
        if artifacts.trusted_file(rid,path,"verify",cid):
            with suppress(OSError):
                Path(path).unlink()


def verify_desktop_capture(rid: str, after_png_bytes: bytes | None, cid=None, *,
                           ignore_regions=None, expected=None, anchor=None) -> dict:
    """Compare outside SQLite's write transaction, then commit only if still current."""
    with server.db() as con:
        s=server.get(con,rid)
        c=_select(s,cid)
        _validate_snapshot(s,c,expected)
        if c["status"]=="accepted":
            raise ValueError("本条已验收通过")
        revision=_revision(s,c)
        before_path,before_bytes,el=_before_crop_for_review(con,rid,c)
        previous=c.get("verification") or {}
        context=anchor_info(el,c)
        if after_png_bytes is None:
            old=previous.get("after_path")
            if not expected or not artifacts.trusted_file(rid,old,"verify",c["id"]):
                raise ValueError("缺少本轮验收截图，请重新截取")
            after_png_bytes=Path(old).read_bytes()
        elif isinstance(anchor,dict):
            for key in ("screen_rect","window_rect"):
                rect=evidence._clean_rect(anchor.get(key))
                if rect and all(math.isfinite(v) for v in rect) and min(rect[2:])>0:
                    context[key]=rect
            if isinstance(anchor.get("window_id"),int) and anchor["window_id"]>0:
                context["window_id"]=anchor["window_id"]
            if isinstance(anchor.get("scale"),(int,float)) and 0.5<=anchor["scale"]<=4:
                context["scale"]=anchor["scale"]
    masks=el.get("masks")
    if ignore_regions is None:
        ignore_regions=context.get("ignore_regions")
    with Image.open(io.BytesIO(before_bytes)) as before,Image.open(io.BytesIO(after_png_bytes)) as after:
        if after.format!="PNG" or after.width*after.height>64_000_000:
            raise ValueError("请提供有效的 PNG 验收截图")
        width,height=el.get("orig_size") or before.size
        if abs((width/height)/(after.width/after.height)-1)>0.04:
            raise ValueError("验收区域比例已变化，请按原比例重新框选" + ("以安全复用原遮挡" if masks else ""))
    clean_after=_normalize_after_png(privacy.mask_image(after_png_bytes,masks))
    if masks:
        before_bytes=privacy.mask_image(before_bytes,masks)
        clean_after=privacy.mask_image(clean_after,masks)
    diff_png,metrics=compare_crops(before_bytes,clean_after,ignore_regions=ignore_regions,masks=masks)
    vdir=artifacts.folder(rid,"verify",c["id"])
    report_id=uuid.uuid4().hex
    # Separate file names keep an older, already open report consistent until commit.
    after_path=vdir/f"{report_id}-after.png"
    diff_path=vdir/f"{report_id}-diff.png"
    verification={**context,**metrics,"report_id":report_id,"comment_id":c["id"],
        "before_path":before_path,"after_path":str(after_path),"diff_path":str(diff_path),
        "verified_at":time.time(),"accepted":False}
    try:
        artifacts.write(after_path,clean_after)
        artifacts.write(diff_path,diff_png)
        with server.db(True) as con:
            s=server.get(con,rid)
            c=_select(s,c["id"])
            _validate_snapshot(s,c,expected)
            if revision!=_revision(s,c):
                raise ValueError("批注状态已变化，请刷新后再验收")
            work.event(s,"verified",item=c)
            c["verification"]=verification
            s["verification"]=verification
            server.save(con,s)
    except Exception:
        _delete_outputs(rid,c["id"],verification)
        raise
    _delete_outputs(rid,c["id"],previous)
    return {"ok":True,"id":rid,"name":s.get("name") or "Desktop",
            "note":c.get("text",""),"agent":s.get("agent") or "",
            "application":el.get("application") or "",**verification}


def _crop_page_box(raw_page: bytes, box: list[float]) -> bytes:
    with Image.open(io.BytesIO(raw_page)) as im:
        w, h = im.size
        x0 = max(0, min(w - 1, round(box[0] * w)))
        y0 = max(0, min(h - 1, round(box[1] * h)))
        x1 = max(x0 + 1, min(w, round((box[0] + box[2]) * w)))
        y1 = max(y0 + 1, min(h, round((box[1] + box[3]) * h)))
        cropped = im.crop((x0, y0, x1, y1))
        buf = io.BytesIO()
        cropped.save(buf, "PNG", compress_level=3)
        return buf.getvalue()


def auto_verify_document_revision(con, s: dict) -> bool:
    """Automatically generate v(orig)<->v(new) Before/After crops when doc_box is grounded.

    Eliminates manual screen re-alignment on revised PDF/PPTX/DOCX/image deliverables.
    """
    rid = s.get("id")
    cur_v = int(s.get("version") or 1)
    cur_pages = int((s.get("versions") or [{}])[-1].get("pages") or 0)
    if not rid or cur_v < 2 or cur_pages < 1:
        return False

    generated = False
    for c in s.get("comments") or []:
        if c.get("status") != "review" or c.get("follow_up"):
            continue
        box = c.get("doc_box")
        if not (isinstance(box, list) and len(box) == 4):
            raw_box = c.get("box")
            if (
                isinstance(raw_box, list)
                and len(raw_box) == 4
                and raw_box != [0, 0, 1, 1]
                and not c.get("desktop_capture")
            ):
                box = raw_box
        if not box:
            continue
        p = int(c.get("page") or 0)
        orig_v = int(c.get("version") or 1)
        if not (1 <= p <= cur_pages) or orig_v >= cur_v:
            continue
        row_before = con.execute(
            "SELECT data FROM images WHERE id=? AND v=? AND p=?", (rid, orig_v, p)
        ).fetchone()
        row_after = con.execute(
            "SELECT data FROM images WHERE id=? AND v=? AND p=?", (rid, cur_v, p)
        ).fetchone()
        if not row_before or not row_after:
            continue
        with suppress(OSError, ValueError):
            before_bytes = _crop_page_box(bytes(row_before[0]), box)
            after_bytes = _normalize_after_png(_crop_page_box(bytes(row_after[0]), box))
            diff_png, metrics = compare_crops(before_bytes, after_bytes)
            vdir = artifacts.folder(rid, "verify", c["id"])
            report_id = uuid.uuid4().hex
            before_path = vdir / f"{report_id}-before.png"
            after_path = vdir / f"{report_id}-after.png"
            diff_path = vdir / f"{report_id}-diff.png"
            artifacts.write(before_path, before_bytes)
            artifacts.write(after_path, after_bytes)
            artifacts.write(diff_path, diff_png)
            el = _comment_element(con, rid, c)
            previous = c.get("verification") or {}
            verification = {
                **anchor_info(el, c),
                **metrics,
                "report_id": report_id,
                "comment_id": c["id"],
                "before_path": str(before_path),
                "after_path": str(after_path),
                "diff_path": str(diff_path),
                "verified_at": time.time(),
                "accepted": False,
                "auto_document_diff": True,
                "page": p,
                "from_version": orig_v,
                "to_version": cur_v,
            }
            c["verification"] = verification
            s["verification"] = verification
            _delete_outputs(rid, c["id"], previous)
            generated = True
    if generated:
        s["pending_verify"] = True
        s["completed_at"] = time.time()
    return generated


def pending_verification(*, review_id: str | None = None) -> dict | None:
    """Return the most recent completed desktop or deliverable review awaiting verification."""
    db_file = agents.home() / "review.db"
    if not db_file.is_file():
        return None
    with server.db() as con:
        query = (
            "SELECT data FROM reviews WHERE id=? AND json_extract(data,'$.pending_verify')=1"
            if review_id
            else "SELECT data FROM reviews WHERE json_extract(data,'$.pending_verify')=1 ORDER BY rowid DESC"
        )
        rows = con.execute(query, (review_id,) if review_id else ()).fetchall()
        for (raw,) in rows:
            s = server.json.loads(raw)
            if not s.get("pending_verify"):
                continue
            if not (s.get("desktop") or s.get("deliverable") or s.get("native_review")):
                continue
            for c in _waiting(s):
                if "box" not in c or c.get("status") not in ("review", "draft"):
                    continue
                el = _comment_element(con, s["id"], c)
                rect = el.get("screen_rect")
                ver = c.get("verification") if isinstance(c.get("verification"), dict) else None
                has_auto = bool(
                    ver
                    and ver.get("auto_document_diff")
                    and artifacts.trusted_file(s["id"], ver.get("before_path"), "verify", c["id"])
                    and artifacts.trusted_file(s["id"], ver.get("after_path"), "verify", c["id"])
                    and artifacts.trusted_file(s["id"], ver.get("diff_path"), "verify", c["id"])
                )
                if has_auto or (isinstance(rect, list) and len(rect) == 4):
                    out = {
                        "id": s["id"],
                        "comment_id": c["id"],
                        "name": s["name"],
                        "note": c["text"],
                        "agent": s.get("agent") or "",
                        "application": el.get("application") or "",
                        **anchor_info(el,c),
                        "completed_at": s.get("completed_at", 0),
                    }
                    if isinstance(s.get("deliverable"), dict):
                        out["version"] = s.get("version", 1)
                        out["deliverable_kind"] = s["deliverable"].get("kind", "file")
                    if has_auto and ver:
                        out["auto_report"] = {
                            "ok": True,
                            "id": s["id"],
                            "name": s.get("name") or "Deliverable",
                            "note": c.get("text", ""),
                            "agent": s.get("agent") or "",
                            "application": el.get("application") or "",
                            **ver,
                        }
                    return out
    return None


def accept_verification(rid: str, cid=None, *,expected=None) -> dict:
    with server.db(True) as con:
        s = server.get(con, rid)
        item = _select(s, cid, recordings=True)
        _validate_snapshot(s,item,expected)
        if item.get("status")!="accepted":
            work.event(s,"accepted",item=item,actor="用户")
        item["status"] = "accepted"
        if item.get("verification"):
            item["verification"]["accepted"] = True
            s["verification"] = item["verification"]
        s["pending_verify"] = bool(
            [c for c in _waiting(s) if c.get("status") != "submitted"]
        )
        server.recompute_status(s)
        server.save(con, s)
    if s.get("deliverable") or s.get("native_review"):
        from . import deliverable

        deliverable.post_native_notification()
    return {"ok": True, "id": rid, "status": s["status"], "remaining": len(_waiting(s))}


def reject_verification(rid: str, reason: str, target: str | None, cid=None,*,expected=None) -> dict:
    """Send Before/After/Diff + failure reason back into the active agent session."""
    with server.db() as con:
        s = server.get(con, rid)
        c = _select(s, cid)
        _validate_snapshot(s,c,expected)
        if s.get("tracked_batch") or c.get("status")=="accepted":
            raise ValueError("这条批注已变更，请刷新后再试")
        v = c.get("verification") or {}
        orig_note = c.get("text", "")
        el = _comment_element(con, rid, c)
        binding = con.execute(
            "SELECT thread FROM bindings WHERE id=?", (rid,)
        ).fetchone()
        if target and (not binding or binding[0] != target):
            raise ValueError("接收者已更改，请切回原对话或选择手动复制")
    # Only the reviewed clean image may become the next round's baseline.
    after_path = v.get("after_path") or ""
    img_path = after_path
    if not artifacts.trusted_file(rid,img_path,"verify",c["id"]):
        raise ValueError("缺少本次验收的干净截图，请重新截取验收")

    import base64

    note = privacy.clean((reason or "").strip())[:2000]
    summary = v.get("summary") or ""
    combined = f"[视觉验收未通过，请继续修复] 原要求：{orig_note}"
    if summary:
        combined += f"\n自动像素检测：{summary}"
    if note:
        combined += f"\n补充说明：{note}"
    # Local file locations travel separately from user-authored text. A paired
    # browser must never inherit the original review's filesystem references.
    payload = {
        "text": combined[:4000],
        "masks": el.get("masks"),
        "minimal": el.get("minimal"),
        "application": el.get("application"),
        "bundle_id": el.get("bundle_id"),
        "url": el.get("url"),
        "window": el.get("window"),
        "document": el.get("document"),
        "ocr_text": el.get("ocr_text"),
        "request_id":v.get("report_id") or uuid.uuid4().hex,
        "screen_rect": v.get("screen_rect",el.get("screen_rect")),
        "window_rect": v.get("window_rect",el.get("window_rect")),
        "window_id":v.get("window_id",el.get("window_id")),
        "relative_box": el.get("relative_box"),
        "size_pt": el.get("size_pt"),
        "scale": v.get("scale",el.get("scale")),
        "appearance": el.get("appearance"),
        "element": el.get("element"),
        "png": base64.b64encode(Path(img_path).read_bytes()).decode("ascii"),
    }
    if not s.get("desktop") and (s.get("deliverable") or s.get("native_review")):
        deliv = s.get("deliverable") or {}
        payload["_rejecting_cid"] = c["id"]
        payload["review_context"] = {
            "review_id": rid,
            "version": s.get("version", 1),
            "kind": deliv.get("kind") or ("web" if s.get("web") else "file"),
            "name": s.get("name") or "",
            "deliverable_path": deliv.get("path") or "",
            "deliverable_url": deliv.get("url") or "",
        }
    # Reserve the item briefly. No DB write lock is held over an external delivery.
    with server.db(True) as con:
        current=server.get(con,rid)
        item=_select(current,c["id"])
        _validate_snapshot(current,item,expected)
        if _revision(current,item)!=_revision(s,c):
            raise ValueError("这条批注已变更，请刷新后再试")
        item["rejecting_until"]=time.time()+180
        server.save(con,current)
    try:
        res = desktop.send(payload, target)
    except Exception:
        with server.db(True) as con:
            current=server.get(con,rid)
            item=_select(current,c["id"])
            item.pop("rejecting_until",None)
            server.save(con,current)
        raise
    with server.db(True) as con:
        s_old = server.get(con, rid)
        old = _select(s_old, c["id"])
        old.pop("rejecting_until",None)
        work.event(s_old,"rejected",item=old,actor="用户",text=note)
        old["follow_up"] = res.get("comment_id") or res["id"] if res["id"] == rid else res["id"]
        old["status"]="returned"
        old.pop("progress",None)
        server.recompute_status(s_old)
        old["verification"].update(
            rejected=True, accepted=False, rejected_at=time.time()
        )
        s_old["verification"] = old["verification"]
        s_old["pending_verify"] = bool(
            [item for item in _waiting(s_old) if item.get("status") != "submitted"]
        )
        server.save(con, s_old)
        if res["id"] != rid and v.get("report_id") and el.get("baseline_safe"):
            child=server.get(con,res["id"])
            child["previous_report"]={"id":rid,"comment_id":c["id"],"report_id":v["report_id"]}
            server.save(con,child)
    if s.get("deliverable") or s.get("native_review"):
        from . import deliverable

        deliverable.post_native_notification()
    delivered = True if not target else (res.get("delivery") in ("sent", "launched"))
    return {"ok": delivered, **res}


def review_verify_anchor(rid: str, cid=None) -> dict | None:
    """Return capture anchor for a given review ID so History Detail can trigger 1-click Verify."""
    with server.db() as con:
        s = server.get(con, rid)
        comments = s.get("comments") or []
        if not comments:
            return None
        c = _select(s, cid)
        el = _comment_element(con, rid, c)
        rect = el.get("screen_rect")
        if not isinstance(rect, list) or len(rect) != 4:
            return None
        return {
            "id": rid,
            "name": s.get("name") or "Desktop",
            "note": c.get("text", ""),
            **anchor_info(el,c),
            "application": el.get("application") or "",
            "verification": c.get("verification"),
            "comment_id": c["id"],
        }


def format_verify_markdown(rep: dict) -> str:
    return (
        f"# AgentReview 视觉验收报告\n"
        f"- **结果**: {rep.get('summary', '')}\n"
        f"- **Before**: {messages._code_span(rep.get('before_path', ''))}\n"
        f"- **After**: {messages._code_span(rep.get('after_path', ''))}\n"
        f"- **Diff**: {messages._code_span(rep.get('diff_path', ''))}\n"
    )

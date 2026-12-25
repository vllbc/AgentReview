"""Desktop Before/After pixel-diff visual verification & regression loop."""

from __future__ import annotations

import io
import math
import struct
import sys
import time
import uuid
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageMath

from . import (
    agents,
    artifacts,
    desktop,
    evidence,
    privacy,
    server,
    structure,
    work,
)

_SSIM_GRID = 12
_SSIM_FMT = f"{'<' if sys.byteorder == 'little' else '>'}{_SSIM_GRID * _SSIM_GRID}f"
_DIM_LUT = (
    [round((v * 191 + 12 * 64) / 255) for v in range(256)]
    + [round((v * 191 + 16 * 64) / 255) for v in range(256)]
    + [round((v * 191 + 28 * 64) / 255) for v in range(256)]
)
_HL_LUT = (
    [round((v * 55 + 245 * 200) / 255) for v in range(256)]
    + [round((v * 55 + 158 * 200) / 255) for v in range(256)]
    + [round((v * 55 + 11 * 200) / 255) for v in range(256)]
)


def _ssim_block(mu_a: float, mu_b: float, ea2: float, eb2: float, eab: float) -> float:
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    var_a = max(0.0, ea2 - mu_a * mu_a)
    var_b = max(0.0, eb2 - mu_b * mu_b)
    cov = eab - mu_a * mu_b
    num = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
    den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
    return 1.0 if den <= 0 else max(0.0, min(1.0, num / den))


def _compute_ssim_fast(img_a: Image.Image, img_b: Image.Image, valid: Image.Image | None = None) -> float:
    """Fast local 8x8 block luminance SSIM (0.0..1.0) using C-accelerated Pillow BOX pooling."""
    size = 96
    grid = _SSIM_GRID
    box = Image.Resampling.BOX

    def thumbnail(image):
        grey = image.convert("L")
        if valid is None:
            return grey.resize((size, size), Image.Resampling.BILINEAR, reducing_gap=2.0).convert("F")
        # Let Pillow resample premultiplied alpha so excluded colors cannot
        # bleed into the luminance statistics of adjacent areas.
        grey.putalpha(valid)
        return grey.resize((size, size), Image.Resampling.BILINEAR, reducing_gap=2.0).getchannel("L").convert("F")

    def pool(im):
        return struct.unpack(_SSIM_FMT, im.resize((grid, grid), box).tobytes())

    ga, gb = thumbnail(img_a), thumbnail(img_b)
    if valid is None:
        ma_v, mb_v = pool(ga), pool(gb)
        ea2_v = pool(ImageMath.lambda_eval(lambda d: d["a"] * d["a"], a=ga))
        eb2_v = pool(ImageMath.lambda_eval(lambda d: d["b"] * d["b"], b=gb))
        eab_v = pool(ImageMath.lambda_eval(lambda d: d["a"] * d["b"], a=ga, b=gb))
        return sum(map(_ssim_block, ma_v, mb_v, ea2_v, eb2_v, eab_v)) / (grid * grid)

    gw = valid.resize((size, size), Image.Resampling.BILINEAR, reducing_gap=2.0).convert("F")
    nw = ImageMath.lambda_eval(lambda d: d["w"] / 255.0, w=gw)
    mw_v = pool(nw)
    ma_v = pool(ImageMath.lambda_eval(lambda d: d["a"] * d["w"], a=ga, w=nw))
    mb_v = pool(ImageMath.lambda_eval(lambda d: d["b"] * d["w"], b=gb, w=nw))
    ea2_v = pool(ImageMath.lambda_eval(lambda d: d["a"] * d["a"] * d["w"], a=ga, w=nw))
    eb2_v = pool(ImageMath.lambda_eval(lambda d: d["b"] * d["b"] * d["w"], b=gb, w=nw))
    eab_v = pool(ImageMath.lambda_eval(lambda d: d["a"] * d["b"] * d["w"], a=ga, b=gb, w=nw))
    total_ssim = 0.0
    blocks = 0.0
    for n, sa, sb, s2a, s2b, sab in zip(mw_v, ma_v, mb_v, ea2_v, eb2_v, eab_v):
        if n <= 1e-7:
            continue
        total_ssim += n * _ssim_block(sa / n, sb / n, s2a / n, s2b / n, sab / n)
        blocks += n
    return total_ssim / max(1e-7, blocks)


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
        # Pure-RGB LUT dimming + highlight avoids 4-channel RGBA allocations & alpha_composite.
        overlay = after.point(_DIM_LUT)
        if valid is not None:
            overlay.paste((58, 64, 77), (0, 0, w, h), ImageChops.invert(valid))
        if changed_px:
            hl = overlay.point(_HL_LUT)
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
                outline=(255, 181, 55),
                width=max(2, round(min(w, h) / 220.0)),
            )
        buf = io.BytesIO()
        overlay.save(buf, "PNG", compress_level=1)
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
    if "desktop_capture" in c:
        raise ValueError("原批注截图已移除，请打开最新文件人工核对")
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
    if s.get("file_policy",{}).get("restored"):
        raise ValueError("已恢复原稿，请重新应用修订后再验收")
    if s.get("status")=="transferred":
        raise ValueError("已转交的历史记录为只读，请查看新批次")
    if (
        not s.get("desktop")
        and item not in s.get("recordings", [])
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
    if expected and (item.get("verification") or {}).get("to_version",s["version"])!=s["version"]:
        raise ValueError("修订已经变化，请重新打开验收")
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


def _fragments(text):
    """Only use four-character fragments where adjacent CJK glyphs justify it."""
    value = structure._compact_chars(text)[:16000]
    result = {hash(value[i:i+8]) for i in range(len(value)-7)}
    for run in structure._CJK_RUN_RE.finditer(value):
        result.update(hash(value[i:i+4]) for i in range(run.start(), run.end()-3))
    return result


def _label_key(text):
    value = structure._compact_chars(text)
    return ("label", value) if structure._distinct_phrase(value) and len(value) < 10 else None


def _page_candidates(con, rid, version):
    result = {}
    for page, raw in con.execute("SELECT p,data FROM structures WHERE id=? AND v=?", (rid, version)):
        pieces = server.json.loads(raw)
        fragments = set()
        for el in structure._text_elements(pieces):
            fragments.update(_fragments(el["text"]))
            if key := _label_key(el["text"]):
                fragments.add(key)
            if len(fragments) >= 16000:
                break
        result[page] = fragments
    return result


def _match_page(before, after, page, count, match, capture):
    """Follow a specific paragraph after reflow, without letting a persistent footer vote."""
    source = before.get(page, set()).copy()
    for p, tokens in before.items():
        if p != page:
            source.difference_update(tokens)
    # Only snippets that actually occurred on the original page may vote.
    quotes = [el["text"] for el in match.get("matched_elements", ()) if isinstance(el, dict) and el.get("text")]
    confident = match.get("match_kind") != "inferred" and not match.get("conflict")
    focused = _fragments(capture.get("ocr_text") or "") & source
    if len(focused) < 3:
        for quote in quotes:
            key = _label_key(quote)
            if key and key in source:
                choices = sorted(p for p, tokens in after.items() if key in tokens and 1 <= p <= count)
                if len(choices) == 1 and confident:
                    return choices[0], "content", choices
                choices = sorted(choices, key=lambda p: abs(p-page))[:3] or [min(page, count)]
                return choices[0], "candidate", choices
            focused = _fragments(quote or "") & source
            if len(focused) >= 3:
                break
    if len(focused) >= 3:
        source = focused
    ranked = sorted(((len(source & tokens), p) for p, tokens in after.items() if 1 <= p <= count),
                    key=lambda pair: (-pair[0], abs(pair[1]-page), pair[1]))
    choices = [p for score, p in ranked if score > 0][:3]
    if ranked:
        score, best = ranked[0]
        runner = ranked[1][0] if len(ranked) > 1 else 0
        enough = score >= max(3, 2 * runner, len(source) * (0.40 if len(focused) >= 3 else 0.25))
        if enough and confident and (len(focused) >= 3 or not quotes):
            return best, "content", choices
    target = choices[0] if choices else min(page, count)
    return target, "candidate", choices or [target]


def select_document_page(rid, cid, expected, page, before=None):
    with server.db(True) as con:
        s = server.get(con,rid)
        item = _select(s,cid)
        _validate_snapshot(s,item,expected)
        old = item.get("verification") or {}
        if (not expected or item["status"]!="review" or old.get("comparison_scope")!="page"
                or old.get("to_version")!=s["version"] or not 1<=page<=s["versions"][-1]["pages"]):
            raise ValueError("页面或修订已变化，请重新打开验收")
        before = int(before if before is not None else old["page"])
        if not 1 <= before <= s["versions"][old["from_version"]-1]["pages"]:
            raise ValueError("原稿页码超出范围")
        if not auto_verify_document_revision(con,s,only=cid,chosen=page,before=before):
            raise ValueError("无法载入该页")
        server.save(con,s)
        return {"ok":True,"id":rid,"note":item.get("text",""),"name":s["name"],**item["verification"]}


def auto_verify_document_revision(con, s: dict, *, only=None, chosen=None, before=None) -> bool:
    """A screenshot match is a page hint, never a safe clipping boundary after reflow."""
    rid = s.get("id")
    cur_v = int(s.get("version") or 1)
    cur_pages = int((s.get("versions") or [{}])[-1].get("pages") or 0)
    if not rid or cur_v < 2 or cur_pages < 1:
        return False

    generated = False
    page_reports = {}
    indices = {}
    for c in s.get("comments") or []:
        if (only and c["id"] != only) or c.get("status") != "review" or c.get("follow_up"):
            continue
        capture = c.get("desktop_capture")
        whole_page = isinstance(capture, dict)
        if whole_page:
            if capture.get("minimal") or capture.get("masks"):
                continue
            match = capture.get("document_match") or {}
            if not c.get("doc_box") and match.get("page") != c.get("page"):
                continue
        box = [0, 0, 1, 1] if whole_page else c.get("doc_box")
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
        p = int(before or c.get("page") or 0)
        orig_v = int(c.get("version") or 1)
        if p < 1 or not 1 <= orig_v < cur_v or orig_v > len(s["versions"]) or (not whole_page and p > cur_pages):
            continue
        target, mode, candidates = p, "same", []
        if whole_page:
            if chosen:
                target, mode, candidates = chosen, "manual", [chosen]
            else:
                for v in (orig_v, cur_v):
                    if v not in indices:
                        indices[v] = _page_candidates(con, rid, v)
                target, mode, candidates = _match_page(indices[orig_v], indices[cur_v], p, cur_pages, match, capture)
        key = (orig_v, cur_v, p, target)
        cached = page_reports.get(key) if whole_page else None
        with suppress(OSError, ValueError):
            vdir = artifacts.folder(rid, "verify", c["id"])
            report_id = uuid.uuid4().hex
            before_path = vdir / f"{report_id}-before.png"
            after_path = vdir / f"{report_id}-after.png"
            diff_path = vdir / f"{report_id}-diff.png"
            paths = (before_path, after_path, diff_path)
            if cached:
                # Separate report IDs and lifetimes, one set of pixels per page.
                previous_paths, metrics = cached
                metrics = dict(metrics)
                vdir.mkdir(parents=True, exist_ok=True, mode=0o700)
                for dest, source in zip(paths, previous_paths):
                    try:
                        dest.hardlink_to(source)
                    except OSError:
                        artifacts.write(dest, source.read_bytes())
            else:
                rows = dict(con.execute(
                    "SELECT v,data FROM images WHERE id=? AND ((v=? AND p=?) OR (v=? AND p=?))",
                    (rid, orig_v, p, cur_v, target),
                ))
                if orig_v not in rows or cur_v not in rows:
                    continue
                if whole_page:
                    before_bytes, after_bytes = rows[orig_v], rows[cur_v]
                    # Preserve both pages. Bound only the optional heatmap.
                    diff_png, metrics = compare_crops(
                        _normalize_after_png(before_bytes, 960), _normalize_after_png(after_bytes, 960)
                    )
                else:
                    before_bytes = _crop_page_box(rows[orig_v], box)
                    after_bytes = _normalize_after_png(_crop_page_box(rows[cur_v], box))
                    diff_png, metrics = compare_crops(before_bytes, after_bytes)
                for dest, data in zip(paths, (before_bytes, after_bytes, diff_png)):
                    artifacts.write(dest, data)
                if whole_page:
                    page_reports[key] = (paths, dict(metrics))
            if whole_page:
                # The same pixels may support a confident note and a separate uncertain one.
                label = {"manual": "手动选择", "content": "按内容匹配", "candidate": "候选页，请核对"}[mode]
                metrics.update(comparison_scope="page", after_page=target, page_count=cur_pages, page_match=mode,
                               requires_page_check=mode == "candidate", candidate_pages=candidates,
                               before_count=s["versions"][orig_v-1]["pages"],
                               summary=f"原第 {p} 页 → 新第 {target} 页 · {label}")
            if whole_page and artifacts.trusted_file(rid, capture.get("crop_path"), "crops"):
                metrics["annotation_path"] = capture["crop_path"]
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
        if not only or not s.get("completed_at"):
            s["completed_at"] = time.time()
    return generated


def batch_items(s):
    if (not s.get("pending_verify") or s.get("status") == "transferred"
            or s.get("file_policy", {}).get("restored")):
        return []
    comments = [c for c in s["comments"] if c["status"] == "review" and not c.get("follow_up")
                and (s.get("desktop") or isinstance(c.get("desktop_capture"), dict)
                     or (c.get("verification") or {}).get("auto_document_diff"))]
    return comments + [r for r in s.get("recordings", []) if r["status"] == "review" and not r.get("follow_up")]


def _anchor(con, s, c):
    if c in s.get("recordings", []):
        path = c.get("path", "")
        return {
            "id": s["id"], "comment_id": c["id"], "note": c.get("note") or "", "name": s["name"],
            "recording": True, "video_path": path if artifacts.trusted_file(s["id"], path, "recordings") else "",
            "needs_review": True, "manual_only": True, "page": 0,
            "version": s["version"], "completed_at": s.get("completed_at", 0),
            "deliverable_kind": (s.get("deliverable") or {}).get("kind", ""),
        }
    el = _comment_element(con, s["id"], c)
    rect = el.get("screen_rect")
    ver = c.get("verification") if isinstance(c.get("verification"), dict) else None
    has_auto = bool(
        ver
        and ver.get("auto_document_diff")
        and ver.get("to_version") == s.get("version")
        and (not c.get("desktop_capture") or ver.get("comparison_scope") == "page")
        and artifacts.trusted_file(s["id"], ver.get("before_path"), "verify", c["id"])
        and artifacts.trusted_file(s["id"], ver.get("after_path"), "verify", c["id"])
        and artifacts.trusted_file(s["id"], ver.get("diff_path"), "verify", c["id"])
    )
    if has_auto or (isinstance(rect, list) and len(rect) == 4) or c["status"]=="review":
        out = {
            "id": s["id"],
            "comment_id": c["id"],
            "name": s["name"],
            "note": c.get("text",""),
            "agent": s.get("agent") or "",
            "application": el.get("application") or "",
            **anchor_info(el,c),
            "completed_at": s.get("completed_at", 0),
        }
        source = (el.get("document_match") or {}).get("page") or (c.get("page") if c.get("doc_box") else 0)
        out["page"] = (ver["page"] if has_auto else source) if s.get("deliverable") else 0
        out["version"] = s.get("version", 1)
        out["manual_only"] = (not (isinstance(rect, list) and len(rect)==4)
                              or artifacts.attachment_missing(s["id"], c))
        if isinstance(s.get("deliverable"), dict):
            out["deliverable_kind"] = s["deliverable"].get("kind", "file")
        out["needs_review"] = (
            ver.get("page_match") == "candidate" if has_auto
            else out["manual_only"] or out.get("deliverable_kind") == "file"
        )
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


def verification_list(rid):
    with server.db() as con:
        s = server.get(con, rid)
        items = [_anchor(con, s, c) for c in batch_items(s)]
        if not items:
            raise ValueError("没有待验收的批注，请刷新")
        revision = server.row_revision(server.json.dumps(s))
        for row in items:
            row["revision"] = revision
        return {"ok": True, "id": rid, "name": s["name"], "items": items,
                "version":s["version"], "completed_at":s.get("completed_at",0),
                "revision": revision}


def accept_batch(rid, revision, ids):
    if not isinstance(ids,list) or not ids or not all(isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("请选择要通过的批注")
    with server.db(True) as con:
        s = server.get(con, rid)
        available = {c["id"]:c for c in batch_items(s)}
        if revision != server.row_revision(server.json.dumps(s)) or not set(ids)<=available.keys():
            raise ValueError("待验收内容已变化，本次未通过任何批注，请重新核对")
        for cid in ids:
            c = available[cid]
            _validate_snapshot(s,c,(c.get("verification") or {}).get("report_id"))
        for cid in ids:
            _mark_accepted(s,available[cid])
        _save_accepted(con,s)
    if s.get("deliverable") or s.get("native_review"):
        from . import deliverable
        deliverable.post_native_notification()
    return {"ok":True,"status":s["status"],"remaining":len(batch_items(s)),
            "pending":pending_verification(review_id=rid)}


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
            if not s.get("pending_verify") or s.get("file_policy",{}).get("restored") or s.get("status")=="transferred":
                continue
            if not (s.get("desktop") or s.get("deliverable") or s.get("native_review")):
                continue
            items = batch_items(s)
            for c in items:
                out = _anchor(con,s,c)
                if out:
                    out["count"] = len(items)
                    out["revision"] = server.row_revision(server.json.dumps(s))
                    return out
    return None


def _mark_accepted(s,item):
    if item.get("status")!="accepted":
        work.event(s,"accepted",item=item,actor="用户")
    item["status"] = "accepted"
    if item.get("verification"):
        item["verification"]["accepted"] = True
        s["verification"] = item["verification"]


def _save_accepted(con,s):
    s["pending_verify"] = any(c["status"]=="review" for c in _waiting(s))
    server.recompute_status(s)
    server.save(con, s)


def accept_verification(rid: str, cid=None, *, expected=None, version=None, revision=None) -> dict:
    with server.db(True) as con:
        s = server.get(con, rid)
        item = _select(s, cid, recordings=True)
        if revision and revision != server.row_revision(server.json.dumps(s)):
            raise ValueError("待验收内容已变化，请重新核对")
        if version is not None and (s["version"]!=version or item.get("status")!="review"):
            raise ValueError("修订已经变化，请重新打开验收")
        _validate_snapshot(s,item,expected)
        _mark_accepted(s,item)
        _save_accepted(con,s)
    if s.get("deliverable") or s.get("native_review"):
        from . import deliverable

        deliverable.post_native_notification()
    return {"ok": True, "id": rid, "status": s["status"], "remaining": len(_waiting(s)),
            "pending": pending_verification(review_id=rid)}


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

    # Never expand a selected screenshot into a full page on re-delivery.
    # The agent already receives the current editable document separately.
    if v.get("comparison_scope") == "page":
        img_path = el.get("crop_path")
        if not artifacts.trusted_file(rid, img_path, "crops"):
            raise ValueError("原批注图丢失，已停止重发")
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
    if v.get("comparison_scope") == "page":
        combined = f"附图是原批注选区，最新内容请查看修订文档第 {v.get('after_page', v['page'])} 页。\n{combined}"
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
    delivered = True if not target else (res.get("delivery") in ("sent", "launched", "queued"))
    return {"ok": delivered, **res, "pending": pending_verification(review_id=rid)}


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

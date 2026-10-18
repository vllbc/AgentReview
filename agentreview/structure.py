"""Extract structural elements (PPTX shapes/groups/charts/tables, PDF/DOCX text blocks,
HTML DOM) and match them against normalized user annotation boxes.
"""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from contextlib import suppress

A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
SAFE_ERR = (AttributeError, KeyError, IndexError, TypeError, ValueError, OSError, RuntimeError)


def _norm_box(x, y, w, h):
    x0 = max(0.0, min(1.0, float(x)))
    y0 = max(0.0, min(1.0, float(y)))
    x1 = max(x0, min(1.0, float(x + w)))
    y1 = max(y0, min(1.0, float(y + h)))
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def _clean_text(text, limit=300):
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 1] + "…"
    return cleaned


def _extract_chart_info(shape) -> dict | None:
    if not getattr(shape, "has_chart", False):
        return None
    try:
        chart = shape.chart
        info: dict = {
            "chart_type": str(chart.chart_type).split(" ")[0],
        }
        with suppress(*SAFE_ERR):
            if chart.has_title and chart.chart_title.has_text_frame:
                title = _clean_text(chart.chart_title.text_frame.text, 120)
                if title:
                    info["title"] = title

        categories = []
        series_list = []
        for plot in list(chart.plots)[:2]:
            with suppress(*SAFE_ERR):
                if not categories and plot.categories:
                    categories = [_clean_text(str(c), 40) for c in list(plot.categories)[:20]]
            for ser in list(plot.series)[:8]:
                with suppress(*SAFE_ERR):
                    vals = []
                    for v in list(ser.values)[:20]:
                        if isinstance(v, (int, float)):
                            vals.append(round(v, 4) if isinstance(v, float) else v)
                        elif v is not None:
                            vals.append(str(v))
                    series_list.append(
                        {
                            "name": _clean_text(getattr(ser, "name", "") or "", 60),
                            "values": vals,
                        }
                    )
        if categories:
            info["categories"] = categories
        if series_list:
            info["series"] = series_list
        return info
    except SAFE_ERR:
        return None


def _group_child_transform(group_shape, s_left, s_top, s_width, s_height):
    """Compute affine transform (ox, oy, sx, sy) from a PPTX GroupShape's child space to slide EMU."""
    with suppress(*SAFE_ERR):
        sp_pr = group_shape._element.find(f"{P_NS}grpSpPr")
        xfrm = sp_pr.find(f"{A_NS}xfrm") if sp_pr is not None else None
        if xfrm is not None:
            ch_off = xfrm.find(f"{A_NS}chOff")
            ch_ext = xfrm.find(f"{A_NS}chExt")
            if ch_off is not None and ch_ext is not None:
                ch_x = float(ch_off.attrib.get("x", 0))
                ch_y = float(ch_off.attrib.get("y", 0))
                ch_w = float(ch_ext.attrib.get("cx", 0))
                ch_h = float(ch_ext.attrib.get("cy", 0))
                if ch_w > 0 and ch_h > 0:
                    csx = s_width / ch_w
                    csy = s_height / ch_h
                    return (s_left - ch_x * csx, s_top - ch_y * csy, csx, csy)
    return (s_left, s_top, 1.0, 1.0)


def _walk_pptx_shapes(
    shapes,
    slide_idx: int,
    sw: float,
    sh: float,
    transform: tuple[float, float, float, float],
    path_prefix: list[int],
    out: list[dict],
):
    ox, oy, sx, sy = transform
    for idx, shape in enumerate(shapes):
        try:
            left = float(shape.left or 0)
            top = float(shape.top or 0)
            width = float(shape.width or 0)
            height = float(shape.height or 0)
        except SAFE_ERR:
            continue
        if width <= 0 or height <= 0:
            continue

        s_left = ox + sx * left
        s_top = oy + sy * top
        s_width = sx * width
        s_height = sy * height
        box = _norm_box(s_left / sw, s_top / sh, s_width / sw, s_height / sh)
        shape_path = [*path_prefix, idx]
        shape_type = str(shape.shape_type).split(" ")[0]

        # Recurse into GroupShape children with exact OpenXML child coordinate transform
        if shape_type == "GROUP" or hasattr(shape, "shapes"):
            child_tf = _group_child_transform(shape, s_left, s_top, s_width, s_height)
            with suppress(*SAFE_ERR):
                _walk_pptx_shapes(
                    shape.shapes,
                    slide_idx,
                    sw,
                    sh,
                    child_tf,
                    shape_path,
                    out,
                )
            continue

        text = ""
        table_info = None
        if getattr(shape, "has_text_frame", False):
            text = _clean_text(shape.text)
        elif getattr(shape, "has_table", False):
            try:
                tbl = shape.table
                rows_preview = []
                for row in list(tbl.rows)[:12]:
                    cells = [_clean_text(cell.text, 60) for cell in list(row.cells)[:12]]
                    if any(cells):
                        rows_preview.append(cells)
                table_info = {
                    "rows": len(tbl.rows),
                    "cols": len(tbl.columns),
                    "preview": rows_preview[:6],
                }
                text = _clean_text(
                    " | ".join(" / ".join(c for c in r if c) for r in rows_preview)
                )
            except SAFE_ERR:
                text = ""

        chart_info = _extract_chart_info(shape)
        if chart_info and not text:
            parts = []
            if chart_info.get("title"):
                parts.append(chart_info["title"])
            if chart_info.get("series"):
                parts.append(
                    ", ".join(s["name"] for s in chart_info["series"] if s.get("name"))
                )
            text = _clean_text(" — ".join(p for p in parts if p))

        # Skip full-slide background rectangles with no text/media
        if box[2] * box[3] > 0.90 and not text and not chart_info and not table_info:
            continue

        fill_rgb = None
        with suppress(*SAFE_ERR):
            if shape.fill and shape.fill.type is not None:
                rgb = shape.fill.fore_color.rgb
                if rgb is not None:
                    fill_rgb = str(rgb)

        entry: dict = {
            "kind": "pptx_shape",
            "slide": slide_idx,
            "shape_index": shape_path[0],
            "shape_path": shape_path,
            "shape_id": getattr(shape, "shape_id", None),
            "name": getattr(shape, "name", "") or "",
            "shape_type": shape_type,
            "box": box,
        }
        if len(shape_path) > 1:
            entry["in_group"] = True
        if text:
            entry["text"] = text
        if fill_rgb:
            entry["fill_rgb"] = fill_rgb
        if chart_info:
            entry["chart"] = chart_info
        if table_info:
            entry["table"] = table_info
        out.append(entry)


def extract_pptx(data: bytes) -> dict[int, list[dict]]:
    """Extract normalized shapes (including nested groups, charts, tables) per slide."""
    try:
        from pptx import Presentation
    except ImportError:
        return {}

    prs = Presentation(io.BytesIO(data))
    sw = float(prs.slide_width or 1)
    sh = float(prs.slide_height or 1)
    pages: dict[int, list[dict]] = {}

    for slide_idx, slide in enumerate(prs.slides, 1):
        items: list[dict] = []
        _walk_pptx_shapes(slide.shapes, slide_idx, sw, sh, (0.0, 0.0, 1.0, 1.0), [], items)
        pages[slide_idx] = items
    return pages


def extract_docx_paragraphs(data: bytes) -> list[dict]:
    """Extract ordered paragraphs and table rows from DOCX XML (stdlib only)."""
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    blocks: list[dict] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        body = root.find("w:body", ns)
        if body is None:
            return []
        p_idx = 0
        t_idx = 0
        for child in body:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                p_idx += 1
                txt = _clean_text(
                    "".join(t.text or "" for t in child.findall(".//w:t", ns))
                )
                if not txt:
                    continue
                style_el = child.find("./w:pPr/w:pStyle", ns)
                style = (
                    style_el.attrib.get(f"{{{ns['w']}}}val", "")
                    if style_el is not None
                    else ""
                )
                blocks.append(
                    {
                        "paragraph_index": p_idx,
                        "style": style,
                        "text": txt,
                    }
                )
            elif tag == "tbl":
                t_idx += 1
                txt = _clean_text(
                    " | ".join(
                        _clean_text(
                            "".join(t.text or "" for t in cell.findall(".//w:t", ns)),
                            80,
                        )
                        for cell in child.findall(".//w:tc", ns)
                    )
                )
                if txt:
                    blocks.append(
                        {
                            "table_index": t_idx,
                            "text": txt,
                        }
                    )
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, ValueError):
        return []
    return blocks


def extract_pdf_page(page, page_num: int, docx_blocks: list[dict] | None = None) -> list[dict]:
    """Extract normalized text blocks from a pypdfium2 PdfPage."""
    items: list[dict] = []
    try:
        pw, ph = page.get_size()
        if pw <= 0 or ph <= 0:
            return []
        tp = page.get_textpage()
        try:
            count = tp.count_rects()
            for i in range(min(count, 400)):
                left, bottom, right, top = tp.get_rect(i)
                text = _clean_text(tp.get_text_bounded(left, bottom, right, top))
                if not text:
                    continue
                x = left / pw
                y = 1.0 - (top / ph)
                w = (right - left) / pw
                h = (top - bottom) / ph
                if w <= 0 or h <= 0:
                    continue
                entry: dict = {
                    "kind": "docx_text" if docx_blocks is not None else "pdf_text",
                    "page": page_num,
                    "block_index": i,
                    "box": _norm_box(x, y, w, h),
                    "text": text,
                }
                if docx_blocks:
                    needle = text[:40]
                    for blk in docx_blocks:
                        if needle and needle in blk["text"]:
                            if "paragraph_index" in blk:
                                entry["paragraph_index"] = blk["paragraph_index"]
                            if blk.get("style"):
                                entry["style"] = blk["style"]
                            if "table_index" in blk:
                                entry["table_index"] = blk["table_index"]
                            break
                items.append(entry)
        finally:
            tp.close()
    except SAFE_ERR:
        return []
    return items


def match_elements(elements: list[dict], box: list[float] | tuple[float, ...], limit: int = 8) -> list[dict]:
    """Return structural elements intersecting the user's normalized box, best first."""
    if not elements or not box or len(box) < 4:
        return []
    sx, sy, sw, sh = [float(v) for v in box[:4]]
    sx2, sy2 = sx + sw, sy + sh
    sel_area = max(sw * sh, 1e-6)

    scored = []
    for elem in elements:
        eb = elem.get("box")
        if not eb or len(eb) < 4:
            continue
        ex, ey, ew, eh = [float(v) for v in eb[:4]]
        ex2, ey2 = ex + ew, ey + eh
        ix1 = max(sx, ex)
        iy1 = max(sy, ey)
        ix2 = min(sx2, ex2)
        iy2 = min(sy2, ey2)
        if ix2 <= ix1 or iy2 <= iy1:
            continue
        inter = (ix2 - ix1) * (iy2 - iy1)
        elem_area = max(ew * eh, 1e-6)
        cov_elem = inter / elem_area
        cov_sel = inter / sel_area
        score = max(cov_elem, cov_sel)
        if cov_elem < 0.12 and cov_sel < 0.08:
            continue
        scored.append((round(score, 4), -elem_area, {**elem, "overlap": round(score, 3)}))

    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [item for _, _, item in scored[:limit]]

"""Extract structural elements (PPTX shapes/groups/charts/tables, PDF/DOCX text blocks,
HTML DOM) and match them against normalized user annotation boxes.
"""

import ctypes
import hashlib
import io
import math
import posixpath
import re
import sys
import threading
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from array import array
from collections import Counter
from contextlib import closing, suppress
from itertools import accumulate
from operator import add, mul

from . import markup

PDF_LOCK = threading.Lock()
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


def _add_table(entry, grid, row_count, col_count):
    """Preserve blank rows and columns. Keep the larger index out of feedback."""
    entry["table"] = {"rows": row_count, "cols": col_count,
                      "preview": [row[:12] for row in grid[:6]]}
    if len(grid) > 6 or any(len(row) > 12 for row in grid):
        entry["_cells"] = grid
    entry["text"] = _clean_text(" | ".join(" / ".join(c for c in row if c) for row in grid))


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
                grid = [[_clean_text(cell.text, 120) for cell in list(row.cells)[:40]]
                        for row in list(tbl.rows)[:100]]
                table_info = (grid, len(tbl.rows), len(tbl.columns))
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
            _add_table(entry, *table_info)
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
                rows = child.findall("./w:tr", ns)
                preview = []
                for row_idx, row in enumerate(rows[:100], 1):
                    cells = row.findall("./w:tc", ns)
                    row_text = []
                    for col_idx, cell in enumerate(cells[:40], 1):
                        cell_text = _clean_text("".join(t.text or "" for t in cell.findall(".//w:t", ns)), 120)
                        if cell_text:
                            row_text.append(cell_text)
                            blocks.append({
                                "table_index": t_idx,
                                "table_row": row_idx,
                                "table_col": col_idx,
                                "text": cell_text,
                            })
                    if row_text:
                        preview.append(" / ".join(row_text))
                txt = _clean_text(" | ".join(preview), 300)
                if txt:
                    blocks.append({"table_index": t_idx, "table_rows": len(rows),
                                   "text": txt, "table_preview": preview[:12]})
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, ValueError):
        return []
    return blocks


def map_word_sources(items, docx_blocks):
    """Do not attach the first row of a repeated value to all occurrences."""
    sources = [(_compact_chars(b["text"]), b) for b in docx_blocks if not b.get("table_preview")]
    for entry in items:
        entry["kind"] = "docx_text"
        needle = _compact_chars(entry["text"])[:64]
        if len(needle) < 2:
            continue
        found = (blk for raw, blk in sources if needle in raw)
        match = next(found, None)
        if match and next(found, None) is None:
            for key in ("paragraph_index", "style", "table_index", "table_row", "table_col"):
                if match.get(key):
                    entry[key] = match[key]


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
                items.append(entry)
        finally:
            tp.close()
        if docx_blocks:
            map_word_sources(items, docx_blocks)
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
        public = {k:v for k,v in elem.items() if not k.startswith("_")}
        scored.append((round(score, 4), -elem_area, {**public, "overlap": round(score, 3)}))

    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [item for _, _, item in scored[:limit]]


_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_C_NS = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"


def _pptx_related(archive, part, kind):
    """Resolve local OOXML relationships, never external targets or filesystem paths."""
    folder, name = posixpath.split(part)
    rels = f"{folder}/_rels/{name}.rels"
    if rels not in archive.namelist():
        return {}
    related = {}
    for link in ET.fromstring(archive.read(rels)):
        if link.get("TargetMode") == "External" or not link.get("Type", "").endswith("/" + kind):
            continue
        target = posixpath.normpath(posixpath.join(folder, link.get("Target", ""))).lstrip("/")
        if target.startswith("ppt/") and target.endswith(".xml") and link.get("Id"):
            related[link.get("Id")] = target
    return related


def _pptx_order(archive):
    # A slide's file number remains unchanged when the slide is reordered.
    if "ppt/presentation.xml" in archive.namelist():
        root = ET.fromstring(archive.read("ppt/presentation.xml"))
        refs = _pptx_related(archive, "ppt/presentation.xml", "slide")
        slides = root.findall(f"./{P_NS}sldIdLst/{P_NS}sldId")
        if slides:
            return [refs.get(item.get(_R_NS + "id")) for item in slides]
    # Some generators omit the presentation index. Keep numeric ordering there.
    names = [(int(m[1]), n) for n in archive.namelist()
             if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n))]
    return [name for _, name in sorted(names)]


def _pptx_shape_nodes(parent, path=()):
    index = 0
    for node in parent:
        tag = node.tag.rsplit("}", 1)[-1]
        if tag not in ("sp", "graphicFrame", "grpSp", "pic", "cxnSp", "contentPart"):
            continue
        current = (*path, index)
        index += 1
        if tag == "grpSp":
            if len(current) < 64:
                yield from _pptx_shape_nodes(node, current)
        else:
            yield node, list(current)


def _xml_text(node):
    return _clean_text(" ".join("".join(t.text or "" for t in p.iter(A_NS + "t"))
                                for p in node.iter(A_NS + "p")))


def extract_pptx_stdlib(data: bytes) -> dict[int, list[dict]]:
    """Read real slide order, grouped text, charts and tables without python-pptx."""
    pages = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for number, name in enumerate(_pptx_order(archive)[:200], 1):
                items = pages[number] = []
                if not name or name not in archive.namelist():
                    continue
                tree = ET.fromstring(archive.read(name)).find(f"./{P_NS}cSld/{P_NS}spTree")
                if tree is None:
                    continue
                charts = _pptx_related(archive, name, "chart")
                for node, path in _pptx_shape_nodes(tree):
                    props = node.find(f"./*/{P_NS}cNvPr")
                    entry = {"kind": "pptx_shape", "slide": number, "shape_index": path[0],
                             "shape_path": path, "in_group": len(path) > 1}
                    if props is not None:
                        if props.get("hidden") in ("true", "1"):
                            continue
                        entry["name"] = props.get("name", "")
                        if props.get("id", "").isdigit():
                            entry["shape_id"] = int(props.get("id"))
                    table = node.find(f".//{A_NS}tbl")
                    chart = node.find(f".//{_C_NS}chart")
                    if table is not None:
                        rows = table.findall(A_NS + "tr")
                        grid = [[_xml_text(cell)[:120] for cell in row.findall(A_NS + "tc")[:40]]
                                for row in rows[:100]]
                        _add_table(entry, grid, len(rows), len(table.findall(f"./{A_NS}tblGrid/{A_NS}gridCol")))
                    elif chart is not None:
                        chart_path = charts.get(chart.get(_R_NS + "id"))
                        if chart_path and chart_path in archive.namelist():
                            title = ET.fromstring(archive.read(chart_path)).find(f".//{_C_NS}title")
                            if title is not None:
                                entry["text"] = _xml_text(title)
                    else:
                        entry["text"] = _xml_text(node)
                    if entry.get("text"):
                        items.append(entry)
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError, ValueError):
        return {}
    return pages


_SVG_TAGS = {"rect", "circle", "ellipse", "line", "polygon", "polyline", "path", "text", "image", "g"}
_SVG_NUM = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _svg_transform(raw: str) -> tuple[float, float, float, float, float, float]:
    # Affine matrix a,b,c,d,e,f. Unsupported transforms are ignored safely.
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
    for kind, args in re.findall(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", raw or ""):
        vals = [float(x) for x in _SVG_NUM.findall(args)[:6]]
        if kind == "matrix" and len(vals) >= 6:
            q = tuple(vals[:6])
        elif kind == "translate" and vals:
            q = (1, 0, 0, 1, vals[0], vals[1] if len(vals) > 1 else 0)
        elif kind == "scale" and vals:
            q = (vals[0], 0, 0, vals[1] if len(vals) > 1 else vals[0], 0, 0)
        elif kind == "rotate" and len(vals) in (1, 3):
            radians = math.radians(vals[0])
            co, si = math.cos(radians), math.sin(radians)
            cx, cy = vals[1:] if len(vals) == 3 else (0, 0)
            q = (co, si, -si, co, cx - cx*co + cy*si, cy - cx*si - cy*co)
        elif kind in ("skewX", "skewY") and vals:
            tangent = math.tan(math.radians(vals[0]))
            q = (1, 0, tangent, 1, 0, 0) if kind == "skewX" else (1, tangent, 0, 1, 0, 0)
        else:
            continue
        qa, qb, qc, qd, qe, qf = q
        a,b,c,d,e,f = (a*qa+c*qb, b*qa+d*qb, a*qc+c*qd, b*qc+d*qd,
                        a*qe+c*qf+e, b*qe+d*qf+f)
    return a,b,c,d,e,f


def _svg_box(node: ET.Element, tf: tuple[float, float, float, float, float, float]):
    def val(key, default=0.0):
        try: return float(_SVG_NUM.search(node.attrib.get(key, "" ) or "").group(0))
        except (TypeError, ValueError, AttributeError): return default
    tag=node.tag.rsplit("}",1)[-1]
    if tag in {"rect","image"}: x,y,w,h=val("x"),val("y"),val("width"),val("height")
    elif tag=="text": x,y,w,h=val("x"),val("y")-val("font-size",12),max(8,len(_clean_text("".join(node.itertext())))*val("font-size",12)*.52),val("font-size",12)*1.25
    elif tag in {"circle","ellipse"}:
        cx,cy=val("cx"),val("cy"); rx=val("r") if tag=="circle" else val("rx"); ry=rx if tag=="circle" else val("ry")
        x,y,w,h=cx-rx,cy-ry,2*rx,2*ry
    elif tag=="line": x,y,x2,y2=val("x1"),val("y1"),val("x2"),val("y2"); x,y,w,h=min(x,x2),min(y,y2),abs(x2-x),abs(y2-y)
    elif tag == "path":
        points = markup.path_points(node.attrib.get("d", ""), _SVG_NUM)
        if not points:
            return None
        xs, ys = zip(*points)
        x, y, w, h = min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)
    elif tag in {"polygon", "polyline"}:
        vals = [float(q) for q in _SVG_NUM.findall(node.attrib.get("points", "")[:64000])]
        if len(vals) < 4 or len(vals) % 2:
            return None
        xs, ys = vals[::2], vals[1::2]
        x, y, w, h = min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)
    else: return None
    a,b,c,d,e,f=tf
    pts=[(a*x+c*y+e,b*x+d*y+f) for x,y in ((x,y),(x+w,y),(x,y+h),(x+w,y+h))]
    xs=[q[0] for q in pts]; ys=[q[1] for q in pts]
    return min(xs),min(ys),max(xs)-min(xs),max(ys)-min(ys)


def extract_svg(data: bytes) -> dict[int, list[dict]]:
    if len(data)>12*1024*1024 or any(token in data[:65536].upper()
        for token in (b"<!DOCTYPE", b"<!ENTITY")):
        return {}
    try:
        root=ET.fromstring(data)
        vb=[float(x) for x in _SVG_NUM.findall(root.attrib.get("viewBox",""))[:4]]
        if len(vb)!=4 or vb[2]<=0 or vb[3]<=0:
            vb=[0,0,float(root.attrib.get("width","1").replace("px","") or 1),float(root.attrib.get("height","1").replace("px","") or 1)]
        out=[]; seen=0
        if not all(math.isfinite(v) for v in vb) or vb[2] <= 0 or vb[3] <= 0:
            return {}
        def walk(node, tf, depth=0):
            nonlocal seen
            if seen>=5000 or depth > 128 or markup.hidden(node.attrib): return
            seen+=1
            local=_svg_transform(node.attrib.get("transform",""))
            a,b,c,d,e,f=tf; qa,qb,qc,qd,qe,qf=local
            nt=(a*qa+c*qb,b*qa+d*qb,a*qc+c*qd,b*qc+d*qd,a*qe+c*qf+e,b*qe+d*qf+f)
            tag=node.tag.rsplit("}",1)[-1]
            if tag in {"defs", "script", "style", "clipPath", "mask", "pattern", "symbol", "marker", "foreignObject"}:
                return
            if tag in _SVG_TAGS:
                box=_svg_box(node,nt)
                if box and all(math.isfinite(v) for v in box) and box[2]>0 and box[3]>0:
                    x,y,w,h=box
                    entry={"kind":"svg_element","tag":tag,"box":_norm_box((x-vb[0])/vb[2],(y-vb[1])/vb[3],w/vb[2],h/vb[3])}
                    if node.attrib.get("id"): entry["id"]=node.attrib["id"]
                    txt=_clean_text("".join(node.itertext()),120) if tag=="text" else ""
                    if txt: entry["text"]=txt
                    if entry["box"][2] and entry["box"][3]:
                        out.append(entry)
            for child in node: walk(child,nt,depth+1)
        walk(root,(1,0,0,1,0,0))
        return {1:out}
    except (ET.ParseError, ValueError, TypeError, AttributeError, OverflowError):
        return {}

def extract_document_structure_light(name: str, data: bytes) -> dict[int, list[dict]]:
    """Extract PPTX/DOCX/PDF structure without requiring LibreOffice or Playwright."""
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in (name or "") else ""
    if ext in (".html", ".htm"):
        return markup.extract_html(data)
    if ext == ".svg":
        return extract_svg(data)
    if ext == ".pptx":
        structs = {}
        with suppress(*SAFE_ERR, zipfile.BadZipFile):
            structs = extract_pptx(data)
        return structs if structs else extract_pptx_stdlib(data)
    if ext == ".docx":
        blocks = extract_docx_paragraphs(data)
        if not blocks:
            return {}
        return {
            1: [
                {
                    "kind": "docx_text",
                    "paginated": False,
                    **blk,
                }
                for blk in blocks
            ]
        }
    if ext == ".pdf":
        try:
            import pypdfium2 as pdfium
        except ImportError:
            from . import native_pdf

            with suppress(ValueError):
                return native_pdf.read(data)[1]
            return {}
        pages: dict[int, list[dict]] = {}
        try:
            with PDF_LOCK, closing(pdfium.PdfDocument(data)) as doc:
                for idx in range(min(len(doc), 200)):
                    page = doc[idx]
                    try:
                        pages[idx + 1] = extract_pdf_page(page, idx + 1)
                    finally:
                        page.close()
        except SAFE_ERR:
            return {}
        return pages
    return {}


_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]{2,}")


def _norm_match_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def _compact_chars(text: str) -> str:
    return re.sub(r"[\W_]+", "", _norm_match_text(text))


def _tokenize_for_match(text: str) -> set[str]:
    low = _norm_match_text(text)
    tokens = set(_ASCII_TOKEN_RE.findall(low))
    for run in _CJK_RUN_RE.findall(low):
        tokens.update(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def _text_elements(elements):
    """Index each table cell once, keeping row/column IDs, not the aggregate preview."""
    for elem in elements or ():
        if not isinstance(elem, dict) or elem.get("table_preview"):
            continue
        table = elem.get("table")
        if isinstance(table, dict) and (preview := elem.get("_cells") or table.get("preview")):
            for row, cells in enumerate(preview, 1):
                for col, cell in enumerate(cells, 1):
                    if cell:
                        yield {**elem, "text": cell, "table_row": row, "table_col": col}
            continue
        if isinstance(elem.get("text"), str) and elem["text"].strip():
            yield elem


def _distinct_phrase(text):
    return len(text) >= (6 if text.isdigit() else 4)


def _neighboring_runs(previous, current):
    """A font change can split one printed line into several PDF text runs."""
    if not previous or previous.get("kind") != current.get("kind"):
        return False
    if current.get("kind") not in {"pdf_text", "docx_text"} or previous.get("table_row") or current.get("table_row"):
        return False
    if current.get("kind") == "docx_text" and previous.get("paragraph_index") != current.get("paragraph_index"):
        return False
    if not previous.get("box") or not current.get("box"):
        return current.get("block_index") == previous.get("block_index", -2) + 1
    x, y, w, h = previous["box"]
    u, v, _, j = current["box"]
    shared = min(y+h, v+j) - max(y, v)
    return shared >= .4 * min(h, j) and -.15 * w <= u-x-w <= 1.8 * max(h,j)


def _ocr_hits(elements, compact, lines, tokens):
    hits = []
    # An OCR line may span adjacent PDF fragments or runs.
    fragments = []
    offset = 0
    parts = []
    previous = None
    for el in _text_elements(elements):
        raw = el["text"]
        value = _compact_chars(raw)
        if not value:
            continue
        if previous and not _neighboring_runs(previous, el):
            fragments.append("\0")
            offset += 1
        parts.append((el, value, offset))
        fragments.append(value)
        offset += len(value)
        previous = el
    stream = "".join(fragments)
    spans = []
    for line in lines:
        pos = stream.find(line)
        if pos >= 0:
            spans.append((pos, pos + len(line), line))
    for el, value, start in parts:
        phrases = {line for left, right, line in spans if left < start + len(value) and right > start}
        # Also count repeated occurrences, so the first one cannot win by accident.
        shared = _tokenize_for_match(el["text"]) & tokens
        if _distinct_phrase(value) and value in compact and (shared or value in lines):
            phrases.add(value)
        phrases.update(line for line in lines if line in value)
        if phrases or shared:
            hits.append((el, phrases, shared))
    return hits


def match_ocr_to_document(
    pages_structures: dict[int, list[dict]],
    ocr_text: str,
    *,
    review_id: str = "",
    version: int = 1,
) -> dict | None:
    """Rank by distinct evidence per page. Repeated captions cannot create certainty."""
    if not pages_structures or not isinstance(ocr_text, str):
        return None
    ocr = ocr_text[:4000]
    compact = _compact_chars(ocr)
    tokens = _tokenize_for_match(ocr)
    if not tokens and not _distinct_phrase(compact):
        return None
    lines = {_compact_chars(line) for line in re.split(r"[\r\n]+|\s+\|\s+", ocr, maxsplit=48)}
    lines = {line for line in lines if _distinct_phrase(line)}
    if _distinct_phrase(compact) and not lines:
        lines.add(compact)
    hits = {}
    frequencies = Counter()
    for num, elements in pages_structures.items():
        matches = _ocr_hits(elements, compact, lines, tokens)
        if matches:
            hits[int(num)] = matches
            frequencies.update(set().union(*(phrases | shared for _, phrases, shared in matches)))
    if not hits:
        return None

    def weight(phrases, shared):
        # Each phrase and each token vote at most once per page.
        return sum((5 + min(32, len(x)) / 4) / frequencies[x] for x in sorted(phrases)) + sum(
            1 / frequencies[x] for x in sorted(shared - phrases)
        )

    scores = {}
    for num, matches in hits.items():
        scores[num] = weight(set().union(*(x[1] for x in matches)), set().union(*(x[2] for x in matches)))
    ranked = sorted(scores, key=lambda num: (-scores[num], num))
    best = ranked[0]
    matches = hits[best]
    matches.sort(key=lambda m: -weight(m[1], m[2]))
    lead = matches[0]
    evidence = {p for _, phrases, _ in matches for p in phrases}
    values = [_compact_chars(el["text"]) for el, _, _ in matches]
    distinctive = {p for p in evidence if frequencies[p] == 1 and sum(p in value for value in values) <= 1}
    covered = set()
    for phrase in evidence:
        start = compact.find(phrase)
        if start >= 0:
            covered.update(range(start, start + len(phrase)))
    # A short label inside a large unrelated selection cannot confirm that
    # selection. A shared header may contribute coverage but never uniqueness.
    exact = bool(distinctive & lead[1]) and len(covered) >= .45 * len(compact) and (
        len(ranked) == 1 or scores[best] >= scores[ranked[1]] * 1.45
    )
    kind, label = ("exact", "精准匹配") if exact else ("inferred", "推测定位")
    paginated = lead[0].get("paginated", True)
    formatted = []
    for el, phrases, _ in matches[:4]:
        item = {"kind": el.get("kind") or "document_element",
                "match_kind": "exact" if exact and distinctive.intersection(phrases) else "inferred"}
        if paginated:
            item["page"] = best
        for key in ("slide", "shape_index", "shape_id", "shape_path", "name", "shape_type",
                    "paragraph_index", "table_index", "table_row", "table_col", "block_index",
                    "id", "tag", "selector", "style", "text", "box"):
            if el.get(key) is not None and el.get(key) != "":
                item[key] = el[key]
        formatted.append(item)
    place = f"第 {best} 页" if paginated else "文本（页码未知）"
    return {
        "review_id": review_id, "version": int(version or 1), "page": best if paginated else None,
        "match_kind": kind, "match_label": label, "matched_elements": formatted,
        "candidate_pages": ranked[:3] if paginated else [],
        "reason": f"{label}{place}「{lead[0]['text'][:50]}」",
    }


_PAGE_PATTERNS = (
    # "page 3 of 9", "slide 4 of 12", "Page 3/9"
    re.compile(r"(?i)\b(?:page|slide|p\.)\s*(\d{1,4})\s*(?:of|/)\s*(\d{1,4})\b"),
    # "第 3 页，共 9 页", "第3页/共9页", "第 3 页"
    re.compile(r"第\s*(\d{1,4})\s*[页張张](?:\s*[,，/\s]*共\s*(\d{1,4})\s*[页張张])?"),
    # "幻灯片 4/12", "幻灯片 4 / 12", "投影片 4"
    re.compile(r"(?:幻灯片|投影片)\s*(\d{1,4})(?:\s*(?:/|共)\s*(\d{1,4}))?"),
    # "#page=4" in browser PDF URLs
    re.compile(r"(?i)#(?:[^&]*&)?page=(\d{1,4})\b"),
)


def parse_native_page_hint(
    window_title: str = "",
    ax_text: str = "",
    url: str = "",
) -> dict | None:
    """Extract current page/slide number from Preview, Keynote, PowerPoint, Word, or browser PDFs."""
    sources = (
        ("ax_status", ax_text or ""),
        ("window_title", window_title or ""),
        ("url", url or ""),
    )
    for src, text in sources:
        if not text:
            continue
        for pat in _PAGE_PATTERNS:
            m = pat.search(text)
            if not m:
                continue
            page = int(m.group(1))
            total = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else None
            if 1 <= page <= 2000 and (total is None or page <= total <= 2000):
                out: dict = {"page": page, "source": src}
                if total is not None:
                    out["total"] = total
                return out
    return None


_VDSP_LOCK = threading.Lock()
_VDSP_FUNCS: tuple | None | bool = False
_PAGE_THUMB_LOCK = threading.Lock()
_PAGE_THUMB_CACHE: dict[tuple[int, bytes], tuple] = {}
_MAX_PAGE_THUMB_CACHE = 128


def _get_vdsp():
    """Lazily load macOS Accelerate vDSP_conv + vDSP_vfltu8 (zero dependencies)."""
    global _VDSP_FUNCS
    if _VDSP_FUNCS is not False:
        return _VDSP_FUNCS
    with _VDSP_LOCK:
        if _VDSP_FUNCS is not False:
            return _VDSP_FUNCS
        if sys.platform != "darwin":
            _VDSP_FUNCS = None
            return None
        try:
            acc = ctypes.CDLL("/System/Library/Frameworks/Accelerate.framework/Accelerate")
            conv = acc.vDSP_conv
            conv.argtypes = [
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_long,
                ctypes.c_ulong,
                ctypes.c_ulong,
            ]
            conv.restype = None
            vfltu8 = acc.vDSP_vfltu8
            vfltu8.argtypes = [
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_long,
                ctypes.c_ulong,
            ]
            vfltu8.restype = None
            _VDSP_FUNCS = (conv, vfltu8)
        except (OSError, AttributeError):
            _VDSP_FUNCS = None
        return _VDSP_FUNCS


def _integral_luma(pixels: bytes, w: int, h: int) -> tuple[list[int], list[int]]:
    """Build 2D prefix sums of luminance and luminance^2 for O(1) patch mean/variance."""
    stride = w + 1
    zeros = [0] * stride
    s1 = list(zeros)
    s2 = list(zeros)
    prev1 = zeros
    prev2 = zeros
    mv = memoryview(pixels)
    for y in range(h):
        row = mv[y * w : (y + 1) * w]
        r1 = [0, *accumulate(row)]
        r2 = [0, *accumulate(map(mul, row, row))]
        cur1 = list(map(add, prev1, r1))
        cur2 = list(map(add, prev2, r2))
        s1.extend(cur1)
        s2.extend(cur2)
        prev1 = cur1
        prev2 = cur2
    return s1, s2


def _match_template_on_page(
    crop_l,
    page_l,
    *,
    width_fracs: list[float],
    target_w: int = 96,
) -> tuple[float, list[float]] | None:
    """Coarse-to-fine Normalized Cross-Correlation (NCC) template search (vDSP-accelerated on macOS)."""
    from PIL import Image

    pw, ph = page_l.size
    cw, ch = crop_l.size
    if pw < 16 or ph < 16 or cw < 8 or ch < 8:
        return None
    scale_p = target_w / float(pw)
    sw = max(24, round(pw * scale_p))
    sh = max(24, round(ph * scale_p))
    page_small = page_l if (pw == sw and ph == sh) else page_l.resize((sw, sh), Image.Resampling.BILINEAR)
    p_bytes = page_small.tobytes()
    s1, s2 = _integral_luma(p_bytes, sw, sh)
    stride = sw + 1

    vdsp = _get_vdsp()
    a_ptr = None
    a_arr = None
    if vdsp is not None:
        v_conv, v_fltu8 = vdsp
        n_pix = sw * sh
        a_arr = array("f", [0.0]) * n_pix
        a_ptr = (ctypes.c_float * n_pix).from_buffer(a_arr)
        u8_buf = (ctypes.c_ubyte * n_pix).from_buffer_copy(p_bytes)
        v_fltu8(u8_buf, 1, a_ptr, 1, n_pix)

    crop_aspect = ch / float(cw)
    best_ncc = -1.0
    best_box: list[float] | None = None

    seen_dims: set[tuple[int, int]] = set()
    for frac in width_fracs:
        tw = max(8, min(sw, round(sw * frac)))
        th = max(8, round(tw * crop_aspect))
        if th > sh or (tw, th) in seen_dims:
            continue
        seen_dims.add((tw, th))
        tmpl = crop_l.resize((tw, th), Image.Resampling.BILINEAR, reducing_gap=2.0)
        t_bytes = tmpl.tobytes()
        n = tw * th
        t_mean = sum(t_bytes) / n
        t_zero = [v - t_mean for v in t_bytes]
        t_var = sum(map(mul, t_zero, t_zero))
        # Skip solid/nearly-blank patches so flat backgrounds never falsely match whitespace.
        if t_var < n * 25.0:
            continue
        t_norm = math.sqrt(t_var)
        min_pvar = n * 16.0
        inv_n = 1.0 / n
        max_y = sh - th
        max_x = sw - tw

        top_sc = -1.0
        top_x = 0
        top_y = 0

        if vdsp is not None and a_ptr is not None:
            v_conv = vdsp[0]
            flen = (th - 1) * sw + tw
            out_len = sw * sh - flen + 1
            f_arr = array("f", [0.0]) * flen
            for dy in range(th):
                f_arr[dy * sw : dy * sw + tw] = array("f", t_zero[dy * tw : (dy + 1) * tw])
            c_arr = array("f", [0.0]) * out_len
            f_ptr = (ctypes.c_float * flen).from_buffer(f_arr)
            c_ptr = (ctypes.c_float * out_len).from_buffer(c_arr)
            v_conv(a_ptr, 1, f_ptr, 1, c_ptr, 1, out_len, flen)

            min_pvar_sqrt = math.sqrt(min_pvar)
            thresh_dot = 0.0
            step = 2 if (max_x > 8 or max_y > 8) else 1
            passes = [(0, max_y + 1, 0, max_x + 1, step)]
            for idx_pass in range(2):
                if idx_pass == 1:
                    if step <= 1 or top_sc <= 0.45:
                        break
                    passes.append((
                        max(0, top_y - step),
                        min(max_y, top_y + step) + 1,
                        max(0, top_x - step),
                        min(max_x, top_x + step) + 1,
                        1,
                    ))
                y_start, y_end, x_start, x_end, step_sz = passes[idx_pass]
                for y0 in range(y_start, y_end, step_sz):
                    row_c = y0 * sw
                    y0_s = y0 * stride
                    y1_s = (y0 + th) * stride
                    for x0 in range(x_start, x_end, step_sz):
                        dot = c_arr[row_c + x0]
                        if dot <= thresh_dot:
                            continue
                        x1 = x0 + tw
                        ps = s1[y1_s + x1] - s1[y0_s + x1] - s1[y1_s + x0] + s1[y0_s + x0]
                        ps2 = s2[y1_s + x1] - s2[y0_s + x1] - s2[y1_s + x0] + s2[y0_s + x0]
                        p_var = ps2 - ps * ps * inv_n
                        if p_var < min_pvar:
                            continue
                        sc = dot / (t_norm * math.sqrt(p_var))
                        if sc > top_sc:
                            top_sc, top_x, top_y = sc, x0, y0
                            thresh_dot = top_sc * t_norm * min_pvar_sqrt
        else:
            t_rows = [t_zero[dy * tw : (dy + 1) * tw] for dy in range(th)]

            def eval_at(
                x0: int,
                y0: int,
                _tw=tw,
                _th=th,
                _inv_n=inv_n,
                _min_pvar=min_pvar,
                _trows=t_rows,
                _tn=t_norm,
            ) -> float:
                x1 = x0 + _tw
                y1 = y0 + _th
                i00 = y0 * stride + x0
                i10 = y0 * stride + x1
                i01 = y1 * stride + x0
                i11 = y1 * stride + x1
                ps = s1[i11] - s1[i10] - s1[i01] + s1[i00]
                ps2 = s2[i11] - s2[i10] - s2[i01] + s2[i00]
                p_var = ps2 - ps * ps * _inv_n
                if p_var < _min_pvar:
                    return -1.0
                dot = 0.0
                row_off = y0 * sw + x0
                for t_row in _trows:
                    dot += sum(map(mul, t_row, p_bytes[row_off : row_off + _tw]))
                    row_off += sw
                return dot / (_tn * math.sqrt(p_var))

            step = 3 if (max_x > 12 or max_y > 12) else 1
            for y0 in range(0, max_y + 1, step):
                for x0 in range(0, max_x + 1, step):
                    sc = eval_at(x0, y0)
                    if sc > top_sc:
                        top_sc, top_x, top_y = sc, x0, y0

            if step > 1 and top_sc > 0.45:
                cx, cy = top_x, top_y
                for y0 in range(max(0, cy - step), min(max_y, cy + step) + 1):
                    for x0 in range(max(0, cx - step), min(max_x, cx + step) + 1):
                        sc = eval_at(x0, y0)
                        if sc > top_sc:
                            top_sc, top_x, top_y = sc, x0, y0

        if top_sc > best_ncc:
            best_ncc = top_sc
            best_box = _norm_box(
                top_x / float(sw),
                top_y / float(sh),
                tw / float(sw),
                th / float(sh),
            )
            if best_ncc >= 0.90:
                break

    if best_box is None:
        return None
    return best_ncc, best_box


def _page_thumb_cached(raw_page: bytes):
    """Decode & cache 96px grayscale thumbnail by content digest so repeat matches skip PNG decode."""
    from PIL import Image, ImageStat

    key = (len(raw_page), hashlib.blake2b(raw_page, digest_size=16).digest())
    with _PAGE_THUMB_LOCK:
        hit = _PAGE_THUMB_CACHE.get(key)
    if hit is not None:
        return hit
    val = None
    try:
        with Image.open(io.BytesIO(raw_page)) as im:
            if min(im.size) >= 16 and im.height <= 5 * im.width:
                thumb = im.resize(
                    (96, max(24, round(96 * im.height / im.width))),
                    Image.Resampling.BILINEAR,
                    reducing_gap=2.0,
                ).convert("L")
                if ImageStat.Stat(thumb).stddev[0] >= 1:
                    val = (thumb, thumb.tobytes())
    except (OSError, ValueError):
        val = None
    with _PAGE_THUMB_LOCK:
        if len(_PAGE_THUMB_CACHE) >= _MAX_PAGE_THUMB_CACHE:
            _PAGE_THUMB_CACHE.clear()
        _PAGE_THUMB_CACHE[key] = val
    return val


def match_crop_visually(
    crop_bytes: bytes,
    page_images,
    *,
    page_hint: int | None = None,
    relative_box: list[float] | None = None,
    min_ncc: float = 0.74,
) -> dict | None:
    """Stream a mapping or SQLite rows. Rank small thumbnails before refining matches."""
    from PIL import Image, ImageStat

    if not crop_bytes:
        return None
    try:
        with Image.open(io.BytesIO(crop_bytes)) as raw_crop:
            crop_l = raw_crop.convert("L")
    except (OSError, ValueError):
        return None
    if min(crop_l.size) < 8 or ImageStat.Stat(crop_l).stddev[0] < 5:
        return None

    width_fracs = [0.18, 0.25, 0.34, 0.45, 0.58, 0.74, 0.92]
    if isinstance(relative_box, (list, tuple)) and len(relative_box) == 4:
        rw = float(relative_box[2])
        if 0.08 <= rw <= 1.0:
            width_fracs = [rw, min(1.0, rw * 1.15), max(0.08, rw * 0.85), *width_fracs]

    # At most 100 rendered pages. Keep just the thumbnails, never all full-size PNGs.
    rows = page_images.items() if isinstance(page_images, dict) else page_images
    thumbs = {}
    by_pixels: dict[bytes, list[int]] = {}
    for pnum, raw_page in rows:
        if not raw_page:
            continue
        cached = _page_thumb_cached(raw_page)
        if cached is None:
            continue
        thumb, tbytes = cached
        pnum_i = int(pnum)
        thumbs[pnum_i] = thumb
        by_pixels.setdefault(tbytes, []).append(pnum_i)
    # Identical pages must remain separate candidates, but need only one search.
    candidates = list(by_pixels.values())
    if len(candidates) > 6:
        coarse = []
        for group in candidates:
            hit = _match_template_on_page(crop_l, thumbs[group[0]], width_fracs=width_fracs, target_w=36)
            if hit:
                coarse.append((hit[0], group))
        coarse.sort(key=lambda pair: (-pair[0], pair[1][0]))
        candidates = [group for _, group in coarse[:6]]

    hits = []
    for group in candidates:
        hit = _match_template_on_page(crop_l, thumbs[group[0]], width_fracs=width_fracs)
        if hit:
            hits.extend((hit[0], p, hit[1]) for p in group)
    if not hits:
        return None
    hits.sort(key=lambda h: (-h[0], h[1] != page_hint, h[1]))
    score, page_num, doc_box = hits[0]
    if score < min_ncc:
        return None
    close = [p for s, p, _ in hits if score - s < 0.055]
    exact = score >= 0.80 and len(close) == 1
    result = {
        "page": page_num, "candidate_pages": close[:3], "score": round(score, 3),
        "match_kind": "exact" if exact else "inferred",
        "match_label": "精准定位 · 视觉匹配" if exact else "推测定位 · 视觉匹配",
    }
    if exact:
        result["doc_box"] = doc_box
    return result

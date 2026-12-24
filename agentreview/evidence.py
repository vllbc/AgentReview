"""Prepare the exact automatic context approved in a native preview.

The approved fields live only in memory. A restored queue knows that a review
took place but has no private snapshot, so it cannot infer any new details.
"""
import hashlib
import math

from . import locate, privacy

_AUTO=("application","bundle_id","window","document","kind","ocr_text","cursor_hex","url",
       "element","source_candidates","source_project","project","document_match")
_LOCAL=("baseline_safe","orig_size","window_id","masks","raw_before_path","overlap","type","box")


def sanitize_review_context(raw):
    if not isinstance(raw, dict):
        return None
    rid = str(raw.get("review_id") or "").strip()
    if not rid or len(rid) != 32 or any(ch not in "0123456789abcdef" for ch in rid):
        return None
    out = {
        "review_id": rid,
        "version": max(1, int(raw.get("version") or 1)),
        "kind": "web" if raw.get("kind") == "web" else "file",
    }
    name = str(raw.get("name") or "").strip()
    if name:
        out["name"] = privacy.redact_secrets(name)[:160]
    dpath = str(raw.get("deliverable_path") or "").strip()
    if dpath:
        out["deliverable_path"] = privacy.redact_secrets(dpath)[:500]
    durl = privacy.safe_url(raw.get("deliverable_url"))
    if durl:
        out["deliverable_url"] = durl
    return out


def public_fields(item):
    return {k:v for k,v in item.items() if k not in _LOCAL}


def _recipient(tid):
    return hashlib.sha256((tid or "").encode()).hexdigest()


def prepare(entry,tid):
    entry=dict(entry)
    snapshot=entry.pop("approved_context",None)
    review_ctx=sanitize_review_context(entry.get("review_context"))
    if entry.get("evidence_reviewed"):
        if not isinstance(snapshot,dict) or snapshot.get("recipient")!=_recipient(tid):
            # No access to the old context after restart or a recipient change.
            entry["minimal"]=True
        else:
            approved=snapshot.get("fields") or {}
            for key in _AUTO:
                entry.pop(key,None)
                if key in approved:
                    entry[key]=approved[key]
            if snapshot.get("project"):
                entry["source_project"]=snapshot["project"]
            entry.setdefault("source_candidates",[])
    if entry.get("masks"):
        privacy.regions(entry["masks"])
    cleaned = privacy.prepare(entry)
    if review_ctx:
        cleaned["review_context"] = review_ctx
    return cleaned


def active_project(data,entries,tid):
    from . import client as _client
    active_project=None
    if not data.get("manual_only") and any(not (e.get("masks") or e.get("minimal")) for e in entries):
        active_project=_client.project_for_target(tid,data.get("project") or data.get("folder"),
            document=next((e["document"] for e in entries if isinstance(e.get("document"),str)),None))

    return active_project


def _sanitize_element(raw):
    if not isinstance(raw, dict):
        return None
    out = {}
    for k in ("role", "subrole", "title", "text", "description", "dom_id"):
        v = raw.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:200]
    classes = raw.get("dom_classes")
    if isinstance(classes, list):
        clean_cls = [
            c.strip()[:60] for c in classes if isinstance(c, str) and c.strip()
        ]
        if clean_cls:
            out["dom_classes"] = clean_cls[:8]
    ancestors = raw.get("ancestor_path")
    if isinstance(ancestors, list):
        clean_anc = [
            a.strip()[:80] for a in ancestors if isinstance(a, str) and a.strip()
        ]
        if clean_anc:
            out["ancestor_path"] = clean_anc[:6]
    return out or None


def _clean_rect(raw, length=4):
    if not isinstance(raw, (list, tuple)) or len(raw) != length:
        return None
    try:
        values=[round(float(v),4) for v in raw]
        return values if all(map(math.isfinite,values)) else None
    except (TypeError, ValueError):
        return None


def recording_note(entry):
    note_parts = []
    offset=float(entry.get("trim_offset") or entry.get("trim_start") or 0)
    count=int(entry.get("masked_count") or len(entry.get("masks") or []))
    if offset:
        note_parts.append(f"[原片 {offset:g}s 起]")
    if count:
        note_parts.append(f"[全程遮挡 {count} 处]")
    if entry.get("muted") or entry.get("mute"):
        note_parts.append("[静音]")
    if entry.get("application"):
        note_parts.append(f"[{str(entry['application'])[:80]}]")
    safe_url = privacy.safe_url(entry.get("url"))
    if safe_url:
        note_parts.append(safe_url)
    elif entry.get("window"):
        note_parts.append(str(entry["window"])[:160])
    user_note = (entry.get("text") or "").strip()
    if user_note:
        note_parts.append(user_note)
    note = " ".join(note_parts)[:4000]
    return note,user_note


def context(entry,project):
    """One allowlist for preview, feedback and Markdown. Never return local media paths."""
    item={}
    safe_url=privacy.safe_url(entry.get("url"))
    for k, limit in (
        ("application", 100),
        ("bundle_id", 160),
        ("window", 200),
        ("document", 500),
        ("kind", 40),
        ("ocr_text", 600),
        ("cursor_hex", 16),
    ):
        v = entry.get(k)
        if isinstance(v, str) and v.strip():
            val = v.strip()[:limit]
            item[k] = val
    if safe_url:
        item["url"] = safe_url
    for rk in ("screen_rect", "window_rect", "relative_box"):
        rect = _clean_rect(entry.get(rk))
        if rect:
            item[rk] = rect
    size_pt = _clean_rect(entry.get("size_pt"), length=2)
    if size_pt and size_pt[0] > 0 and size_pt[1] > 0:
        item["size_pt"] = size_pt
    if isinstance(entry.get("scale"), (int, float)) and 0.5 <= float(entry["scale"]) <= 4.0:
        item["scale"] = round(float(entry["scale"]), 2)
    if entry.get("appearance") in ("dark", "light"):
        item["appearance"] = entry["appearance"]

    if entry.get("minimal"):
        item["minimal"]=True
    review_ctx = sanitize_review_context(entry.get("review_context"))
    if review_ctx:
        item["review_id"] = review_ctx["review_id"]
        item["review_version"] = review_ctx["version"]
        if review_ctx.get("deliverable_path"):
            item["deliverable_path"] = review_ctx["deliverable_path"]
        if review_ctx.get("deliverable_url"):
            item["deliverable_url"] = review_ctx["deliverable_url"]
        if review_ctx.get("name"):
            item["deliverable_name"] = review_ctx["name"]
    if entry.get("video_path"):
        # The recording carries its note and previewed screen context only.
        keep = ("application","window","url","minimal","review_id","review_version","deliverable_path","deliverable_url","deliverable_name")
        return {k:v for k,v in item.items() if k in keep}
    elem=_sanitize_element(entry.get("element"))
    if elem:
        item["element"]=elem
    if (
        review_ctx
        and review_ctx["kind"] == "file"
        and not entry.get("minimal")
        and not entry.get("masks")
    ):
        from . import structure

        page_hint = entry.get("native_page_hint")
        if not (isinstance(page_hint, int) and 1 <= page_hint <= 2000):
            parsed_hint = structure.parse_native_page_hint(
                window_title=str(entry.get("window") or ""),
                ax_text=str(entry.get("native_page_text") or ""),
                url=str(entry.get("url") or ""),
            )
            page_hint = parsed_hint["page"] if parsed_hint else None
        if page_hint:
            item["native_page_hint"] = page_hint
        doc_match = entry.get("document_match")
        if not isinstance(doc_match, dict):
            doc_match = match_bound_document(
                review_ctx["review_id"],
                review_ctx["version"],
                item.get("ocr_text") or "",
                review_ctx.get("deliverable_path"),
                page_hint=page_hint,
            )
        if isinstance(doc_match, dict):
            item["document_match"] = doc_match
    candidates=entry.get("source_candidates")
    reviewed=bool(entry.get("evidence_reviewed"))
    if entry.get("source_project") and str(entry["source_project"])!=str(project):
        candidates=[] if reviewed else None
    if (not isinstance(candidates,list) and project and not reviewed
            and not entry.get("minimal") and not entry.get("masks")):
        candidates=locate.locate_source(project,url=safe_url,element=elem,ocr_text=item.get("ocr_text"),
            document=item.get("document"),limit=3)
    checked=[]
    if candidates and project and not (entry.get("minimal") or entry.get("masks")):
        checked=privacy.clean(locate.checked_candidates(project,candidates))
        if reviewed:
            # An editor may have changed the file while the preview was open.
            # Never attach a different snippet even from the same file and line.
            checked=[hint for hint in checked if hint in candidates]
    if checked:
        item["source_candidates"]=checked
    item["source_kind"]="candidate" if checked else "visual"
    return item


def match_bound_document(
    review_id: str,
    version: int,
    ocr_text: str,
    deliverable_path: str | None = None,
    *,
    page_hint: int | None = None,
) -> dict | None:
    """Match redacted screenshot OCR + native page hint against a bound PPTX/DOCX/PDF review."""
    if not review_id or (not ocr_text and not page_hint):
        return None
    from contextlib import suppress
    from pathlib import Path

    from . import server, structure

    pages: dict[int, list[dict]] = {}
    count = 0
    with server.db() as con:
        row = con.execute(
            "SELECT json_extract(data, ?) FROM reviews WHERE id=?",
            (f"$.versions[{int(version or 1)-1}].pages", review_id),
        ).fetchone()
        if row:
            count = int(row[0] or 0)
        for pnum, raw in con.execute(
            "SELECT p, data FROM structures WHERE id=? AND v=? ORDER BY p",
            (review_id, int(version or 1)),
        ):
            elems = server.json.loads(raw)
            if isinstance(elems, list):
                pages[int(pnum)] = elems
    if not pages and deliverable_path:
        p = Path(deliverable_path)
        with suppress(OSError, ValueError):
            if p.suffix.lower() in (".pptx", ".docx", ".pdf", ".svg", ".html", ".htm") and p.is_file() and p.stat().st_size <= 100_000_000:
                pages = structure.extract_document_structure_light(p.name, p.read_bytes())
    if not count and pages and all(el.get("paginated", True) for elems in pages.values() for el in elems):
        count = max(pages)
    ocr_hit = structure.match_ocr_to_document(pages, ocr_text, review_id=review_id, version=version)
    if not (type(page_hint) is int and 1 <= page_hint <= (count or 2000)):
        return ocr_hit
    if ocr_hit and ocr_hit.get("page") == page_hint:
        return ocr_hit
    if ocr_hit and ocr_hit.get("page"):
        # The active page shown by the viewer may be adjacent to the selection.
        ocr_hit.update(match_kind="inferred", match_label="推测定位", conflict=True,
                       candidate_pages=list(dict.fromkeys([ocr_hit["page"], page_hint, *ocr_hit["candidate_pages"]]))[:3],
                       reason=f"文字指向第 {ocr_hit['page']} 页，窗口显示第 {page_hint} 页，请核对")
        for el in ocr_hit["matched_elements"]:
            el["match_kind"] = "inferred"
        return ocr_hit
    return {
        "review_id": review_id, "version": int(version or 1), "page": page_hint,
        "match_kind": "inferred", "match_label": "推测定位 · 窗口页码",
        "matched_elements": (ocr_hit or {}).get("matched_elements", []),
        "candidate_pages": [page_hint],
        "reason": f"窗口显示第 {page_hint} 页，请核对原文",
    }


def entry_project(entry,active,tid,manual_only=False):
    if manual_only or entry.get("minimal") or entry.get("masks"):
        return None
    return active if tid or entry.get("evidence_reviewed") else entry.get("project") or active


def preview(data):
    """Pure preview. Do not create a review, read attachment files or contact receivers."""
    tid=None if data.get("manual_only") else data.get("target") or None
    items=data.get("items")
    if not isinstance(items,list) or not items:
        raise ValueError("当前会话没有待发的批注")
    if any((entry.get("target") or None)!=tid or entry.get("request_id") for entry in items):
        raise ValueError("接收者或批次已变化，请刷新后预览")
    entries=[prepare(e,tid) for e in items]
    project=active_project(data,entries,tid)
    rows=[]
    for entry in entries:
        root=entry_project(entry,project,tid,data.get("manual_only"))
        fields=context(entry,root)
        video=bool(entry.get("video_path"))
        note=recording_note(entry)[0] if video else (entry.get("text") or "").strip()
        approval={"recipient":_recipient(tid),"fields":fields}
        if root and fields.get("source_candidates"):
            approval["project"]=str(root)
        rows.append({"kind":"recording" if video else "image","text":note,"context":fields,
                     "approval":approval,"masked":bool(entry.get("masks") or entry.get("masked_count"))})
    return {"items":rows}

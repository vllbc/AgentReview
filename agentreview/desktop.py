"""macOS menu bar client. The native helper sends only confirmed selections via stdin."""

import base64
import hashlib
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import suppress
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, ImageDraw
from starlette.datastructures import Headers

from . import (
    agents,
    artifacts,
    deliverable,
    evidence,
    live,
    media,
    messages,
    privacy,
    updater,
    vision_opt,
)
from .cli import ensure_server
from .server import (
    NativeBatch,
    Submission,
    commit_submission,
    db,
    deliver_submitted,
    get,
    maybe_auto_prune,
    save,
    store_recording,
    submit_review,
)
from .tool_paths import find_tool


def _attach_recording(rid: str, entry: dict, *, review_version: int = 1, staged_page: int | None = None):
    src = Path(entry["video_path"])
    if not src.is_file():
        raise ValueError("录制文件不存在")
    keyframes_bytes: list[bytes] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        mp4_out = tmp_dir / "clip.mp4"
        prepared="prepared_digest" in entry
        if prepared:
            # Materialize a private snapshot, ensuring keyframes and delivered bytes
            # always refer to exactly the movie shown at confirmation.
            artifacts.write(mp4_out,media.read_preview(src,entry))
            converted=True
        else:
            converted=media.render(src,entry,mp4_out)
        video_path=mp4_out if converted else src
        mime="video/mp4" if converted else "video/quicktime"
        dur=media.duration(video_path,entry.get("duration_ms"))
        ffmpeg=find_tool("ffmpeg")
        if ffmpeg:
            if dur <= 1.2:
                stamps = [0.0]
            elif dur <= 3.5:
                stamps = [0.1, dur * 0.5, max(0.2, dur - 0.15)]
            else:
                stamps = [
                    0.15,
                    dur * 0.33,
                    dur * 0.66,
                    max(0.2, dur - 0.2),
                ]
            for idx, ts in enumerate(stamps):
                kf_file = tmp_dir / f"kf-{idx:02d}.png"
                subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-ss",
                        f"{ts:.2f}",
                        "-i",
                        str(video_path),
                        "-vf",
                        "scale='min(1280,iw)':-2",
                        "-frames:v",
                        "1",
                        str(kf_file),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                if kf_file.is_file() and kf_file.stat().st_size > 100:
                    keyframes_bytes.append(kf_file.read_bytes())
        if keyframes_bytes:
            keyframes_bytes, kf_stats = vision_opt.dedup_keyframes(keyframes_bytes)
            vision_opt.record_token_savings(keyframe_saved=kf_stats.get("tokens_saved", 0))
        if video_path.stat().st_size > 50 * 1024 * 1024:
            raise ValueError("录屏超过 50 MB，请先裁剪")
        video_bytes = video_path.read_bytes()
        if not video_bytes or len(video_bytes) > 50 * 1024 * 1024:
            raise ValueError("录制文件过大或为空")
        # Bound reviews publish media together with the matching comments.
        page_num = staged_page
        if page_num is None:
            with db(True) as con:
                s = get(con, rid, review_version)
                if s["versions"][-1]["pages"] == 0 and keyframes_bytes:
                    s["versions"][-1]["pages"] = 1
                    con.execute("INSERT INTO images VALUES(?,?,?,?)", (rid, review_version, 1, keyframes_bytes[0]))
                    save(con, s)
                page_num = max(1, s["versions"][-1]["pages"])
        kf_uploads = [
            UploadFile(filename=f"kf-{i}.png", file=io.BytesIO(kb))
            for i, kb in enumerate(keyframes_bytes)
        ]
        note,user_note=evidence.recording_note(entry)
        rec = store_recording(
            rid,
            file=UploadFile(
                filename="recording.mp4" if mime == "video/mp4" else "recording.mov",
                file=io.BytesIO(video_bytes),
                headers=Headers({"content-type": mime}),
            ),
            version=review_version,
            page=page_num,
            duration_ms=round(dur * 1000),
            note=note,
            transcript="",
            keyframes=kf_uploads,
        )
        rec["user_note"] = user_note[:4000]
        if staged_page is None:
            with db(True) as con:
                state = get(con, rid, review_version)
                state.setdefault("recordings", []).append(rec)
                state["status"] = "draft"
                save(con, state)
        return rec


def _submission_digest(data, tid):
    # Hash only fields that survive native queue recovery. Enrichment such as
    # OCR is deliberately volatile. Don't build a second copy of a large batch.
    digest = hashlib.sha256()
    entries = data.get("items") if isinstance(data.get("items"), list) else [data]
    digest.update(json.dumps([tid, len(entries)]).encode())
    for item in entries:
        stable = {k: item[k] for k in ("target", "media_id", "text", "video_path",
            "prepared_digest", "image_digest", "baseline_digest", "baseline_id", "masks", "minimal", "evidence_reviewed", "trim_start", "trim_end", "mute")
            if k in item}
        rctx = evidence.sanitize_review_context(item.get("review_context"))
        if rctx:
            stable["review_id"] = rctx["review_id"]
            stable["review_version"] = rctx["version"]
        digest.update(json.dumps(stable,sort_keys=True,separators=(",", ":")).encode())
        for key in ("png", "safe_baseline_png"):
            digest.update(hashlib.sha256((item.get(key) or "").encode("ascii")).digest())
    return digest.hexdigest()


def _receipt(con, request_id, fingerprint, tid):
    """Lookup is side-effect free. Never fetch media or contact an agent here."""
    row=con.execute(
        "SELECT id FROM reviews WHERE json_valid(data) AND json_extract(data,'$.request_id')=?",
        (request_id,),
    ).fetchone()
    if row:
        state=get(con,row[0])
        if state.get("submission_digest") not in (None,fingerprint):
            raise ValueError("这次重试的收件人或内容已变化。请核对历史记录，保留新批注并单独发送。")
        batch=state.get("receipt") or state.get("batch") or state.get("completed")
        if not batch:
            return {"id":row[0],"delivery":"incomplete"}
        current=state.get("batch") or state.get("completed")
        delivery=state.get("delivery","uncertain" if tid else "local")
        if tid and state.get("completed") == batch:
            delivery = "received"
        if state.get("status") in ("transferred","returned") or (current and current!=batch):
            delivery="reassigned"
        return {"id":row[0],"batch":batch,"delivery":delivery,"completed":bool(state.get("completed")),
                "matched":state.get("submission_digest")==fingerprint}
    # Multi-round deliverable reviews record per-request receipts inside request_receipts.
    row2 = con.execute(
        "SELECT id FROM reviews WHERE json_valid(data) AND json_extract(data, ?) IS NOT NULL",
        (f"$.request_receipts.{request_id}",),
    ).fetchone()
    if not row2:
        return None
    state = get(con, row2[0])
    rec = (state.get("request_receipts") or {}).get(request_id) or {}
    if rec.get("submission_digest") not in (None, fingerprint):
        raise ValueError("这次重试的收件人或内容已变化。请核对历史记录，保留新批注并单独发送。")
    batch = rec.get("batch")
    if not batch:
        if state.get("batch") or state.get("completed"):
            return {"id": row2[0], "delivery": "changed", "bound_review": True}
        return {"id": row2[0], "delivery": "incomplete", "bound_review": True}
    delivery = rec.get("delivery", "uncertain" if tid else "local")
    if state.get("batch") == batch:
        delivery = state.get("delivery", delivery)
    elif tid and state.get("completed") == batch:
        delivery = "received"
    elif delivery == "sending":
        delivery = "uncertain"
    if state.get("status") in ("transferred", "returned") or (
        batch not in (state.get("batch"), state.get("completed")) and delivery != "received"
    ):
        delivery = "reassigned"
    return {
        "id": row2[0],
        "batch": batch,
        "delivery": delivery,
        "completed": bool(state.get("completed") == batch),
        "matched": rec.get("submission_digest") == fingerprint,
        "bound_review": True,
        "deliverable_kind": "web" if state.get("web") else "file",
        "version": rec.get("version") or state["version"],
    }


def receipts(batches):
    """Recover only receipts for the exact requests from the restored queue."""
    results={}
    with db() as con:
        for data in batches:
            key=data["request_id"]
            tid=data.get("target") or None
            try:
                receipt=_receipt(con,uuid.UUID(key).hex,_submission_digest(data,tid),tid)
            except (TypeError,ValueError,KeyError):
                results[key]={"delivery":"changed"}
                continue
            results[key]=receipt or {"delivery":"missing"}
    return {"receipts":results}


def send(data, tid):
    """Serialize retries across both the private socket and subprocess fallback."""
    if data.get("manual_only"):
        tid=None
    if not data.get("request_id"):
        return _send(data, tid)
    import fcntl

    request_id = uuid.UUID(data["request_id"]).hex
    fingerprint = _submission_digest(data, tid)
    home = agents.home()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / ("submit-" + request_id[0] + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with db() as con:
            found=_receipt(con,request_id,fingerprint,tid)
        if found and found["delivery"] in ("reassigned", "changed"):
            raise ValueError("批注已更新，请查看最新历史记录")
        if found and found.get("batch"):
            msg = messages.desktop_message(found["id"], found["batch"],
                                           deliverable_kind=found.get("deliverable_kind"), version=found.get("version"))
            reply = {**found, "recovered": True, "message": msg}
            if not tid and data.get("copy_markdown"):
                from .client import history
                saved=history(review_id=found["id"], receipt_id=request_id)["items"]
                if not saved or saved[0].get("batch") != found["batch"]:
                    raise ValueError("批注已更新，请从历史中重新复制")
                reply["markdown"]=saved[0]["markdown"]
            return reply
        if data.get("receipt_only"):
            raise ValueError("没有找到原批次回执。请先核对历史和接收者，再决定是否重试。")
        if any(entry.get("media_missing") for entry in data.get("items",[])):
            raise ValueError("原批次尚未提交，附件缺失。请恢复文件后重试。")
        if found and not found.get("bound_review"):
            from .server import delete_review
            delete_review(found["id"],discard_draft=True)
        return _send(data, tid, request_id, fingerprint)


def _bound_deliverable_review(entries, tid):
    ctxs = [evidence.sanitize_review_context(e.get("review_context")) for e in entries]
    if not any(ctxs):
        return None
    rids = {c["review_id"] for c in ctxs if c}
    if len(rids) != 1 or not all(ctxs):
        if tid:
            raise ValueError("一次只能发送同一份审阅的批注，请分别发送或选择仅复制")
        return None
    parent_rid = next(iter(rids))
    with db() as con:
        row = con.execute("SELECT data FROM reviews WHERE id=?", (parent_rid,)).fetchone()
        s = json.loads(row[0]) if row else {}
        if not s or s.get("desktop") or s.get("status") in ("transferred", "returned"):
            if tid:
                raise ValueError("原审阅已删除或转交，请从历史中打开最新审阅，或选择仅复制")
            return None
        # A plain browser import has neither a binding nor a revision batch.
        # Make a local copy without converting the original into an agent review.
        if not tid and (s.get("linked") or not s.get("managed")):
            return None
        if s.get("file_policy", {}).get("restored"):
            raise ValueError("已撤销覆盖，请重新应用修订或重新打开原稿审阅")
        if any(c["version"] != s["version"] for c in ctxs):
            raise ValueError("交付物已更新，请核对新版后重新批注，旧批注仍在队列中")
        binding = con.execute(
            "SELECT thread FROM bindings WHERE id=?", (parent_rid,)
        ).fetchone()
        bound_tid = binding[0] if binding else None
        # An empty destination is an explicit local copy, even on a linked
        # dock. It cannot inherit the document's notification target.
        if tid and (bound_tid != tid or not s.get("linked")):
            raise ValueError("接收者与原审阅不一致，请从历史中重新打开原审阅，或选择仅复制")
        if bound_tid and not tid:
            return None
        return parent_rid, s, bound_tid


def _send(data, tid, request_id=None, fingerprint=None):
    entries = data.get("items") if isinstance(data.get("items"), list) else [data]
    if not entries:
        raise ValueError("没有待提交的批注")

    # The native queue may outlive the destination selected in the menu.
    # Never silently send a mixed batch to the last selected conversation.
    if any("target" in e and (e["target"] or None) != tid for e in entries):
        tid = None
    if tid and any("review_context" in e and not evidence.sanitize_review_context(e["review_context"]) for e in entries):
        raise ValueError("审阅信息不完整，请从历史中重新打开原审阅，或选择仅复制")
    entries = [evidence.prepare(entry,tid) for entry in entries]
    bound = _bound_deliverable_review(entries, tid)
    if bound:
        parent_rid, parent_state, bound_tid = bound
        return _prepare_bound_batch(
            parent_rid,
            parent_state,
            bound_tid,
            data,
            entries,
            tid,
            request_id=request_id,
            fingerprint=fingerprint,
        )
    apps = [
        str(e.get("application")).strip()[:80]
        for e in entries
        if isinstance(e.get("application"), str) and e.get("application").strip()
    ]
    unique_apps = list(dict.fromkeys(apps))
    session_name = f"Desktop · {unique_apps[0]}" if len(unique_apps) == 1 else "Desktop"
    rid = live.create_session(session_name, tid, "desktop", request_id=request_id, submission_digest=fingerprint)
    try:
        return _prepare_batch(rid,data,entries,tid)
    except Exception:
        # A partially staged batch cannot be resumed. Never discard a delivery
        # that may already have reached its recipient.
        from .server import delete_review
        with suppress(Exception):
            delete_review(rid,discard_draft=True)
        raise


def _locate_document_crop(rid, version, item, probe):
    """A second, independent signal can confirm a page or reveal an ambiguous match."""
    from . import structure

    text = item.get("document_match") or {}
    native = item.get("native_page_hint")
    hint = text.get("page") if text.get("match_kind") == "exact" else native
    confident_hint = hint and not text.get("conflict")
    hit = None
    with db() as con:
        if confident_hint:
            row = con.execute("SELECT data FROM images WHERE id=? AND v=? AND p=?", (rid, version, hint)).fetchone()
            if row:
                hit = structure.match_crop_visually(probe, {hint: row[0]}, page_hint=hint,
                                                    relative_box=item.get("relative_box"))
        if not hit or hit["match_kind"] != "exact":
            rows = con.execute("SELECT p, data FROM images WHERE id=? AND v=? ORDER BY p", (rid, version))
            hit = structure.match_crop_visually(probe, rows, relative_box=item.get("relative_box"))
        if not hit:
            return text or None
        page = hit["page"]
        if text.get("match_kind") == "exact" and page != text.get("page"):
            if hit["match_kind"] != "exact":
                return text
            return {
                **text, "match_kind": "inferred", "match_label": "推测定位", "conflict": True,
                "candidate_pages": [text["page"], page],
                "matched_elements": [{**el, "match_kind": "inferred"} for el in text["matched_elements"]],
                "reason": f"文字指向第 {text['page']} 页，图像指向第 {page} 页，请核对",
            }
        if hit["match_kind"] != "exact" and text:
            return text
        box = hit.get("doc_box")
        elements = []
        if box:
            row = con.execute("SELECT data FROM structures WHERE id=? AND v=? AND p=?", (rid, version, page)).fetchone()
            if row:
                elements = structure.match_elements(json.loads(row[0]), box, limit=4)
        if text.get("page") == page and text.get("match_kind") == "exact":
            return {**text, "doc_box": box, "visual_score": hit["score"],
                    "matched_elements": text.get("matched_elements") or elements}
        # Never keep text, element IDs or boxes from a different page.
        return {
            "review_id": rid, "version": version, **hit, "visual_score": hit["score"],
            "matched_elements": elements,
            "reason": f"{hit['match_label']}第 {page} 页" if box else "图像可能出现在多个位置，请核对候选页",
        }


def _prepare_bound_batch(
    rid,
    parent_state,
    bound_tid,
    data,
    entries,
    tid,
    *,
    request_id=None,
    fingerprint=None,
):
    """Attach dock screenshots/recordings directly onto a bound deliverable review."""
    crop_dir = artifacts.folder(rid, "crops")
    rich_entries: list[dict] = []
    staged = NativeBatch(bound_tid, parent_state.get("batch"), request_id, fingerprint, [], [])
    created_files: list[Path] = []
    total_vision_saved = 0
    current_version = int(parent_state.get("version") or 1)
    deliv_kind = "web" if parent_state.get("web") else "file"
    active_project = evidence.active_project(data, entries, tid) or parent_state.get("project")

    try:
        for entry in entries:
            proj_dir = evidence.entry_project(entry, active_project, tid, data.get("manual_only"))
            fields = evidence.context(entry, proj_dir)
            meta = {**fields, "text": (entry.get("text") or "").strip()}
            if entry.get("video_path"):
                rec = _attach_recording(
                    rid,
                    entry,
                    review_version=current_version,
                    staged_page=max(1, parent_state["versions"][-1].get("pages", 0)),
                )
                if rec:
                    staged.recordings.append(rec)
                    created_files.extend(Path(p) for p in [rec["path"], *rec["keyframe_paths"]])
                    meta["text"] = rec.get("note") or meta["text"]
                    meta["video_file_path"] = rec.get("path")
                    meta["keyframe_paths"] = rec.get("keyframe_paths") or []
                rich_entries.append(meta)
                continue
            text = meta["text"]
            if not 0 < len(text) <= 4000:
                raise ValueError("请填写 1 至 4000 字批注")
            raw = privacy.mask_image(
                media.read_queue_image(entry)
                if entry.get("stored_image")
                else base64.b64decode(entry["png"], validate=True),
                entry.get("masks"),
            )
            png_bytes, opt_info = vision_opt.optimize_image_for_ai(
                raw, orig_size=entry.get("orig_size")
            )
            total_vision_saved += int(opt_info.get("tokens_saved") or 0)
            crop_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            cid = uuid.uuid4().hex
            crop_file = crop_dir / f"crop-{cid}.png"
            artifacts.write(crop_file, png_bytes)
            created_files.append(crop_file)

            raw_before_file = None
            if entry.get("stored_baseline") or entry.get("safe_baseline_png"):
                clean = privacy.mask_image(
                    media.read_queue_image(entry, baseline=True)
                    if entry.get("stored_baseline")
                    else base64.b64decode(entry["safe_baseline_png"], validate=True),
                    entry.get("masks"),
                )
                with Image.open(io.BytesIO(clean)) as baseline, Image.open(io.BytesIO(raw)) as marked:
                    if baseline.format != "PNG" or baseline.size != marked.size:
                        raise ValueError("验收底图与批注图尺寸不一致，请重新框选")
                raw_opt, _ = vision_opt.optimize_image_for_ai(clean, orig_size=entry.get("orig_size"))
                raw_before_file = crop_dir / f"baseline-{cid}.png"
                artifacts.write(raw_before_file, raw_opt)
                created_files.append(raw_before_file)
            elif isinstance(entry.get("raw_png"), str) and entry["raw_png"]:
                with suppress(ValueError, OSError):
                    raw_before_bytes = base64.b64decode(entry["raw_png"], validate=True)
                    raw_opt, _ = vision_opt.optimize_image_for_ai(
                        raw_before_bytes, orig_size=entry.get("orig_size")
                    )
                    raw_before_file = crop_dir / f"raw-{cid}.png"
                    artifacts.write(raw_before_file, raw_opt)
                    created_files.append(raw_before_file)

            item = {**fields, "baseline_safe": True, "orig_size": opt_info["orig_size"]}
            if entry.get("masks"):
                item["masks"] = entry["masks"]
            if type(entry.get("window_id")) is int and entry["window_id"] > 0:
                item["window_id"] = entry["window_id"]
            item["crop_path"] = str(crop_file)
            if raw_before_file:
                item["raw_before_path"] = str(raw_before_file)
            item["vision_opt"] = {
                "mode": opt_info["mode"],
                "ai_size": opt_info["ai_size"],
                "tokens_saved": opt_info["tokens_saved"],
            }
            item.update(type="desktop", box=[0, 0, 1, 1])

            doc_box = None
            doc_match = item.get("document_match") if isinstance(item.get("document_match"), dict) else None
            if (
                deliv_kind == "file"
                and not entry.get("minimal")
                and not entry.get("masks")
            ):
                probe = raw_before_file.read_bytes() if raw_before_file else png_bytes
                doc_match = _locate_document_crop(rid, current_version, item, probe)
                if doc_match:
                    doc_box = doc_match.get("doc_box")
                    item["document_match"] = doc_match
                    meta["document_match"] = doc_match

            matched_page = int(doc_match["page"]) if doc_match and doc_match.get("page") else 1
            pages_n = int(parent_state["versions"][-1].get("pages") or 0)
            page_num = matched_page if (pages_n == 0 or 1 <= matched_page <= pages_n) else 1
            comment_rec = {
                "id": cid, "version": current_version, "page": page_num, "box": [0, 0, 1, 1],
                "text": text, "status": "open", "replies": [], "created": time.time(),
                "desktop_capture": item,
            }
            if doc_box:
                comment_rec["doc_box"] = doc_box
            staged.comments.append(comment_rec)
            meta["crop_path"] = str(crop_file)
            rich_entries.append(meta)

        target, state = commit_submission(
            rid, Submission(version=current_version, notify=bool(bound_tid)),
            rejecting_cid=data.get("_rejecting_cid"), native=staged,
        )
    except Exception:
        # Until the transaction commits, no native item is visible to readers.
        for fp in created_files:
            with suppress(OSError):
                fp.unlink(missing_ok=True)
        raise

    batch = state.get("batch")
    if target:
        state = deliver_submitted(target, state)
    vision_opt.record_token_savings(vision_saved=total_vision_saved)
    if state.get("pending_verify"):
        with db(True) as con:
            s = get(con, rid)
            s["pending_verify"] = any(
                c.get("status") == "review" and not c.get("follow_up")
                for c in s.get("comments", [])
            )
            save(con, s)
    deliverable.post_native_notification()
    out = {
        "id": rid,
        "review_id": rid,
        "batch": batch,
        "count": len(entries),
        "delivery": state.get("delivery", "local"),
        "tokens_saved": total_vision_saved,
        "message": messages.desktop_message(
            rid, batch, deliverable_kind=deliv_kind, version=current_version
        ),
        "markdown": messages.desktop_markdown(
            rid, batch, rich_entries, deliverable_kind=deliv_kind, version=current_version
        ),
    }
    if len(staged.comments) == 1:
        out["comment_id"] = staged.comments[0]["id"]
    if state.get("delivery_error"):
        out["delivery_error"] = state["delivery_error"]
    return out


def _prepare_batch(rid, data, entries, tid):
    crop_dir = artifacts.folder(rid,"crops")
    rich_entries: list[dict] = []
    total_vision_saved = 0
    active_project=evidence.active_project(data,entries,tid)
    if active_project and all(
        not e.get("minimal") and not e.get("masks") for e in entries
    ):
        with db(True) as con:
            review = get(con, rid)
            review["project"] = str(Path(active_project).expanduser().resolve())
            save(con, review)

    for idx, entry in enumerate(entries, 1):
        proj_dir=evidence.entry_project(entry,active_project,tid,data.get("manual_only"))
        fields=evidence.context(entry,proj_dir)
        meta={**fields,"text":(entry.get("text") or "").strip()}
        if entry.get("video_path"):
            rec = _attach_recording(rid, entry)
            if rec:
                meta["text"]=rec.get("note") or meta["text"]
                meta["video_file_path"] = rec.get("path")
                meta["keyframe_paths"] = rec.get("keyframe_paths") or []
            rich_entries.append(meta)
            continue
        text = meta["text"]
        if not 0 < len(text) <= 4000:
            raise ValueError("请填写 1 至 4000 字批注")
        raw = privacy.mask_image(
            media.read_queue_image(entry) if entry.get("stored_image") else base64.b64decode(entry["png"], validate=True), entry.get("masks")
        )
        png_bytes, opt_info = vision_opt.optimize_image_for_ai(
            raw, orig_size=entry.get("orig_size")
        )
        total_vision_saved += int(opt_info.get("tokens_saved") or 0)
        crop_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        crop_file = crop_dir / f"crop-{idx}.png"
        artifacts.write(crop_file,png_bytes)

        raw_before_file = None
        if entry.get("stored_baseline") or entry.get("safe_baseline_png"):
            # The native client exports a second image with masks only. Apply
            # masks here too, before resampling or writing anything to disk.
            clean = privacy.mask_image(media.read_queue_image(entry,baseline=True) if entry.get("stored_baseline") else base64.b64decode(entry["safe_baseline_png"], validate=True), entry.get("masks"))
            with Image.open(io.BytesIO(clean)) as baseline, Image.open(io.BytesIO(raw)) as marked:
                if baseline.format != "PNG" or baseline.size != marked.size:
                    raise ValueError("验收底图与批注图尺寸不一致，请重新框选")
            raw_opt, _ = vision_opt.optimize_image_for_ai(clean, orig_size=entry.get("orig_size"))
            raw_before_file = crop_dir / f"baseline-{idx}.png"
            artifacts.write(raw_before_file, raw_opt)
        elif isinstance(entry.get("raw_png"), str) and entry["raw_png"]:
            with suppress(ValueError, OSError):
                raw_before_bytes = base64.b64decode(entry["raw_png"], validate=True)
                raw_opt, _ = vision_opt.optimize_image_for_ai(
                    raw_before_bytes, orig_size=entry.get("orig_size")
                )
                raw_before_file = crop_dir / f"raw-{idx}.png"
                artifacts.write(raw_before_file,raw_opt)

        item={**fields, "baseline_safe": True,"orig_size":opt_info["orig_size"]}
        if entry.get("masks"):
            item["masks"]=entry["masks"]
        if type(entry.get("window_id")) is int and entry["window_id"]>0:
            item["window_id"]=entry["window_id"]
        item["crop_path"] = str(crop_file)
        if raw_before_file:
            item["raw_before_path"] = str(raw_before_file)
        item["vision_opt"] = {
            "mode": opt_info["mode"],
            "ai_size": opt_info["ai_size"],
            "tokens_saved": opt_info["tokens_saved"],
        }
        item.update(type="desktop", box=[0, 0, 1, 1])
        live.annotate(rid, item, text, png_bytes)
        meta["crop_path"]=str(crop_file)
        rich_entries.append(meta)

    vision_opt.record_token_savings(vision_saved=total_vision_saved)
    state = submit_review(rid, Submission(version=1, notify=bool(tid)))
    batch = state.get("batch") or state.get("completed") or state.get("receipt")
    out = {
        "id": rid,
        "batch": batch,
        "count": len(entries),
        "delivery": state.get("delivery", "local"),
        "tokens_saved": total_vision_saved,
        "message": messages.desktop_message(rid, batch),
        "markdown": messages.desktop_markdown(rid, batch, rich_entries),
    }
    if state.get("delivery_error"):
        out["delivery_error"] = state["delivery_error"]
    return out


def _render_app_icon(size: int) -> Image.Image:
    """Draw a crisp macOS squircle app icon matching the AgentReview brand."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    pad = int(size * 0.08)
    box = (pad, pad, size - pad, size - pad)
    radius = int((size - 2 * pad) * 0.225)

    draw.rounded_rectangle(box, radius=radius, fill=(20, 24, 38, 255))
    inset = max(1, size // 128)
    inner = (pad + inset, pad + inset, size - pad - inset, size - pad - inset)
    draw.rounded_rectangle(
        inner,
        radius=max(2, radius - 1),
        outline=(99, 130, 246, 70),
        width=max(1, size // 64),
    )

    d_l = int(size * 0.27)
    d_t = int(size * 0.22)
    d_r = int(size * 0.71)
    d_b = int(size * 0.78)
    draw.rounded_rectangle(
        (d_l, d_t, d_r, d_b),
        radius=max(3, int(size * 0.065)),
        fill=(255, 255, 255, 250),
    )

    lw = max(2, int(size * 0.042))
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.33), int(size * 0.62), int(size * 0.33) + lw),
        radius=lw // 2,
        fill=(24, 24, 27, 220),
    )
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.43), int(size * 0.56), int(size * 0.43) + lw),
        radius=lw // 2,
        fill=(148, 163, 184, 210),
    )
    bar_y = int(size * 0.69)
    bars = [
        (0.35, 0.56, (203, 213, 225, 255)),
        (0.45, 0.51, (37, 99, 235, 255)),
        (0.55, 0.59, (203, 213, 225, 255)),
    ]
    bw = max(2, int(size * 0.072))
    for bx_f, bt_f, col in bars:
        bx = int(size * bx_f)
        bt = int(size * bt_f)
        draw.rounded_rectangle(
            (bx, bt, bx + bw, bar_y), radius=max(1, bw // 4), fill=col
        )

    cx = int(size * 0.69)
    cy = int(size * 0.69)
    cr = int(size * 0.145)
    draw.ellipse(
        (cx - cr, cy - cr, cx + cr, cy + cr),
        fill=(37, 99, 235, 255),
        outline=(20, 24, 38, 255),
        width=max(2, size // 36),
    )
    ir = max(2, int(cr * 0.38))
    draw.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=(255, 255, 255, 255))
    return im


def _build_icns(dest_icns: Path):
    """Build macOS AppIcon.icns using iconutil."""
    dest_icns.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for s in (16, 32, 64, 128, 256, 512):
            _render_app_icon(s).save(iconset / f"icon_{s}x{s}.png", "PNG")
            _render_app_icon(s * 2).save(iconset / f"icon_{s}x{s}@2x.png", "PNG")
        subprocess.run(
            ["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(dest_icns)],
            check=True,
        )


def default_app_bundle() -> Path:
    from .standalone import app_path

    if app := app_path():
        return app
    apps = Path("/Applications")
    if apps.is_dir() and os.access(apps, os.W_OK):
        return apps / "AgentReview.app"
    user_apps = Path.home() / "Applications"
    user_apps.mkdir(parents=True, exist_ok=True)
    return user_apps / "AgentReview.app"


LOCAL_SIGNING_CERT = "AgentReview Local Signer"


def has_stable_signing() -> bool:
    """Return True if the installed macOS app bundle uses a certificate-backed signature."""
    if sys.platform != "darwin":
        return False
    bundle = default_app_bundle()
    return bool(_signing_requirement(bundle))


def _standalone_installed(bundle: Path) -> bool:
    with suppress(OSError, ValueError, plistlib.InvalidFileException):
        meta = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
        return isinstance(meta, dict) and meta.get("ARStandalone") is True
    return False


def _signing_requirement(bundle):
    if not bundle.is_dir():
        return ""
    dr = subprocess.run(
        ["/usr/bin/codesign", "-d", "-r", "-", str(bundle)],
        capture_output=True, text=True, check=False, timeout=5,
    )
    output = (dr.stdout or "") + (dr.stderr or "")
    for line in output.splitlines():
        if "designated => " in line:
            rule = line.partition("designated => ")[2].strip()
            if "certificate leaf" in rule or "anchor apple" in rule:
                return rule
    return ""


def _resolve_codesign_identity(*, portable: bool = False) -> str:
    """Choose the most stable available macOS code-signing identity."""
    explicit = os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip()
    if explicit:
        return explicit
    try:
        out = subprocess.check_output(
            ["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "-"
    import re

    names = re.findall(r'"([^"]+)"', out)
    if portable:
        for name in names:
            if name.startswith("Developer ID Application:"):
                return name
        return "-"
    if LOCAL_SIGNING_CERT in names:
        return LOCAL_SIGNING_CERT
    for prefix in ("Developer ID Application:", "Apple Development:"):
        for name in names:
            if name.startswith(prefix):
                return name
    return "-"


def _finish_local_signing(*, existing: bool) -> dict:
    binary = build(force=True)
    if not has_stable_signing():
        raise RuntimeError(
            "应用仍为临时签名。请检查钥匙串授权并重试，完成前请勿重新授权系统权限。"
        )
    return {
        "ok": True,
        "identity": LOCAL_SIGNING_CERT,
        "already_configured": existing,
        "app": str(binary.parents[2]),
        "next": "先重启 AgentReview，再按需授权。若系统开关已打开但仍未生效，请在通用设置中修复对应权限。",
    }


def setup_local_signing() -> dict:
    """Create a persistent self-signed code-signing cert in login Keychain so TCC survives rebuilds."""
    if sys.platform != "darwin":
        raise ValueError("本地签名证书仅支持 macOS")
    from .standalone import app_path

    if app_path() or _standalone_installed(default_app_bundle()):
        raise ValueError("独立版不能原地重签名。请安装已签名的独立版，保留现有应用和数据。")
    if _resolve_codesign_identity(portable=False) == LOCAL_SIGNING_CERT:
        return _finish_local_signing(existing=True)
    keychain = str(Path.home() / "Library/Keychains/login.keychain-db")
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        cnf = td / "cert.cnf"
        key = td / "key.pem"
        cert = td / "cert.pem"
        p12 = td / "identity.p12"
        cnf.write_text(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = ext\n"
            "prompt = no\n"
            "[dn]\n"
            f"CN = {LOCAL_SIGNING_CERT}\n"
            "[ext]\n"
            "basicConstraints = CA:FALSE\n"
            "keyUsage = critical, digitalSignature\n"
            "extendedKeyUsage = critical, codeSigning\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "3650",
                "-config",
                str(cnf),
            ],
            check=True,
            capture_output=True,
        )
        p12_pass = "agentreview-local-cert"
        exp = subprocess.run(
            [
                "openssl",
                "pkcs12",
                "-export",
                "-legacy",
                "-out",
                str(p12),
                "-inkey",
                str(key),
                "-in",
                str(cert),
                "-passout",
                f"pass:{p12_pass}",
            ],
            capture_output=True,
            check=False,
        )
        if exp.returncode != 0:
            subprocess.run(
                [
                    "openssl",
                    "pkcs12",
                    "-export",
                    "-out",
                    str(p12),
                    "-inkey",
                    str(key),
                    "-in",
                    str(cert),
                    "-passout",
                    f"pass:{p12_pass}",
                ],
                check=True,
                capture_output=True,
            )
        subprocess.run(
            [
                "/usr/bin/security",
                "import",
                str(p12),
                "-k",
                keychain,
                "-P",
                p12_pass,
                "-T",
                "/usr/bin/codesign",
            ],
            check=True,
            capture_output=True,
        )
        # Prompts Touch ID / login password once to trust this cert for Code Signing.
        subprocess.run(
            [
                "/usr/bin/security",
                "add-trusted-cert",
                "-r",
                "trustRoot",
                "-p",
                "codeSign",
                "-k",
                keychain,
                str(cert),
            ],
            check=True,
        )
    if _resolve_codesign_identity(portable=False) != LOCAL_SIGNING_CERT:
        raise RuntimeError(
            "证书已导入但尚未生效，请在「钥匙串访问」中将 AgentReview Local Signer 设为代码签名始终信任"
        )
    return _finish_local_signing(existing=False)


def _ensure_clang():
    """Verify Xcode Command Line Tools are installed before invoking clang."""
    res = subprocess.run(
        ["/usr/bin/xcode-select", "-p"],
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or not Path("/usr/bin/clang").is_file():
        raise RuntimeError(
            "首次编译 Mac 客户端需要 Xcode Command Line Tools，请先在终端运行："
            "xcode-select --install（安装完成后重试 agentreview desktop）"
        )


def _native_digest(universal: bool) -> str:
    # Stable across checkouts, package reinstalls and backend-only updates.
    h = hashlib.sha256(b"agentreview-native-v3-O2")
    h.update(b"universal" if universal else os.uname().machine.encode())
    for name in ("Desktop.m", "Client.h", "Client.inc", "Practice.h", "Regions.h", "Recording.inc", "Verification.inc", "Queue.inc", "Evidence.inc", "LiveCapture.inc", "LiveSelection.inc", "VisualRegions.h"):
        h.update(Path(__file__).with_name(name).read_bytes())
    brands_dir = Path(__file__).with_name("brands")
    if brands_dir.is_dir():
        for png in sorted(brands_dir.glob("*.png")):
            h.update(png.name.encode("utf-8"))
            h.update(png.read_bytes())
    return h.hexdigest()


def _publish_bundle(staged: Path, bundle: Path):
    """Swap only a verified build. Keep the last good app until replacement succeeds."""
    old = staged.parent / "previous.app"
    if bundle.exists():
        bundle.rename(old)
    try:
        staged.rename(bundle)
    except OSError:
        if old.exists():
            old.rename(bundle)
        raise


def _verify_replacement(staged: Path, requirement: str) -> None:
    check = ["/usr/bin/codesign", "--verify", "--deep", "--strict"]
    if requirement:
        check.append("-R=" + requirement)
    result = subprocess.run([*check, str(staged)], capture_output=True, timeout=25,check=False)
    if result.returncode:
        raise RuntimeError("签名验证失败或与原应用身份不一致。已保留原应用，请检查钥匙串和签名证书")


def install_portable(source: Path) -> Path:
    """Accept only a Gatekeeper-approved build matching the installed backend."""
    from .install import _owned_app

    if sys.platform != "darwin" or not _owned_app(source):
        raise ValueError("安装包内不是 AgentReview 应用")
    bundle = default_app_bundle()
    if bundle.is_symlink() or (bundle.exists() and not _owned_app(bundle)):
        raise ValueError("应用位置已被其他文件占用")
    meta = plistlib.loads((source / "Contents/Info.plist").read_bytes())
    if ("ARPythonPath" in meta or meta.get("ARNativeDigest") != _native_digest(True)
            or meta.get("CFBundleShortVersionString") != updater.current_version()):
        raise ValueError("安装包与当前版本不匹配，已保留原应用")
    rule = _signing_requirement(bundle)
    bundle.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".agentreview-stage-", dir=bundle.parent))
    try:
        staged = stage / "AgentReview.app"
        subprocess.run(["/usr/bin/ditto", str(source), str(staged)], check=True, timeout=45)
        _verify_replacement(staged, rule)
        subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(staged)],
                       check=True, timeout=45)
        _publish_bundle(staged, bundle)
    finally:
        if bundle.exists() or not (stage / "previous.app").exists():
            shutil.rmtree(stage, ignore_errors=True)
    return bundle


def build(
    app_dir: Path | None = None,
    *,
    force: bool = False,
    portable: bool = False,
    universal: bool = False,
    standalone: bool = False,
):
    if sys.platform != "darwin":
        raise ValueError("桌面原型仅支持 macOS")
    if standalone and not portable:
        raise ValueError("独立版只支持可移动的应用包")
    bundle = app_dir or default_app_bundle()
    app = bundle / "Contents"
    binary = app / "MacOS/AgentReview"
    from .standalone import app_path

    running = app_path()
    if running and bundle.resolve() == running.resolve():
        # `desktop` launched via the bundled CLI must never recompile or
        # strip the backend from the app it is running inside.
        if force or not binary.is_file():
            raise ValueError("请重新下载并替换独立版，无法原地重新编译")
        _verify_replacement(bundle, "")
        return binary
    if bundle.is_symlink():
        raise ValueError("应用目录为符号链接，已保留原应用")
    digest = _native_digest(universal)
    if bundle.exists():
        from .install import _owned_app
        if not _owned_app(bundle):
            raise ValueError("目标目录并非 AgentReview，已保留原文件")
        meta = plistlib.loads((app / "Info.plist").read_bytes())
        native_match = meta.get("ARNativeDigest") == digest
        if not force and binary.is_file() and (app / "Resources/AppIcon.icns").is_file():
            # A portable release may be a Universal2 build on a Mac without clang.
            if not meta.get("ARPythonPath") and not portable:
                native_match = meta.get("ARNativeDigest") == _native_digest(True)
            elif meta.get("ARPythonPath") != (None if portable else sys.executable):
                native_match = False
            if standalone and not meta.get("ARStandalone"):
                native_match = False
            if native_match:
                _verify_replacement(bundle, "")
                return binary
        if meta.get("ARStandalone") and not standalone:
            raise ValueError(
                "已保留自带运行环境的独立版。请直接打开 AgentReview.app，"
                "或使用 --cli-only 安装命令行工具。更新独立版请替换完整应用。"
            )
    requirement = _signing_requirement(bundle)
    bundle.parent.mkdir(parents=True, exist_ok=True)
    # Stage on the destination volume so publishing cannot turn into a partial copy.
    stage = Path(tempfile.mkdtemp(prefix=".agentreview-build-", dir=bundle.parent))
    try:
        staged = stage / "AgentReview.app"
        _compile_bundle(staged, digest, portable=portable, universal=universal, standalone=standalone)
        _verify_replacement(staged,requirement)
        _publish_bundle(staged, bundle)
    finally:
        # If even restoring the previous app failed, keep its recovery copy.
        if bundle.exists() or not (stage / "previous.app").exists():
            shutil.rmtree(stage,ignore_errors=True)
    if not app_dir:
        lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        if Path(lsreg).is_file():
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run([lsreg, "-f", str(bundle)], check=False, capture_output=True,timeout=10)
    return binary


def _compile_bundle(bundle, digest, *, portable, universal, standalone=False):
    app = bundle / "Contents"
    binary = app / "MacOS/AgentReview"
    icns = app / "Resources/AppIcon.icns"
    src = Path(__file__).with_name("Desktop.m")
    binary.parent.mkdir(parents=True, exist_ok=True)
    _ensure_clang()
    _build_icns(icns)
    brands_src = Path(__file__).with_name("brands")
    if brands_src.is_dir():
        brands_dst = app / "Resources/brands"
        brands_dst.mkdir(parents=True, exist_ok=True)
        for png in brands_src.glob("*.png"):
            shutil.copy2(png, brands_dst / png.name)
    plist_data = {
        "ARNativeDigest": digest,
        "CFBundleExecutable": "AgentReview",
        "CFBundleIdentifier": "local.agentreview.desktop",
        "CFBundleName": "AgentReview",
        "CFBundleDisplayName": "AgentReview",
        "CFBundleShortVersionString": updater.current_version(),
        "CFBundleVersion": "16",
        "CFBundlePackageType": "APPL",
        "CFBundleIconFile": "AppIcon",
        "CFBundleURLTypes": [{
            "CFBundleURLName": "AgentReview review resume",
            "CFBundleURLSchemes": ["agentreview"],
        }],
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    }
    if standalone:
        plist_data["ARStandalone"] = True
        plist_data["LSMinimumSystemVersion"] = "13.0"
    if not portable:
        plist_data["ARPythonPath"] = sys.executable
    (app / "Info.plist").write_bytes(plistlib.dumps(plist_data))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "AgentReview"
        cmd = ["/usr/bin/clang", "-DAR_PACKAGED=1"]
        if standalone:
            cmd.append("-mmacosx-version-min=13.0")
        if universal:
            cmd.extend(["-arch", "arm64", "-arch", "x86_64"])
        cmd.extend(
            [
                "-O2",
                "-fobjc-arc",
                "-Wno-deprecated-declarations",
                "-framework",
                "Cocoa",
                "-framework",
                "Security",
                "-framework",
                "Carbon",
                "-framework",
                "AVFoundation",
                "-framework",
                "AVKit",
                "-framework",
                "CoreMedia",
                "-framework",
                "Vision",
                "-framework",
                "ServiceManagement",
                "-framework",
                "QuartzCore",
                "-framework",
                "ImageIO",
                "-weak_framework",
                "ScreenCaptureKit",
                str(src),
                "-o",
                str(out),
            ]
        )
        subprocess.run(cmd, check=True)
        shutil.copy2(out, binary)
        binary.chmod(0o755)
    identity = _resolve_codesign_identity(portable=portable)
    if standalone:
        from .bundle_build import embed

        embed(bundle, universal=universal, identity=identity, version=plist_data["CFBundleShortVersionString"])
    sign_cmd = ["/usr/bin/codesign", "--force"]
    if identity.startswith("Developer ID Application:"):
        sign_cmd.extend(["--options", "runtime", "--timestamp"])
    sign_cmd.extend(["-s", identity, str(bundle)])
    for cstemp in (app / "MacOS").glob("*.cstemp"):
        cstemp.unlink(missing_ok=True)
    sign_ok = False
    try:
        signed = subprocess.run(sign_cmd, check=False, timeout=25)
        sign_ok = signed.returncode == 0
        if not sign_ok and (
            standalone or os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip() or identity == "-"
        ):
            signed.check_returncode()
    except subprocess.TimeoutExpired:
        if standalone or os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip() or identity == "-":
            raise
    if not sign_ok:
        for cstemp in (app / "MacOS").glob("*.cstemp"):
            cstemp.unlink(missing_ok=True)
        shutil.rmtree(app / "_CodeSignature", ignore_errors=True)
        subprocess.run(
            ["/usr/bin/codesign", "--force", "-s", "-", str(bundle)],
            check=True,
            timeout=20,
        )


def build_dmg(output: Path | None = None, *, universal: bool = True) -> dict:
    """Package a portable AgentReview.app into a standard macOS drag-to-Applications DMG."""
    if sys.platform != "darwin":
        raise ValueError("DMG 打包仅支持 macOS")
    profile = os.getenv("AGENTREVIEW_NOTARY_PROFILE")
    if profile and not _resolve_codesign_identity(portable=True).startswith("Developer ID Application:"):
        raise ValueError("公证需要 Developer ID Application 证书，已保留之前的安装包")
    out_path = (
        Path(output).expanduser().resolve()
        if output
        else (Path.cwd() / "dist/AgentReview-macOS.dmg").resolve()
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agentreview-dmg-", dir=out_path.parent) as tmp:
        packaged = Path(tmp) / "AgentReview-macOS.dmg"
        stage = Path(tmp) / "stage"
        stage.mkdir()
        app_bundle = stage / "AgentReview.app"
        build(app_dir=app_bundle, force=True, portable=True, universal=universal, standalone=True)
        (stage / "Applications").symlink_to("/Applications")

        rw_dmg = Path(tmp) / "AgentReview-rw.dmg"
        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                "AgentReview",
                "-srcfolder",
                str(stage),
                "-ov",
                "-format",
                "UDRW",
                str(rw_dmg),
            ],
            check=True,
            capture_output=True,
            timeout=600,
        )

        mount_dir = Path(tmp) / "mnt"
        mount_dir.mkdir()
        attached = False
        try:
            subprocess.run(
                [
                    "/usr/bin/hdiutil",
                    "attach",
                    "-readwrite",
                    "-noverify",
                    "-noautoopen",
                    "-nobrowse",
                    "-mountpoint",
                    str(mount_dir),
                    str(rw_dmg),
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            attached = True
            icns_src = app_bundle / "Contents/Resources/AppIcon.icns"
            if icns_src.exists():
                shutil.copy2(icns_src, mount_dir / ".VolumeIcon.icns")
                subprocess.run(
                    [
                        "/usr/bin/SetFile",
                        "-c",
                        "icnC",
                        str(mount_dir / ".VolumeIcon.icns"),
                    ],
                    check=False,
                    capture_output=True,
                )
                subprocess.run(
                    ["/usr/bin/SetFile", "-a", "C", str(mount_dir)],
                    check=False,
                    capture_output=True,
                )
        finally:
            if attached:
                subprocess.run(
                    ["/usr/bin/hdiutil", "detach", str(mount_dir), "-quiet"],
                    check=False,
                    capture_output=True,
                )

        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "convert",
                str(rw_dmg),
                "-format",
                "UDZO",
                "-imagekey",
                "zlib-level=9",
                "-o",
                str(packaged),
            ],
            check=True,
            capture_output=True,
            timeout=600,
        )
        identity = _resolve_codesign_identity(portable=True)
        if identity.startswith("Developer ID Application:"):
            subprocess.run(["/usr/bin/codesign", "--force", "--timestamp", "-s", identity, str(packaged)],
                           check=True, timeout=25)
        if profile:
            submission = subprocess.run(
                ["xcrun", "notarytool", "submit", str(packaged), "--keychain-profile", profile,
                 "--wait", "--output-format", "json"], text=True, capture_output=True, check=True, timeout=1800,
            )
            reply = json.loads(submission.stdout)
            if reply.get("status") != "Accepted":
                raise RuntimeError(f"Apple 未接受本次公证，请检查提交记录 {reply.get('id', '')}")
            for action in ("staple", "validate"):
                subprocess.run(["xcrun", "stapler", action, str(packaged)], check=True, timeout=90)
        subprocess.run(["/usr/bin/hdiutil", "verify", str(packaged)], check=True, capture_output=True, timeout=180)
        os.replace(packaged, out_path)
    return {
        "dmg": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "app_bundle": "AgentReview.app",
        "portable": True,
        "standalone": True,
        "notarized": bool(profile),
        "universal": universal,
    }


def _lock_path() -> Path:
    env_home = os.getenv("AGENTREVIEW_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve() / "desktop.lock"
    return Path.home() / "Library/Application Support/AgentReview/desktop.lock"


def _lock_held() -> bool:
    import fcntl

    lock_path = _lock_path()
    if not lock_path.exists():
        return False
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def check_bundle(bundle):
    """LaunchServices attributes the check to the app instead of a parent IDE."""
    with tempfile.TemporaryDirectory() as td:
        output = Path(td) / "check.json"
        cmd = ["/usr/bin/open", "-W", "-n", "-g", str(bundle)]
        for name in ("AGENTREVIEW_HOME", "AGENTREVIEW_CONFIG_HOME", "AGENTREVIEW_PORT"):
            if os.getenv(name):
                cmd.extend(["--env", f"{name}={os.environ[name]}"])
        subprocess.run([*cmd, "--args", "--check-out", str(output)],
                       capture_output=True, timeout=45, check=True)
        return json.loads(output.read_text(encoding="utf-8"))


def launch(local=False, check=False):
    if not check and _lock_held():
        raise ValueError(
            "桌面批注已运行。请从菜单栏选择「打开 AgentReview…」切换会话。"
        )
    bundle = build().parents[2]
    if check:
        return check_bundle(bundle)
    env = dict(os.environ)
    from .standalone import app_path

    if app_path():
        env.pop("AR_PYTHON", None)
    else:
        env["AR_PYTHON"] = sys.executable
    for key in ("AR_FIRST_RUN", "AR_MANUAL_ONLY"):
        env.pop(key, None)
    if local:
        env.pop("T3CODE_THREAD_ID", None)
    tid = agents.resolve(local)
    agents.check(tid)
    env["AR_TARGET"] = tid or ""
    env["AR_LABEL"] = agents.desktop_label(tid)
    if local:
        env["AR_MANUAL_ONLY"] = "1"
    elif not (agents.home() / "agent.json").exists():
        env["AR_FIRST_RUN"] = "1"
    ensure_server()
    with tempfile.TemporaryDirectory() as tmp:
        ready = Path(tmp) / "ready"
        # Launch via LaunchServices (`open`) so macOS TCC attributes Screen Recording
        # and Accessibility permissions to AgentReview.app itself, not the parent terminal/T3.
        cmd = ["/usr/bin/open", "-n", "-g", str(bundle)]
        for k in (
            "AR_PYTHON",
            "AR_TARGET",
            "AR_LABEL",
            "AR_FIRST_RUN",
            "AR_SHOW_CLIENT",
            "AR_MANUAL_ONLY",
            "AGENTREVIEW_HOME",
            "AGENTREVIEW_CONFIG_HOME",
            "AGENTREVIEW_PORT",
            "T3CODE_THREAD_ID",
        ):
            if k in env:
                cmd.extend(["--env", f"{k}={env[k]}"])
        cmd.extend(["--args", str(ready)])
        subprocess.run(cmd, check=True)
        for _ in range(100):
            if ready.exists():
                raw = ready.read_text(encoding="utf-8").strip()
                pid = int(raw) if raw.isdigit() else 0
                return {
                    "pid": pid,
                    "app": str(bundle),
                    "agent": agents.desktop_label(tid),
                    "linked": bool(tid),
                    "shortcut": "⌥⇧A",
                }
            time.sleep(0.05)
        if _lock_held():
            raise ValueError(
                "桌面批注已运行。请从菜单栏选择「打开 AgentReview…」切换会话。"
            )
        raise ValueError("桌面批注启动失败，检查是否已运行或 ⌥⇧A 被占用")


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        if data.get("runtime_check"):
            from .standalone import app_path

            print(json.dumps({"embedded": bool(app_path()), "version": updater.current_version()}))
        elif data.get("client"):
            from .client import request

            print(json.dumps(request(data)))
        elif data.get("bootstrap"):
            ensure_server()
            maybe_auto_prune()
            tid = None
            try:
                tid = agents.resolve()
            except ValueError:
                tid = None
            print(
                json.dumps(
                    {
                        "target": tid or "",
                        "label": agents.desktop_label(tid),
                        "first_run": not (agents.home() / "agent.json").exists(),
                        "active_review": deliverable.get_active_review(),
                    }
                )
            )
        else:
            ensure_server()
            maybe_auto_prune()
            print(
                json.dumps(
                    send(
                        data, data.get("target", os.getenv("T3CODE_THREAD_ID")) or None
                    )
                )
            )
    except Exception as exc:  # noqa: BLE001 - return an error to the native dialog
        print(json.dumps({"error": str(exc)[:300]}))

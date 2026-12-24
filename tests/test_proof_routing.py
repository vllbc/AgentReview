"""Each note has its own target, even when they started on the same page."""

import json
import uuid
from pathlib import Path

import pytest
from test_unified_review import _make_png

from agentreview import client, desktop, live, server, verify


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("AGENTREVIEW_NO_NATIVE_OPEN", "1")


def document(before, after, quotes, *, kind="exact"):
    rid = uuid.uuid4().hex
    comments = []
    for quote in quotes:
        match = {
            "page": 1,
            "match_kind": kind,
            "candidate_pages": [1],
            "matched_elements": [{"text": quote, "page": 1}] if quote else [],
        }
        comments.append(
            {
                "id": uuid.uuid4().hex,
                "status": "review",
                "version": 1,
                "page": 1,
                "box": [0, 0, 1, 1],
                "text": "rewrite",
                "desktop_capture": {"document_match": match},
            }
        )
    state = {
        "id": rid,
        "version": 2,
        "name": "report.pdf",
        "status": "review",
        "versions": [
            {"pages": len(before), "name": "report.pdf"},
            {"pages": len(after), "name": "report.pdf"},
        ],
        "comments": comments,
        "pending_verify": True,
        "completed_at": 123,
        "deliverable": {"kind": "file"},
    }
    with server.db(True) as con:
        for v, pages in enumerate([before, after], 1):
            for p, words in enumerate(pages, 1):
                elems = [{"kind": "pdf_text", "text": t} for t in words]
                con.execute(
                    "INSERT INTO structures VALUES(?,?,?,?)",
                    (rid, v, p, json.dumps(elems)),
                )
                con.execute(
                    "INSERT INTO images VALUES(?,?,?,?)",
                    (rid, v, p, _make_png(color=(p * 50, 50, 150))),
                )
        verify.auto_verify_document_revision(con, state)
        server.save(con, state)
    return verify.verification_list(rid)


def test_two_paragraphs_on_one_page_can_move_independently():
    stay = "North American industry revenue comparison for twenty metropolitan markets"
    move = "服务中心季度留存变化趋势"
    other = "Annual cash balances across new markets"
    review = document([[stay, move], [other]], [[stay], [move, other]], [stay, move])
    first, second = review["items"]
    assert first["auto_report"]["after_page"] == 1
    assert second["auto_report"]["after_page"] == 2
    assert (
        not second["needs_review"] and second["auto_report"]["page_match"] == "content"
    )
    assert Path(second["auto_report"]["after_path"]).read_bytes() == _make_png(
        color=(100, 50, 150)
    )


def test_duplicate_or_deleted_quote_needs_a_human_even_with_a_strong_whole_page():
    common = "Operations manual for new branches"
    quote = "Regional exceptions and exclusions"
    stay = "Material retained in the previous chapter about reducing monthly costs"
    for after in ([[common, stay, quote], [common, quote]], [[common, stay], [common]]):
        review = document([[common, stay, quote], [common]], after, [quote])
        item = review["items"][0]
        report = item["auto_report"]
        assert item["needs_review"] and report["page_match"] == "candidate"
        assert report["requires_page_check"] and "核对" in report["summary"]
        if quote in after[0]:
            assert set(report["candidate_pages"]) == {1, 2}
        corrected = verify.select_document_page(
            review["id"], item["comment_id"], report["report_id"], 2
        )
        assert (
            corrected["page_match"] == "manual" and not corrected["requires_page_check"]
        )
        assert not verify.verification_list(review["id"])["items"][0]["needs_review"]
        with pytest.raises(ValueError):
            verify.accept_batch(review["id"], review["revision"], [item["comment_id"]])


def test_weak_origin_is_never_auto_selected_and_hidden_page_is_not_disclosed():
    text = "The same outline was found"
    review = document([[text]], [[text]], [text], kind="inferred")
    row = review["items"][0]
    assert row["needs_review"] and row["auto_report"]["page_match"] == "candidate"
    with server.db(True) as con:
        s = server.get(con, review["id"])
        c = s["comments"][0]
        c["desktop_capture"] = {"minimal": True}
        c.pop("verification")
        server.save(con, s)
    note = server.feedback(review["id"])["comments"][0]
    assert "original_page" not in note and "page" not in note
    assert verify.pending_verification(review_id=review["id"])["page"] == 0


def test_recording_only_can_be_inspected_and_approved(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.shutil, "which", lambda _: None)
    path = tmp_path / "test.mov"
    path.write_bytes(b"test recording")
    sent = desktop.send(
        {"items": [{"video_path": str(path), "text": "check scrolling"}]}, None
    )
    live.complete(sent["id"], sent["batch"], "desktop")
    pending = verify.pending_verification(review_id=sent["id"])
    assert pending and pending["count"] == 1
    listing = client.request({"client": "verify_list", "id": sent["id"]})
    row = listing["items"][0]
    assert row["recording"] and row["needs_review"] and row["manual_only"]
    assert Path(row["video_path"]).read_bytes() == path.read_bytes()
    ok = verify.accept_batch(sent["id"], listing["revision"], [row["comment_id"]])
    assert not ok["remaining"] and ok["status"] == "approved"
    assert verify.pending_verification(review_id=sent["id"]) is None


def test_short_labels_follow_the_selected_text_and_never_the_surrounding_page():
    static = "The old section still has most of its original and distinctive body text"
    for target in ("审核结果", "Revenue"):
        before = [[static, target], ["Next chapter"]]
        moved = document(before, [[static], [target, "Next chapter"]], [target])
        item = moved["items"][0]
        assert item["auto_report"]["after_page"] == 2
        assert (
            item["auto_report"]["page_match"] == "content" and not item["needs_review"]
        )
        for changed in (
            [[static], ["Next chapter"]],
            [[static, target], [target, "Next chapter"]],
        ):
            pending = document(before, changed, [target])["items"][0]
            assert (
                pending["needs_review"]
                and pending["auto_report"]["page_match"] == "candidate"
            )

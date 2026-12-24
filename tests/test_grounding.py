"""Evidence should become less certain when the same text or image occurs twice."""

import io
import json
import zipfile

import pytest
from PIL import Image, ImageDraw
from test_unified_review import _make_minimal_docx

from agentreview import evidence, messages, server, structure


def page(*strings):
    return [
        {"text": s, "kind": "pdf_text", "block_index": i} for i, s in enumerate(strings)
    ]


def test_common_headers_cannot_vote_multiple_times_for_one_page():
    header = "Operations • confidential"
    pages = {
        1: page(*([header] * 14)),
        2: page(header, "西区用户留存分析"),
        3: page(header),
    }
    repeated = structure.match_ocr_to_document(pages, header)
    assert repeated["match_kind"] == "inferred" and set(
        repeated["candidate_pages"]
    ) == set(pages)
    assert not any(x["match_kind"] == "exact" for x in repeated["matched_elements"])
    hit = structure.match_ocr_to_document(pages, header + "\n西区用户留存分析")
    assert (hit["page"], hit["match_kind"]) == (2, "exact")
    assert hit["matched_elements"][0]["text"] == "西区用户留存分析"
    same = structure.match_ocr_to_document(
        {1: page("Same caption", "Same caption")}, "Same caption"
    )
    assert same["match_kind"] == "inferred" and len(same["matched_elements"]) == 2


def test_ocr_nfkc_joined_lines_short_cjk_and_missing_matches():
    pages = {
        1: page("ACME notes", "退款"),
        2: page("Ｏｆﬁｃｅ ２６", "复购"),
        3: page("Northwind", "renewals"),
    }
    assert structure.match_ocr_to_document(pages, "Office 26")["page"] == 2
    match = structure.match_ocr_to_document(pages, "Northwind renewals")
    assert match["match_kind"] == "exact" and len(match["matched_elements"]) == 2
    short = structure.match_ocr_to_document(pages, "复购")
    assert short["page"] == 2 and short["match_kind"] == "inferred"
    for text in ("all unrelated", "9", "", "   ", "—"):
        assert not structure.match_ocr_to_document(pages, text)


def test_unrendered_word_keeps_the_paragraph_and_never_invents_page_one():
    doc = _make_minimal_docx(["目标", "第二项关键计算结果"])
    hit = structure.match_ocr_to_document(
        structure.extract_document_structure_light("test.docx", doc),
        "第二项关键计算结果",
    )
    assert hit["matched_elements"][0]["paragraph_index"] == 2
    assert hit["page"] is None and not hit["candidate_pages"]
    md = messages.desktop_markdown(
        "r", "b", [{"document_match": hit, "text": "change"}]
    )
    assert "para#2" in md and "第 1 页" not in md


def test_table_cell_identity_and_count_are_preserved():
    data = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Revenue</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>82,420.50</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", data)
    hit = structure.match_ocr_to_document(
        structure.extract_document_structure_light("t.docx", buf.getvalue()),
        "82,420.50",
    )
    cell = hit["matched_elements"][0]
    assert (cell["table_index"], cell["table_row"], cell["table_col"]) == (1, 1, 2)
    assert len(hit["matched_elements"]) == 1


def test_native_page_numbers_are_only_hints(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    rid = "a" * 32
    with server.db(True) as con:
        server.save(
            con, {"id": rid, "version": 1, "versions": [{"pages": 2, "version": 1}]}
        )
        for n, t in enumerate(["Office pricing", "Field support"], 1):
            con.execute(
                "INSERT INTO structures VALUES(?,?,?,?)",
                (rid, 1, n, json.dumps(page(t))),
            )
    assert evidence.match_bound_document(rid, 1, "", page_hint=99) is None
    suggested = evidence.match_bound_document(rid, 1, "", page_hint=1)
    assert suggested["match_kind"] == "inferred" and not suggested["matched_elements"]
    conflict = evidence.match_bound_document(rid, 1, "Field support", page_hint=1)
    assert conflict["match_kind"] == "inferred" and conflict["candidate_pages"] == [
        2,
        1,
    ]
    assert conflict["page"] == 2 and conflict["matched_elements"][0]["page"] == 2
    assert (
        evidence.match_bound_document(rid, 1, "Field support", page_hint=2)[
            "match_kind"
        ]
        == "exact"
    )


def test_duplicate_visual_sample_has_candidates_no_confident_box():
    def png(im):
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    im = Image.new("RGB", (240, 320), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((42, 68, 188, 184), fill="navy")
    d.ellipse((62, 80, 150, 153), fill="yellow")
    clip = png(im.crop((30, 58, 208, 199)))
    hit = structure.match_crop_visually(clip, {1: png(im), 2: png(im)})
    assert hit and hit["match_kind"] == "inferred" and hit["candidate_pages"] == [1, 2]
    assert not hit.get("doc_box")
    assert not structure.match_crop_visually(
        png(Image.new("RGB", (80, 80))), {1: png(im)}
    )


@pytest.mark.parametrize("ext", ["html", "htm"])
def test_static_html_ignores_hidden_and_executable_text(ext):
    data = """<html><head><title>Not this title</title><script>bad()</script></head>
    <body><style>secret rule</style><div hidden>internal notes</div>
    <p aria-hidden="true">private</p><p style="display: none">private2</p>
    <article><h2 id="report">West <strong>Office</strong> Q4</h2>
    <button id="refund">退款</button></article></body></html>"""
    pages = structure.extract_document_structure_light("report." + ext, data.encode())
    assert pages and not any(
        t in str(pages)
        for t in ("internal", "secret", "private", "bad()", "this title")
    )
    hit = structure.match_ocr_to_document(pages, "West Office Q4")
    assert hit["matched_elements"][0]["id"] == "report" and hit["page"] is None
    assert hit["matched_elements"][0]["tag"] == "h2"


def test_svg_transforms_on_element_path_and_hidden_defs():
    data = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
    <defs><rect id="template" width="20" height="30"/></defs>
    <rect id="rotated" width="40" height="20" transform="translate(100 10) rotate(90)"/>
    <path id="box" d="M20 30 h40 v20 h-40 Z" transform="translate(10,0)"/>
    <g display="none"><text x="20" y="30">Hidden heading</text></g>
    <text x="10" y="60" id="label">Table Q4</text></svg>"""
    pages = structure.extract_svg(data.encode())
    found = {e["id"]: e for e in pages[1]}
    assert set(found) == {"box", "rotated", "label"}
    assert found["rotated"]["box"] == [0.4, 0.1, 0.1, 0.4]
    assert found["box"]["box"] == [0.15, 0.3, 0.2, 0.2]
    assert (
        structure.match_ocr_to_document(pages, "Table Q4")["matched_elements"][0]["id"]
        == "label"
    )


def test_visual_search_can_find_late_pages_without_a_page_hint():
    def png(im):
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    im = Image.new("RGB", (280, 360), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((34, 99, 165, 203), fill="#36470f")
    d.ellipse((60, 100, 116, 161), fill="#faf8ac")
    d.rectangle((139, 120, 176, 195), fill="#881122")
    clip = png(im.crop((23, 91, 185, 210)))
    other = png(Image.new("RGB", (280, 360), "white"))
    pages = {n: other for n in range(1, 51)}
    pages[43] = png(im)
    match = structure.match_crop_visually(clip, pages)
    assert match and match["page"] == 43 and match["match_kind"] == "exact"
    assert match["doc_box"][:2] == pytest.approx([23 / 280, 91 / 360], abs=0.04)


def test_core_pptx_honours_reordered_slide_ids_paths_and_tables():
    from pathlib import Path

    from pptx import Presentation
    from pptx.util import Inches

    src = (
        Path(__file__).resolve().parents[1] / "examples/sample-complex.pptx"
    ).read_bytes()
    prs = Presentation(io.BytesIO(src))
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table = slide.shapes.add_table(
        13, 4, Inches(1), Inches(1), Inches(7), Inches(5)
    ).table
    table.cell(0, 0).text = "Channel"
    table.cell(10, 2).text = "Returns reconciliation"
    slide_ids = prs.slides._sldIdLst
    slide_ids.insert(0, slide_ids[-1])
    out = io.BytesIO()
    prs.save(out)
    for read in (structure.extract_pptx_stdlib, structure.extract_pptx):
        pages = read(out.getvalue())
        assert len(pages) == 2
        for query, path in (
            ("组合图形内标签", [2, 1]),
            ("版本迭代吞吐趋势", [3]),
            ("Baseline FP16", [4]),
        ):
            hit = structure.match_ocr_to_document(pages, query)
            assert hit and hit["page"] == 2
            assert hit["matched_elements"][0]["shape_path"] == path
        hit = structure.match_ocr_to_document(pages, "Returns reconciliation")
        assert hit and hit["page"] == 1
        cell = hit["matched_elements"][0]
        assert (cell["table_row"], cell["table_col"]) == (11, 3)
        assert "table" not in cell and "cells" not in cell


def test_evidence_does_not_join_remote_columns_or_distinct_cells():
    pages = {
        1: [
            {"kind": "pdf_text", "text": "East", "box": [0.02, 0.02, 0.08, 0.02]},
            {"kind": "pdf_text", "text": "wood", "box": [0.78, 0.80, 0.08, 0.02]},
        ],
        2: [{"kind": "pdf_text", "text": "Eastwood", "box": [0.2, 0.4, 0.15, 0.02]}],
    }
    hit = structure.match_ocr_to_document(pages, "Eastwood")
    assert hit["match_kind"] == "exact" and hit["page"] == 2
    table = {"kind": "pptx_shape", "table": {"preview": [["East", "wood"]]}}
    cells = structure.match_ocr_to_document({1: [table]}, "Eastwood")
    assert not cells or cells["match_kind"] == "inferred"
    repeated = structure.match_ocr_to_document(
        {1: page("Budget review for Q1", "Budget review for Q2")}, "Budget review"
    )
    assert repeated["match_kind"] == "inferred"
    mixed = structure.match_ocr_to_document(
        {1: page("Speculative + INT8")},
        "Entirely different caption | Speculative + INT8 | longer unrelated words",
    )
    assert not mixed or mixed["match_kind"] == "inferred"


def test_rendered_word_source_is_only_attached_when_unambiguous():
    class Lines:
        def count_rects(self):
            return 2

        def get_rect(self, n):
            return (10, 10 + 30 * n, 200, 30 + 30 * n)

        def get_text_bounded(self, x, y, *rest):
            return "已完成" if y == 10 else "北区 现货库存"

        def close(self):
            pass

    class Sample:
        def get_size(self):
            return 220, 280

        def get_textpage(self):
            return Lines()

    blocks = [
        {"text": "已完成", "table_index": 1, "table_row": 2, "table_col": 1},
        {"text": "北区现货库存", "table_index": 1, "table_row": 3, "table_col": 2},
        {"text": "已完成", "table_index": 1, "table_row": 3, "table_col": 1},
    ]
    elements = structure.extract_pdf_page(Sample(), 2, blocks)
    assert "table_index" not in elements[0]
    assert (
        elements[1]["table_index"],
        elements[1]["table_row"],
        elements[1]["table_col"],
    ) == (1, 3, 2)

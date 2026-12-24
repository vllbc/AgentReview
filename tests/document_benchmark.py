"""Offline macOS OCR-to-source checks using the native client and real rendered files.

Requires the dev extras, Chrome and LibreOffice. Only the generated fixture images
are read by Vision. Neither screen access nor a live agent is used.
"""

import argparse
import io
import json
import math
import platform
import statistics
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import pypdfium2 as pdfium
from desktop_native import native_flags
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
from selection_scenes import ROOT, SVG

from agentreview import render, structure


def pdf_selection(data, page_number, query, *, scale=3):
    """Crop real glyphs using the PDF search API independent of the matcher."""
    document = pdfium.PdfDocument(data)
    page = document[page_number - 1]
    text = page.get_textpage()
    search = text.search(query)
    bitmap = page.render(scale=scale)
    try:
        found = search.get_next()
        if not found:
            raise ValueError(f"Missing reference {query!r} on page {page_number}")
        index, length = found
        rects = [
            text.get_charbox(i)
            for i in range(index, index + length)
            if text.get_text_range(i, 1).strip()
        ]
        left, bottom, right, top = zip(*rects, strict=True)
        height = page.get_height()
        source = bitmap.to_pil()
        return source.crop(
            (
                max(0, math.floor(min(left) * scale) - 10),
                max(0, math.floor((height - max(top)) * scale) - 9),
                min(source.width, math.ceil(max(right) * scale) + 10),
                min(source.height, math.ceil((height - min(bottom)) * scale) + 9),
            )
        ).convert("RGB")
    finally:
        bitmap.close()
        search.close()
        text.close()
        page.close()
        document.close()


def files(load):
    examples = ROOT / "examples"
    for name, targets in [
        (
            "sample-brief.docx",
            [
                ("开源项目发布立项书", {"paragraph_index": 1}),
                ("项目背景与目标", {"paragraph_index": 3}),
                ("阶段里程碑与排期", {"paragraph_index": 5}),
                ("核心交付物", {"table_row": 1, "table_col": 2}),
                ("M2 深度增强", {"table_row": 3, "table_col": 1}),
                ("元素结构匹配", {"table_row": 3, "table_col": 2}),
                ("已完成", {"ambiguous": True}),
            ],
        ),
        (
            "sample-complex.pptx",
            [
                ("实验汇总", {"shape_path": [1]}),
                ("组合图形内标签", {"shape_path": [2, 1]}),
                ("+41.2% 延迟下降", {"shape_path": [2, 2]}),
                ("版本迭代吞吐趋势", {"shape_path": [3]}),
                ("首字延迟", {"table_row": 1, "table_col": 2}),
                ("Baseline FP16", {"table_row": 2, "table_col": 1}),
                ("2,840 tok/s", {"table_row": 3, "table_col": 3}),
            ],
        ),
    ]:
        path = examples / name
        data = path.read_bytes()
        pdf = render._office_to_pdf(data, path.suffix)
        pages = load(name, data)
        for text, ref in targets:
            yield path.suffix[1:], text, pages, pdf_selection(pdf, 1, text), ref
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        try:
            page = browser.new_page(
                viewport={"width": 1280, "height": 980}, device_scale_factor=2
            )
            page.route("**/*", lambda route: route.abort())
            sample = (examples / "sample-report.html").read_text()
            for kind, content, targets in [
                (
                    "html",
                    sample,
                    [
                        "report-tag",
                        "report-title",
                        "section-chart",
                        "section-table",
                        "conclusion",
                    ],
                ),
                ("svg", SVG.replace("data-id=", "id="), ["caption", "chinese"]),
            ]:
                pages = load("fixture." + kind, content.encode())
                page.set_content(content)
                for ident in targets:
                    loc = page.locator("#" + ident)
                    crop = Image.open(io.BytesIO(loc.screenshot())).convert("RGB")
                    yield kind, ident, pages, crop, {"id": ident}
            titles = [
                "Warehouse reconciliation",
                "季度资金使用情况",
                "Operations and retention",
                "客户续订计划",
                "Roadmap for March",
                "跨区人员调度",
            ]
            rows = [
                "Blue river planning",
                "Cape town shipping",
                "Delivery SLA review",
                "Product feedback log",
                "Revision notes",
                "Wheat harvest dates",
            ]
            repeated = "All teams • internal reporting"
            html = "<style>@page{size:A4;margin:35mm}article{break-after:page;font:24px Arial} h1{font-size:29px}</style>"
            for title, body in zip(titles, rows, strict=True):
                html += f"<article>{repeated}<h1>{title}</h1><p>{body}</p></article>"
            page.set_content(html)
            pdf = page.pdf(prefer_css_page_size=True, print_background=True)
            pages = load("report.pdf", pdf)
            for i, (title, body) in enumerate(zip(titles, rows, strict=True), 1):
                for phrase in (title, body):
                    yield (
                        "pdf",
                        phrase,
                        pages,
                        pdf_selection(pdf, i, phrase, scale=2),
                        {"page": i},
                    )
            for i in (1, 4, 6):
                yield (
                    "pdf",
                    f"repeated header {i}",
                    pages,
                    pdf_selection(pdf, i, repeated, scale=2),
                    {"ambiguous": True},
                )
            unrelated = Image.new("RGB", (640, 90), "white")
            ImageDraw.Draw(unrelated).text(
                (20, 20),
                "Unrelated caption from another file",
                fill="black",
                font_size=28,
            )
            yield "pdf", "unrelated", pages, unrelated, {"unmatched": True}
        finally:
            browser.close()


def core_loader(app):
    """The signed helper and Python must be sufficient to read the sources."""
    python = (
        app.resolve() / f"Contents/Resources/Runtime/{platform.machine()}/bin/python3"
    )
    code = """
import importlib.util, json, sys
from agentreview import structure
assert all(not importlib.util.find_spec(name) for name in ('pypdfium2','pptx','playwright'))
pages=structure.extract_document_structure_light(sys.argv[1], sys.stdin.buffer.read())
print(json.dumps(pages))
"""

    def load(name, data):
        stdout = subprocess.check_output(
            [str(python), "-I", "-B", "-c", code, name], input=data, timeout=40
        )
        return {int(num): items for num, items in json.loads(stdout).items()}

    return load


def match_from_app(app, inputs):
    """Use the installed matcher too, even when the checkout has since changed."""
    python = (
        app.resolve() / f"Contents/Resources/Runtime/{platform.machine()}/bin/python3"
    )
    code = """
import json, sys
from agentreview import structure
queries = json.load(sys.stdin)
print(json.dumps([
    structure.match_ocr_to_document({int(n): items for n, items in pages.items()}, text)
    for pages, text in queries
]))
"""
    return json.loads(
        subprocess.check_output(
            [str(python), "-I", "-B", "-c", code],
            input=json.dumps(inputs).encode(),
            timeout=40,
        )
    )


def measure(folder, *, standalone, small):
    binary = folder / "ocr"
    subprocess.run(
        [*native_flags(), str(ROOT / "tests/ocr_probe.m"), "-o", str(binary)],
        check=True,
    )
    cases = []
    paths = []
    load = (
        core_loader(standalone)
        if standalone
        else structure.extract_document_structure_light
    )
    for kind, label, pages, crop, expected in files(load):
        path = folder / f"{kind}-{len(cases):02d}.png"
        if small:
            crop = crop.resize(
                (max(1, crop.width // 2), max(1, crop.height // 2)),
                Image.Resampling.LANCZOS,
            )
        crop.save(path)
        paths.append(str(path))
        cases.append((kind, label, pages, expected))
    result = subprocess.run(
        [str(binary), *paths], capture_output=True, check=True, timeout=120
    )
    reads = json.loads(result.stdout)
    inputs = [(case[2], read["text"]) for case, read in zip(cases, reads, strict=True)]
    matches = (
        match_from_app(standalone, inputs)
        if standalone
        else [structure.match_ocr_to_document(*item) for item in inputs]
    )
    rows = []
    for (kind, label, _pages, expected), read, match in zip(
        cases, reads, matches, strict=True
    ):
        hit = match or {}
        found = (hit.get("matched_elements") or [{}])[0]
        mode = hit.get("match_kind", "none")
        if "ambiguous" in expected:
            ok = mode == "inferred" and bool(found)
        elif "unmatched" in expected:
            ok = not hit
        else:
            ok = all(v == found.get(k) for k, v in expected.items())
        rows.append(
            {
                "type": kind,
                "label": label,
                "expected": expected,
                "ocr": read["text"],
                "ms": round(read["ms"], 2),
                "location": {k: found.get(k) for k in expected if k in found},
                "mode": mode,
                "ok": ok,
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--standalone",
        type=Path,
        help="Use the embedded core to read the five file types",
    )
    parser.add_argument(
        "--small",
        action="store_true",
        help="Stress smaller text at half the original pixel width",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.artifacts or Path(tmp)
        folder.mkdir(parents=True, exist_ok=True)
        rows = measure(folder, standalone=args.standalone, small=args.small)
    scores = defaultdict(lambda: [0, 0])
    false_exact = 0
    for row in rows:
        scores[row["type"]][1] += 1
        scores[row["type"]][0] += int(row["ok"])
        if not row["ok"]:
            print(row)
            false_exact += row["mode"] == "exact"
    report = {
        "macos": platform.mac_ver()[0],
        "standalone": bool(args.standalone),
        "small": args.small,
        "totals": dict(scores),
        "correct": sum(r["ok"] for r in rows),
        "count": len(rows),
        "wrong_exact": false_exact,
        "warm_ocr_median_ms": round(statistics.median(r["ms"] for r in rows[1:]), 2),
    }
    print(json.dumps(report))
    if args.output:
        args.output.write_text(
            json.dumps({**report, "cases": rows}, indent=2, ensure_ascii=False) + "\n"
        )
    if args.check and (
        false_exact
        or any(hits < 0.80 * count for hits, count in scores.values())
        or report["correct"] < 0.9 * len(rows)
    ):
        raise SystemExit("OCR-to-source regression")


if __name__ == "__main__":
    main()

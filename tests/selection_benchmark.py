"""Compare native hit tests with the shapes that the fixture drew, offline on macOS.

    .venv/bin/python tests/selection_benchmark.py --runs 5 --output selection.json

No recording or accessibility permission needed. Times exclude display capture,
application response and animation. Only development dependencies are used.
"""

import argparse
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from desktop_native import native_flags
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def percentile(samples, quantile):
    return sorted(samples)[math.ceil(quantile * len(samples)) - 1]


def overlap(a, b):
    x, y, w, h = a
    u, v, m, n = b
    common = max(0, min(x + w, u + m) - max(x, u)) * max(
        0, min(y + h, v + n) - max(y, v)
    )
    return common / (w * h + m * n - common)


class Page:
    def __init__(self, scale, size=(1440, 900), background="#ffffff"):
        self.scale = scale
        self.image = Image.new("RGB", tuple(n * scale for n in size), background)
        self.draw = ImageDraw.Draw(self.image)
        self.targets = []

    def record(self, label, box, point=None, *, parent=False):
        if point is None:
            x, y, w, h = box
            point = [x + w / 2, y + h / 2]
        self.targets.append({"label": label, "box": box, "point": point, "parent": parent})

    def text(self, x, y, text, *, size=16, color="#16202f", label=None, cjk=False):
        path = "/System/Library/Fonts/" + (
            "Hiragino Sans GB.ttc" if cjk else "Helvetica.ttc"
        )
        font = ImageFont.truetype(path, size * self.scale)
        point = (x * self.scale, y * self.scale)
        self.draw.text(point, text, fill=color, font=font, anchor="lt")
        l, t, r, b = [
            a / self.scale
            for a in self.draw.textbbox(point, text, font=font, anchor="lt")
        ]
        box = [l - 4, t - 3, r - l + 8, b - t + 6]
        if label:
            self.record(label, box)
        return box

    def rect(self, box, *, fill=None, outline=None, radius=0):
        x, y, w, h = box
        coords = [
            x * self.scale,
            y * self.scale,
            (x + w) * self.scale - 1,
            (y + h) * self.scale - 1,
        ]
        self.draw.rounded_rectangle(
            coords, radius * self.scale, fill, outline, width=self.scale
        )

    def save(self, folder, name, manifest):
        filename = f"{name}-{self.scale}x.png"
        self.image.save(folder / filename)
        manifest[filename] = {"scale": self.scale, "targets": self.targets}


def stress_pages(folder, manifest, scale):
    # A compact control beside text on either side. Letter color and contrast
    # can change within the same row. Keep the control independently selectable.
    page = Page(scale, (840, 560), "#e7ecf0")
    for row in range(6):
        y = 40 + row * 82
        bg, fg = ("#35445d", "#ffffff") if row % 2 else ("#ffffff", "#22334b")
        page.rect([18, y, 804, 32], fill=bg)
        for col, title in enumerate(("Product", "Month", "Revenue", "Category")):
            x = 65 + col * 192
            page.text(x, y + 13, title, size=13, color=fg, label=f"label {row}.{col}")
            left = x - 18 if row < 3 else x + round(
                page.draw.textlength(title, font=ImageFont.truetype(
                    "/System/Library/Fonts/Helvetica.ttc", 13 * scale)) / scale
            ) + 3
            box = [left, y + 9, 14, 14]
            page.rect(box, fill=fg)
            page.draw.polygon(
                [((left + dx) * scale, (y + dy) * scale) for dx, dy in ((3, 14), (11, 14), (7, 18))],
                fill=bg,
            )
            page.record(f"control {row}.{col}", box)
        page.record(f"gutter {row}", None, [400, y + 47])
    page.save(folder, "controls", manifest)

    # A narrow line-number gutter beside color changes and visual indentation.
    page = Page(scale, (1100, 740), "#181d28")
    page.rect([0, 0, 72, 740], fill="#232938")
    for row in range(30):
        y = 48 + row * 21
        page.text(32, y, str(101 + row), size=14, color="#9dadd1")
        x = 88 + row % 5 * 18
        pos = x
        for token, color in (
            ("let identifier_" + str(row), "#b9affb"),
            (" = parse(", "#6ebafa"),
            ('"record"', "#e9a990"),
            (", response.value)", "#dce6f0"),
        ):
            box = page.text(pos, y, token, size=15, color=color)
            pos = round(pos + box[2] - 8)
        page.record("code " + str(row), [x - 4, y - 3, pos - x + 8, 21])
        page.record("empty " + str(row), None, [810, y + 6])
    page.save(folder, "editor", manifest)

    # A grid of small numbers with separate rows and understated borders.
    page = Page(scale, (1100, 740))
    for row in range(24):
        for col in range(9):
            cell = [48 + 110 * col, 50 + 26 * row, 110, 26]
            page.rect(cell, fill="#ffffff", outline="#dbe1e9")
            x, y = cell[:2]
            pick = col in (0, 2, 7) and row % 3 == 0
            page.text(
                x + 8,
                y + 6,
                str((col + 26) * (row + 53)) + ".00",
                size=13,
                label=f"number {row},{col}" if pick else None,
            )
            if pick:
                page.record(f"cell {row},{col}", cell, [x + 95, y + 11], parent=True)
    for x in (10, 1058):
        page.record(f"margin {x}", None, [x, 400])
    page.save(folder, "sheet", manifest)

    # Independent 3:2 diagram with unfilled shapes, gradients, lines and arrows.
    page = Page(scale, (1080, 720), "#f7f9fc")
    for row in range(4):
        for col in range(5):
            x, y = 44 + col * 206, 72 + row * 158
            box = [x, y, 134, 86]
            if col < 4:
                page.draw.line(
                    [
                        (scale * (x + 134), scale * (y + 43)),
                        (scale * (x + 206), scale * (y + 43)),
                    ],
                    fill="#8ea2b5",
                    width=scale * 2,
                )
            if row == 0:
                page.rect(box, outline="#5275b6", radius=9)
            elif row == 1:
                for line in range(86 * scale):
                    color = (34, 100 + int(102 * line / (86 * scale)), 192)
                    page.draw.line(
                        [
                            (x * scale, y * scale + line),
                            ((x + 134) * scale - 1, y * scale + line),
                        ],
                        fill=color,
                    )
            elif row == 2:
                page.draw.ellipse(
                    (x * scale, y * scale, (x + 134) * scale, (y + 86) * scale),
                    outline="#496789",
                    width=scale * 2,
                )
            else:
                page.rect(box, fill="#dbe6ff", radius=10)
                page.text(
                    x + 14,
                    y + 29,
                    "节点 " + str(col),
                    size=18,
                    cjk=True,
                    label=f"text {col}",
                )
            page.record(f"shape {row},{col}", box, [x + 104, y + 44], parent=row == 3)
            page.record(f"outside {row},{col}", None, [x + 75, y - 24])
    page.save(folder, "flow", manifest)

    # Grain and a smooth gradient have no discrete targets.
    import random

    rng = random.Random(823)
    page = Page(scale, (1080, 720))
    noise = Image.frombytes(
        "L", (540 * scale, 720 * scale), rng.randbytes(540 * 720 * scale * scale)
    )
    page.image.paste(noise.convert("RGB"), (0, 0))
    gradient = Image.linear_gradient("L").resize((540 * scale, 720 * scale))
    page.image.paste(gradient.convert("RGB"), (540 * scale, 0))
    for i in range(9):
        for j in range(9):
            page.record(f"noise {i},{j}", None, [98 + 110 * i, 80 + 70 * j])
    page.save(folder, "texture", manifest)

    # A grainy scan with a sidebar, overlaid caption and controls. A shortcut
    # that discards an entire textured image would lose these real targets.
    page = Page(scale, (1160, 760), "#eef2f7")
    rng = random.Random(319)
    noise = Image.frombytes(
        "L", (640 * scale, 760 * scale), rng.randbytes(640 * 760 * scale * scale)
    )
    page.image.paste(noise.convert("RGB"), (0, 0))
    for row in range(5):
        y = 30 + row * 144
        page.rect([674, y, 450, 123], fill="#ffffff", outline="#c6d2e0", radius=14)
        page.text(695, y + 16, f"Quarterly report {row + 1}", size=20, label=f"title {row}")
        page.text(695, y + 55, "校对图表与标题", size=16, cjk=True, label=f"note {row}")
        control = [945, y + 60, 148, 42]
        page.rect(control, fill="#134eab", radius=10)
        page.text(979, y + 73, "Approve", size=16, color="white", label=f"button text {row}")
        page.record(f"button {row}", control, parent=True)
        page.record(f"card {row}", [674, y, 450, 123], [740, y + 65], parent=True)
        for x in range(60, 575, 85):
            page.record(f"grain {x}.{row}", None, [x, y + 22])
    caption = [96, 645, 442, 66]
    page.rect(caption, fill="#132c4a", radius=10)
    page.text(122, 667, "Archived original, zoom 150%", size=20, color="white", label="overlay caption")
    page.record("caption background", caption, [145, 656], parent=True)
    page.save(folder, "mixed", manifest)


def fixtures(folder, documents=False):
    manifest = {}
    for scale in (1, 2):
        page = Page(scale)
        page.text(82, 75, "Performance review", size=35, label="heading")
        for column in range(2):
            x = 85 + column * 648
            for n in range(26):
                text = f"Study {(n + 7) * (column + 3)} compared four approaches to local document revision."
                if n % 6 == 5:
                    text = (
                        f"Section {(n + 2) * (column + 1)} explains the final results."
                    )
                page.text(
                    x,
                    154 + n * 24,
                    text,
                    size=16,
                    label=f"line {column}-{n}" if n % 4 == 1 else None,
                )
        page.record("gutter", None, [705, 380])
        page.record("margin", None, [44, 300])
        page.save(folder, "columns", manifest)

        page = Page(scale)
        page.text(68, 44, "季度费用汇总", size=25, cjk=True, label="title")
        for row in range(15):
            for col in range(6):
                box = [65 + col * 215, 104 + row * 48, 215, 48]
                page.rect(
                    box,
                    fill=("#e5eefb" if row == 0 else "#f8fafc" if row % 2 else "white"),
                    outline="#aebacb",
                )
                x, y = box[:2]
                label = (
                    f"{row}-{col}"
                    if row in (0, 2, 5, 12) and col in (0, 1, 4)
                    else None
                )
                if row == 0:
                    page.text(
                        x + 16,
                        y + 15,
                        [
                            "部门",
                            "预算金额",
                            "实际金额",
                            "本期结余",
                            "负责人",
                            "审批状态",
                        ][col],
                        size=16,
                        cjk=True,
                        label=label,
                    )
                elif col == 0:
                    page.text(
                        x + 16,
                        y + 15,
                        f"研究小组 {row:02}",
                        size=16,
                        cjk=True,
                        label=label,
                    )
                else:
                    page.text(
                        x + 16,
                        y + 15,
                        f"{(row + 1) * (col + 23):,}.50",
                        size=16,
                        label=label,
                    )
                if label:
                    page.record("cell " + label, box, [x + 175, y + 26], parent=True)
        page.record("outside", None, [20, 120])
        page.save(folder, "table", manifest)

        page = Page(scale, background="#12192b")
        for n in range(9):
            x, y = 60 + (n % 3) * 446, 68 + (n // 3) * 276
            box = [x, y, 404, 234]
            page.rect(box, fill="#212c41", radius=14)
            page.text(
                x + 25,
                y + 20,
                f"Experiment {n + 1}",
                size=20,
                color="#ffffff",
                label=f"card title {n}",
            )
            page.record(f"card {n}", box, [x + 360, y + 24], parent=True)
            for j in range(7):
                h = 40 + (n * 35 + 53 * j) % 116
                bar = [x + 24 + j * 52, y + 205 - h, 30, h]
                page.rect(
                    bar, fill=["#599eff", "#53d6cb", "#ffaa4e"][(n + j) % 3], radius=4
                )
                if j in (1, 4):
                    page.record(f"bar {n}/{j}", bar)
        page.record("outside", None, [482, 160])
        page.save(folder, "dashboard", manifest)

        page = Page(scale)
        for n in range(12):
            x = 126 + (n % 4) * 316
            y = 122 + (n // 4) * 256
            r = 22 + (n % 5) * 11
            box = [x - r, y - r, 2 * r, 2 * r]
            color = ["#3279df", "#f17f5a", "#10aec2", "#5743c5"][n % 4]
            if n % 2:
                page.draw.ellipse(
                    tuple(k * scale for k in (x - r, y - r, x + r, y + r)), fill=color
                )
            else:
                page.draw.polygon(
                    [
                        (k * scale, l * scale)
                        for k, l in [(x - r, y), (x, y - r), (x + r, y), (x, y + r)]
                    ],
                    fill=color,
                )
            page.record(f"node {n}", box)
            page.text(x - r, y + r + 18, f"Node {n}", size=15, label=f"label {n}")
        page.record("outside", None, [800, 490])
        page.save(folder, "diagram", manifest)
        stress_pages(folder, manifest, scale)
    if documents:
        from selection_scenes import browser_targets, document_targets

        document_targets(folder, manifest)
        browser_targets(folder, manifest)
    (folder / "scenes.json").write_text(json.dumps(manifest))
    return manifest


def run(folder, runs, source=ROOT):
    tool = folder / "selection"
    subprocess.run(
        [
            *native_flags(),
            "-I",
            str(source / "agentreview"),
            str(ROOT / "tests/selection_benchmark.m"),
            "-o",
            tool,
        ],
        check=True,
    )
    env = {
        **os.environ,
        "AGENTREVIEW_HOME": str(folder / "data"),
        "AGENTREVIEW_CONFIG_HOME": str(folder / "config"),
        "CFFIXED_USER_HOME": str(folder / "config"),
    }
    env.pop("T3CODE_THREAD_ID", None)
    return json.loads(
        subprocess.check_output(
            [tool, folder / "scenes.json", str(runs)], env=env, timeout=240
        )
    )


def summarize(manifest, measurements):
    results = {}
    for name, scene in manifest.items():
        report = measurements[name]
        targets = scene["targets"]
        misses = []
        correct = parent = total = parents = blank = false_positives = 0
        for target, hits in zip(targets, report["hits"], strict=True):
            expected = target["box"]
            if expected is None:
                blank += 1
                false_positives += bool(hits)
                continue
            boxes = [item["box"] for item in hits]
            scores = [overlap(box, expected) for box in boxes] or [0]
            if target["parent"]:
                parents += 1
                success = max(scores) >= 0.5
                parent += success
            else:
                total += 1
                success = scores[0] >= 0.5
                correct += success
            if not success:
                misses.append(target["label"])
        results[name] = {
            "primary": [correct, total],
            "containers": [parent, parents],
            "false_positives": [false_positives, blank],
            "scan_ms": round(statistics.median(report["scan_ms"]), 2),
            "scan_p95_ms": round(percentile(report["scan_ms"], 0.95), 2),
            "pick_p95_us": round(percentile(report["pick_us"], 0.95), 2),
            "misses": misses,
        }
    return results


def totals(results):
    return {
        metric: [sum(row[metric][i] for row in results.values()) for i in (0, 1)]
        for metric in ("primary", "containers", "false_positives")
    }


def check_quality(results):
    # Allow OS and font variation while catching a broken class of scenes.
    for name, row in [*results.items(), ("overall", totals(results))]:
        for metric in ("primary", "containers", "false_positives"):
            hits, count = row[metric]
            if count < 5 and name != "overall":
                continue
            if metric == "false_positives":
                failed = hits > (0.01 * count if name == "overall" else max(1, 0.05 * count))
            else:
                failed = hits < (0.98 if name == "overall" else 0.90) * count
            if failed or (name == "overall" and count == 0):
                raise SystemExit(f"Detection regression: {name} {metric} {hits}/{count}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--documents",
        action="store_true",
        help="Include PDFs, LibreOffice exports and offline Chrome pages",
    )
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--check", action="store_true", help="Fail if recall or false selections regress")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin" or not 1 <= args.runs <= 100:
        parser.error("Select 1–100 runs on a Mac")
    with tempfile.TemporaryDirectory() as tmp:
        path = args.artifacts or Path(tmp)
        path.mkdir(parents=True, exist_ok=True)
        manifest = fixtures(path, args.documents)
        measured = run(path, args.runs, args.source.resolve())
        results = summarize(manifest, measured)
        if args.artifacts:
            (path / "measurements.json").write_text(json.dumps(measured))
        for name, data in results.items():
            print(name, {k: v for k, v in data.items() if k != "misses"})
        if args.output:
            args.output.write_text(
                json.dumps(
                    {
                        "runs": args.runs,
                        "macOS": platform.mac_ver()[0],
                        "cpu": platform.machine(),
                        "totals": totals(results),
                        "results": results,
                    },
                    indent=2,
                )
                + "\n"
            )

        print("Totals", totals(results))
        if args.check:
            check_quality(results)


if __name__ == "__main__":
    main()

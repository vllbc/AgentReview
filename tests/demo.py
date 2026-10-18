"""Generate two artificial decks with requested and incidental changes."""

import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt


def demo(folder):
    for v in [1, 2]:
        p = Presentation()
        p.slide_width = Inches(13.33)
        p.slide_height = Inches(7.5)
        for i, topic in enumerate(
            ["Model efficiency", "Evaluation split", "Next experiment"]
        ):
            slide = p.slides.add_slide(p.slide_layouts[6])

            def rect(x, y, w, h, color, slide=slide):
                shape = slide.shapes.add_shape(
                    1, Inches(x), Inches(y), Inches(w), Inches(h)
                )
                shape.fill.solid()
                shape.fill.fore_color.rgb = RGBColor.from_string(color)
                shape.line.fill.background()
                shape.shadow.inherit = False

            def label(x, y, s, size, color="172942", slide=slide):
                para = slide.shapes.add_textbox(
                    Inches(x), Inches(y), Inches(11), Inches(0.8)
                ).text_frame.paragraphs[0]
                para.text = s
                para.font.size = Pt(size)
                para.font.name = "Arial"
                para.font.color.rgb = RGBColor.from_string(color)

            rect(0, 0, 13.33, 7.5, "F5F5EF")
            label(
                0.7,
                0.45,
                f"FIELD NOTES     /     0{i + 1}                                          REVIEW SAMPLE",
                14,
                "397465",
            )
            label(0.65, 1.2, topic, 48)
            for j, h in enumerate([1.2, 1.75, 2.5 if i or v == 1 else 3.3, 2.9, 3.7]):
                rect(
                    0.85 + j * 1.23, 6.35 - h, 1.02, h, "1C7163" if j == 2 else "CADAD4"
                )
            label(8, 3.35, "84%" if i != 2 or v == 1 else "48%", 64)
            label(8, 4.65, "Illustrative data", 18)
        p.save(folder / f"demo-v{v}.pptx")


if __name__ == "__main__":
    demo(Path(sys.argv[1]))

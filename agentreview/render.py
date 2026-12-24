"""Rasterize uploads (PPTX, PDF, DOCX, images/long images, HTML reports)
and extract per-page structural elements for accurate AI editing.
"""

import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageOps

from . import structure

PDF_LOCK = structure.PDF_LOCK
SIDE = 1800
MAX_LONG_HEIGHT = 16000
MAX_PIXELS = 60_000_000

HTML_DOM_EXTRACTOR = """() => {
  const docW = Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0, window.innerWidth, 1);
  const docH = Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0, window.innerHeight, 1);
  const selectorFor = (el) => {
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && parts.length < 4) {
      let part = cur.tagName.toLowerCase();
      if (cur.id) { parts.unshift('#' + CSS.escape(cur.id)); break; }
      const cls = Array.from(cur.classList || []).slice(0, 2).map(c => '.' + CSS.escape(c)).join('');
      if (cls) part += cls;
      const parent = cur.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter(c => c.tagName === cur.tagName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(cur) + 1})`;
      }
      parts.unshift(part);
      cur = parent;
    }
    return parts.join(' > ');
  };
  const tags = 'h1,h2,h3,h4,h5,h6,p,li,td,th,tr,table,img,svg,canvas,figure,figcaption,blockquote,pre,code,button,a,span,section,article,div';
  const nodes = Array.from(document.querySelectorAll(tags));
  const out = [];
  for (const el of nodes) {
    if (out.length >= 350) break;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) continue;
    const x = (r.left + window.scrollX) / docW;
    const y = (r.top + window.scrollY) / docH;
    const w = r.width / docW;
    const h = r.height / docH;
    const tag = el.tagName.toLowerCase();
    const isMedia = ['img', 'svg', 'canvas', 'table'].includes(tag);
    const directText = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3)
      .map(n => n.textContent || '')
      .join(' ')
      .replace(/\\s+/g, ' ')
      .trim();
    const fullText = (el.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!isMedia && !directText && !['h1','h2','h3','h4','h5','h6','p','li','td','th','button','a','figcaption','blockquote','pre'].includes(tag)) {
      continue;
    }
    if (w * h > 0.85 && !isMedia && ['div','section','article'].includes(tag)) continue;
    const text = (directText || fullText).slice(0, 260);
    if (!isMedia && !text) continue;
    out.push({
      kind: 'html_element',
      tag,
      id: el.id || undefined,
      classes: Array.from(el.classList || []).slice(0, 5),
      selector: selectorFor(el),
      text: text || undefined,
      box: [
        Math.max(0, Math.min(1, Number(x.toFixed(4)))),
        Math.max(0, Math.min(1, Number(y.toFixed(4)))),
        Math.max(0.001, Math.min(1, Number(w.toFixed(4)))),
        Math.max(0.001, Math.min(1, Number(h.toFixed(4)))),
      ],
    });
  }
  return out;
}"""


def png(image):
    buf = io.BytesIO()
    image.save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def _office_to_pdf(data: bytes, ext: str) -> bytes:
    exe = (
        shutil.which("soffice")
        or "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    )
    if not Path(exe).exists():
        raise ValueError("请先安装 LibreOffice，或导出 PDF 再上传")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        src = root / f"doc{ext}"
        src.write_bytes(data)
        subprocess.run(
            [
                exe,
                "-env:UserInstallation=" + (root / "profile").as_uri(),
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(root),
                str(src),
            ],
            capture_output=True,
            timeout=90,
            check=True,
        )
        return (root / "doc.pdf").read_bytes()


def _render_html(data: bytes) -> tuple[list[Image.Image], dict[int, list[dict]]]:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "渲染 HTML 需要安装可选扩展，请运行 agentreview install-extras web"
        ) from exc

    html_text = data.decode("utf-8", errors="replace")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except (OSError, RuntimeError, PlaywrightError):
            browser = p.chromium.launch()
        try:
            page = browser.new_page(
                java_script_enabled=False,
                service_workers="block",
                viewport={"width": 1280, "height": 900},
                device_scale_factor=1.5,
            )

            # Security: keep static HTML offline; never allow hitting localhost APIs
            def block_network(route):
                url = route.request.url
                if url.startswith(("data:", "about:", "blob:")):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", block_network)
            page.set_content(html_text, wait_until="load", timeout=15000)
            page.wait_for_timeout(150)
            elements = page.evaluate(HTML_DOM_EXTRACTOR)
            raw_png = page.screenshot(full_page=True, type="png")
        finally:
            browser.close()

    with Image.open(io.BytesIO(raw_png)) as im:
        img = im.convert("RGB")
        if img.width > SIDE:
            ratio = SIDE / img.width
            img = img.resize((SIDE, max(1, int(img.height * ratio))), Image.LANCZOS)
        if img.height > MAX_LONG_HEIGHT:
            img = img.crop((0, 0, img.width, MAX_LONG_HEIGHT))
        return [img], {1: elements}


def render_document(
    name: str, data: bytes
) -> tuple[list[Image.Image], dict[int, list[dict]]]:
    """Render supported files into page images and per-page structural elements."""
    ext = Path(name).suffix.lower()
    pptx_structs: dict[int, list[dict]] | None = None
    docx_blocks: list[dict] | None = None

    if ext == ".pptx":
        pptx_structs = structure.extract_pptx(data) or structure.extract_pptx_stdlib(data)
        data = _office_to_pdf(data, ext)
        ext = ".pdf"
    elif ext in (".docx", ".doc"):
        if ext == ".docx":
            docx_blocks = structure.extract_docx_paragraphs(data)
        data = _office_to_pdf(data, ext)
        ext = ".pdf"
    elif ext in (".html", ".htm"):
        return _render_html(data)

    if ext == ".pdf":
        try:
            import pypdfium2 as pdfium
        except ImportError:
            from . import native_pdf

            images, pages = native_pdf.read(data, raster=True)
            for num, lines in pages.items():
                if pptx_structs and pptx_structs.get(num):
                    pages[num] = pptx_structs[num]
                elif docx_blocks:
                    structure.map_word_sources(lines, docx_blocks)
            return images, pages
        images: list[Image.Image] = []
        structs: dict[int, list[dict]] = {}
        with PDF_LOCK:
            doc = pdfium.PdfDocument(data)
            try:
                if not 1 <= len(doc) <= 100:
                    raise ValueError("PDF 需为 1–100 页")
                for idx, page in enumerate(doc, 1):
                    w, h = page.get_size()
                    if min(w, h) <= 0:
                        raise ValueError("无效页面")
                    bitmap = page.render(scale=SIDE / max(w, h))
                    images.append(bitmap.to_pil().convert("RGB"))
                    bitmap.close()
                    if pptx_structs is not None and pptx_structs.get(idx):
                        structs[idx] = pptx_structs[idx]
                    else:
                        structs[idx] = structure.extract_pdf_page(
                            page, idx, docx_blocks=docx_blocks
                        )
                    page.close()
            finally:
                doc.close()
        return images, structs

    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as src:
            if src.width * src.height > MAX_PIXELS:
                raise ValueError("图片像素过大（上限 6000 万像素）")
            image = ImageOps.exif_transpose(src)
            # Preserve full crispness for long images (scale by width, allow tall height)
            if image.width > SIDE:
                ratio = SIDE / image.width
                image = image.resize(
                    (SIDE, max(1, int(image.height * ratio))), Image.LANCZOS
                )
            if image.height > MAX_LONG_HEIGHT:
                ratio = MAX_LONG_HEIGHT / image.height
                image = image.resize(
                    (max(1, int(image.width * ratio)), MAX_LONG_HEIGHT), Image.LANCZOS
                )
            rgba = image.convert("RGBA")
            result = Image.new("RGB", rgba.size, "white")
            result.paste(rgba, mask=rgba.getchannel("A"))
            return [result], {1: []}

    raise ValueError("支持 PPTX、PDF、Word (DOCX)、HTML 及 PNG/JPG/WebP 图片")


def coords(box, w, h):
    x, y, a, b = box
    return (
        int(x * w),
        int(y * h),
        min(w, int((x + a) * w + 0.999)),
        min(h, int((y + b) * h + 0.999)),
    )


def compare(old, new, boxes, page):
    if old is None or new is None or old.size != new.size:
        return [{"page": page, "box": [0, 0, 1, 1], "unexpected": True}]
    w, h = new.size
    r, g, b = ImageChops.difference(old, new).split()
    diff = ImageChops.lighter(ImageChops.lighter(r, g), b).point(
        lambda v: 255 if v > 24 else 0
    )
    mask = Image.new("L", new.size)
    for box in boxes:
        x, y, u, v = coords(box, w, h)
        ImageDraw.Draw(mask).rectangle((x, y, u - 1, v - 1), fill=255)
    result = []
    for outside, img in [
        (False, ImageChops.darker(mask, diff)),
        (True, ImageChops.subtract(diff, mask)),
    ]:
        rect = img.getbbox()
        if rect:
            x, y, u, v = rect
            result.append(
                {
                    "page": page,
                    "box": [x / w, y / h, (u - x) / w, (v - y) / h],
                    "unexpected": outside,
                }
            )
    return result

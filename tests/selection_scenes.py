"""Independent offline target bounds for the optional native document benchmark."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text_lines(text):
    """Combine same-line font runs, while preserving gaps between columns."""
    lines=[]
    for index in range(text.count_rects()):
        left,bottom,right,top=text.get_rect(index)
        if right<=left or top<=bottom: continue
        if lines:
            l,b,r,t=lines[-1]
            if (min(top,t)-max(bottom,b)>.5*min(top-bottom,t-b)
                and -1.5<=left-r<.82*max(top-bottom,t-b)):
                lines[-1]=(min(l,left),min(b,bottom),max(r,right),max(t,top))
                continue
        lines.append((left,bottom,right,top))
    return lines


def _pdf_targets(folder,manifest,name,content):
    import pypdfium2 as pdfium
    doc=pdfium.PdfDocument(content)
    try:
        for number in range(min(len(doc),2)):
            page=doc[number]
            text=page.get_textpage()
            try:
                width,height=page.get_size()
                zoom=min(1.6,1480/width,1240/height)
                targets=[]
                for index,(left,bottom,right,top) in enumerate(_text_lines(text)):
                    w,h=(right-left)*zoom,(top-bottom)*zoom
                    if w<24 or h<7: continue
                    x,y=left*zoom,(height-top)*zoom
                    targets.append({"label":f"line {index}","box":[x-4,y-3,w+8,h+6],
                                    "point":[x+w*.47,y+h*.5],"parent":False})
                if not targets: raise ValueError("Empty reference page")
                filename=f"{name}-page{number+1}.png"
                bitmap=page.render(scale=zoom*2)
                try:
                    bitmap.to_pil().save(folder/filename)
                finally:
                    bitmap.close()
                manifest[filename]={"scale":2,"targets":targets}
            finally:
                text.close()
                page.close()
    finally:
        doc.close()


def document_targets(folder,manifest):
    """Use actual exported text extents, independent of the vision detector."""
    from agentreview.render import _office_to_pdf

    # sample-paper.pdf is the same page as sample-brief.docx. Generate a
    # distinct two-column PDF in browser_targets instead of counting it twice.
    for source in ("sample-brief.docx","sample-complex.pptx"):
        path=ROOT/"examples"/source
        _pdf_targets(folder,manifest,path.suffix[1:],_office_to_pdf(path.read_bytes(),path.suffix))


SVG = """<svg width="1160" height="710" viewBox="-30 -10 1160 710" xmlns="http://www.w3.org/2000/svg">
<defs>
 <linearGradient id="wash" x1="0" x2="1" y1="0" y2="0">
   <stop stop-color="#0c52be"/><stop offset="1" stop-color="#19a992"/>
 </linearGradient>
</defs>
<g transform="translate(55 58)">
 <rect data-id="gradient" x="0" y="0" width="250" height="118" rx="18" fill="url(#wash)"/>
 <g transform="translate(355 0)">
   <rect data-id="outline" x="0" y="0" width="250" height="118" rx="12" fill="none" stroke="#57657f" stroke-width="3"/>
   <text data-id="caption" x="38" y="66" font-size="23" font-family="Arial" fill="#233550">Validation pass</text>
 </g>
 <path d="M250,59h105 M605,59h101" fill="none" stroke="#556585" stroke-width="3"/>
 <circle data-id="decision" cx="765" cy="59" r="59" fill="#f6bd69"/>
 <path data-id="arrow" d="M880 42 H930 V20 L980 59 L930 98 V76 H880 Z" fill="#ee5b54"/>
 <g transform="translate(0 218)">
    <ellipse data-id="oval" cx="105" cy="56" rx="83" ry="51" fill="#5f84cd"/>
    <path data-id="star" fill="#9055cc" d="M315,0 335,37 382,40 348,74 354,119 315,98 275,119 282,74 248,40 296,37 Z"/>
    <rect data-id="rotated" x="470" y="10" width="110" height="88" transform="rotate(18 525 54)" fill="#1c89aa"/>
    <circle data-id="ring" cx="750" cy="60" r="49" fill="none" stroke="#23999f" stroke-width="16"/>
    <text data-id="chinese" x="835" y="62" font-size="23">数据汇总</text>
 </g>
 <g transform="translate(0 476) scale(.95)">
   <path d="M0 105 H1000" stroke="#8795a8" stroke-width="2"/>
   BARS
 </g>
</g></svg>""".replace("BARS","".join(
    f'<rect data-id="bar-{i}" fill="#347ace" x="{i*47+16}" y="{104-h}" width="20" height="{h}"/>'
    for i,h in enumerate((28,58,88,44,105,72,38,56,48,99,63,55,28,45,67,83,78,67,30,40))
))


def browser_targets(folder,manifest):
    """Compare the rendered page with actual layout boxes from an offline Chromium context."""
    from playwright.sync_api import sync_playwright

    cards="".join(f'''<article data-id="card-{i}">
        <h3><span data-id="title-{i}">Project workflow {i}</span></h3>
        <div class="hint"><span data-id="hint-{i}">最近处理的任务 · 第 {i} 组</span></div>
        <div class="actions"><button data-id="submit-{i}">Submit</button><button data-id="edit-{i}">Edit</button></div>
        </article>''' for i in range(9))
    ui='''<style>
    body{margin:42px;background:#f0f4fa;display:grid;grid-template-columns:repeat(3,1fr);gap:22px;font:16px Arial;}
    article{background:white;border-radius:15px;padding:22px;border:1px solid #dee4ee;box-shadow:0 3px 10px #52658314}
    h3{margin:4px 0 12px;font-size:21px;color:#1b2a44}
    .hint{color:#657484;margin-bottom:24px}
    .actions{display:flex;gap:7px}
    button{padding:11px 23px;background:#1857c7;color:white;border:none;border-radius:8px;font:15px Arial}
    button+button{background:#e6edfc;color:#124aa9}
    </style>'''+cards
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome")
        try:
            context=browser.new_context(viewport={"width":1220,"height":820},device_scale_factor=2,offline=True)
            page=context.new_page()
            for kind,markup in [("svg",SVG),("web",ui)]:
                page.set_content('<!doctype html><meta charset="utf-8">'+markup)
                targets=page.evaluate("""async () => {
                  await document.fonts.ready;
                  return [...document.querySelectorAll('[data-id]')].map(node=>{
                    const label=node.dataset.id;
                    const {x,y,width:w,height:h}=node.getBoundingClientRect();
                    // The ink and the enclosing button/card are separate Tab stops.
                    const parent=node.matches('button, article') || !!node.querySelector('text') || label==='outline';
                    const text=node.matches('text, span');
                    const box=text ? [x-4,y-2,w+8,h+4] : [x,y,w,h];
                    return {label,box,parent,point:[x+w*.5,y+h*.5]};
                  });
                }""")
                filename=f"{kind}-2x.png"
                page.screenshot(path=folder/filename)
                manifest[filename]={"scale":2,"targets":targets}
            paper="""<style>
            @page {size: A4; margin: 18mm}
            body{font-family:Times,serif; font-size:11pt; line-height:1.35; color:#171716}
            h1{font-size:18pt} h2{font-size:13pt; margin:1em 0 .42em} p{margin:0}
            main{column-count:2; column-gap:8mm} aside{break-inside:avoid}
            code{font-size:10pt} small{font-size:9pt}
            </style><h1>Measurement and analysis of graphical interfaces</h1><main>"""
            for i in range(1,9):
                paper+=f"""<aside><h2>{i}. Repeatable layout tests</h2>
                <p>Many labels share a line with symbols. The selected text should remain in the same column as
                the pointer. An example is <em>sequence {i}</em> with a small superscript<sup>2</sup>.</p>
                <p><code>loss(x) = max(0, 1 − x)</code></p>
                <small>Fig. {i}. A note in smaller type.</small></aside>"""
            page.set_content('<!doctype html><meta charset="utf-8">'+paper+'</main>')
            _pdf_targets(folder,manifest,"pdf",page.pdf(prefer_css_page_size=True))
        finally:
            browser.close()

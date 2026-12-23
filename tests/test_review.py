import io

import pytest
from demo import demo
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from agentreview import access
from agentreview.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path))
    with TestClient(app, headers=access.headers()) as c:
        yield c


def img(fmt="PNG", modified=False):
    im = Image.new("RGB", (400, 300), "white")
    if modified:
        d = ImageDraw.Draw(im)
        d.rectangle((20, 20, 50, 50), fill="red")
        d.rectangle((350, 250, 390, 290), fill="green")
    b = io.BytesIO()
    im.save(b, fmt)
    return ("doc." + fmt.lower(), b.getvalue())


def post(c, path, file, v=0):
    r = c.post("/api/reviews" + path, files={"file": file}, data={"version": v})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("fmt", ["JPEG", "PDF", "PNG"])
def test_upload(client, fmt):
    s = post(client, "", img(fmt))
    assert s["versions"][0]["pages"] == 1
    assert client.get("/api/reviews").json()[0]["id"] == s["id"]


def test_flow(client):
    c = client
    s = post(c, "", img())
    url = "/api/reviews/" + s["id"]
    v = {"version": 1}

    def send(path, **kw):
        r = c.post(url + path, json={**v, **kw})
        assert r.status_code == 200, r.text
        return r.json()

    cid = send("/comments", page=1, text="red", box=[0, 0, 0.5, 0.5])["comments"][0][
        "id"
    ]
    assert send("/submit")["status"] == "submitted"
    assert Image.open(io.BytesIO(c.get(url + "/crop/" + cid).content)).size == (
        200,
        150,
    )
    assert c.get(url + "/feedback").json()["comments"][0]["text"] == "red"
    rev = post(c, "/" + s["id"] + "/revision", img(modified=True), 1)
    assert [a["unexpected"] for a in rev["versions"][1]["changes"]] == [False, True]
    assert (
        c.post(url + "/comments/" + cid, json={**v, "status": "accepted"}).status_code
        == 409
    )
    assert Image.open(
        io.BytesIO(c.get(url + "/crop/" + cid + "?version=2").content)
    ).getpixel((25, 25)) == (255, 0, 0)
    assert Image.open(io.BytesIO(c.get(url + "/crop/" + cid).content)).getpixel(
        (25, 25)
    ) == (255, 255, 255)
    v["version"] = 2
    assert send("/comments/" + cid, status="open", reply="again")["comments"][0][
        "replies"
    ] == ["again"]
    assert send("/submit")["status"] == "submitted"
    assert send("/comments/" + cid, status="accepted")["status"] == "approved"
    assert not c.get(url + "/feedback").json()["comments"]
    all_fb = c.get(url + "/feedback?include_accepted=1").json()
    assert len(all_fb["comments"]) == 1
    assert all_fb["comments"][0]["status"] == "accepted"
    assert all_fb["comments"][0]["replies"] == ["again"]
    assert c.get("/favicon.ico").status_code == 200
    page_res = c.get(url + "/pages/1/1")
    assert page_res.status_code == 200
    assert page_res.headers.get("cache-control") == "no-store"
    assert (
        TestClient(app, headers=access.headers()).get(url).json()["status"]
        == "approved"
    )


def test_errors(client):
    assert (
        TestClient(app).post("/api/reviews", files={"file": img()}).status_code == 403
    )
    assert (
        client.post(
            "/api/reviews",
            files={"file": img()},
            headers={"origin": "https://bad.example"},
        ).status_code
        == 403
    )
    for name in ["bad.pdf", "bad.png", "bad.txt"]:
        assert (
            client.post("/api/reviews", files={"file": (name, b"oops")}).status_code
            == 422
        )
    assert client.get("/api/reviews").json() == []
    s = post(client, "", img())
    for box in [[1, 2, 3, 4], [0.1, 0.1, 0, 0]]:
        assert (
            client.post(
                "/api/reviews/" + s["id"] + "/comments",
                json={"page": 1, "version": 1, "text": "t", "box": box},
            ).status_code
            == 422
        )


def test_slides(tmp_path, client):
    import shutil

    if not shutil.which("soffice"):
        pytest.skip("needs LibreOffice")
    demo(tmp_path)

    def deck(v):
        return ("deck.pptx", (tmp_path / f"demo-v{v}.pptx").read_bytes())

    s = post(client, "", deck(1))
    path = "/" + s["id"]
    assert (
        client.post(
            "/api/reviews" + path + "/comments",
            json={
                "version": 1,
                "page": 1,
                "box": [0.2, 0.32, 0.15, 0.6],
                "text": "chart",
            },
        ).status_code
        == 200
    )
    fb = client.get("/api/reviews" + path + "/feedback").json()
    matched = fb["comments"][0]["matched_elements"]
    assert matched and matched[0]["kind"] == "pptx_shape"
    assert any(m.get("fill_rgb") == "1C7163" for m in matched), matched
    rev = post(client, path + "/revision", deck(2), 1)
    assert [(x["page"], x["unexpected"]) for x in rev["versions"][-1]["changes"]] == [
        (1, False),
        (3, True),
    ]


def test_long_image_and_delete_comment_and_recording(client):
    # Long image (1000x4200) must preserve height instead of shrinking to 1800px
    im = Image.new("RGB", (1000, 4200), "white")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    s = post(client, "", ("long.png", buf.getvalue()))
    url = "/api/reviews/" + s["id"]
    rendered = Image.open(io.BytesIO(client.get(url + "/pages/1/1").content))
    assert rendered.size == (1000, 4200)

    # Delete open comment works; delete submitted comment returns 409
    c1 = client.post(
        url + "/comments",
        json={"version": 1, "page": 1, "text": "temp", "box": [0.1, 0.1, 0.2, 0.1]},
    ).json()["comments"][0]["id"]
    assert client.delete(url + "/comments/" + c1).status_code == 200
    assert client.get(url).json()["comments"] == []

    # Recording upload + keyframe + submit + feedback
    kf = io.BytesIO()
    Image.new("RGB", (160, 90), "red").save(kf, "PNG")
    rec_res = client.post(
        url + "/recordings",
        data={
            "version": "1",
            "page": "1",
            "duration_ms": "3200",
            "note": "演示修改",
            "transcript": "把这里字体放大一点",
        },
        files=[
            ("file", ("demo.webm", b"WEBM_FAKE_BYTES", "video/webm")),
            ("keyframes", ("kf-0.png", kf.getvalue(), "image/png")),
        ],
    )
    assert rec_res.status_code == 200, rec_res.text
    rec_id = rec_res.json()["recordings"][0]["id"]
    assert client.get(url + "/recordings/" + rec_id).content == b"WEBM_FAKE_BYTES"
    assert client.get(url + "/recordings/" + rec_id + "/keyframes/0").status_code == 200
    assert client.post(url + "/submit", json={"version": 1}).status_code == 200
    fb = client.get(url + "/feedback").json()
    assert len(fb["recordings"]) == 1
    assert fb["recordings"][0]["note"] == "演示修改"
    assert fb["recordings"][0]["transcript"] == "把这里字体放大一点"
    assert len(fb["recordings"][0]["keyframes"]) == 1
    assert client.delete(url + "/recordings/" + rec_id).status_code == 409


def test_pptx_group_chart_table_and_lazy_backfill(client, tmp_path):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    from agentreview import structure

    prs = Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(5.625)
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    # 1. GroupShape with nested child textbox + rectangle
    grp = slide.shapes.add_group_shape()
    child_box = grp.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0.5), Inches(0.5), Inches(2.0), Inches(1.0)
    )
    child_box.text = "Grouped Badge"

    # 2. Native PowerPoint Chart
    chart_data = CategoryChartData()
    chart_data.categories = ["Q1", "Q2", "Q3"]
    chart_data.add_series("Accuracy", (72.5, 84.0, 91.2))
    chart_shape = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(3.2),
        Inches(0.5),
        Inches(3.5),
        Inches(2.5),
        chart_data,
    )
    chart_shape.chart.has_title = True
    chart_shape.chart.chart_title.text_frame.text = "Accuracy Trend"

    # 3. Native PowerPoint Table
    tbl_shape = slide.shapes.add_table(
        2, 2, Inches(0.5), Inches(3.2), Inches(4.0), Inches(1.5)
    )
    tbl_shape.table.cell(0, 0).text = "Model"
    tbl_shape.table.cell(0, 1).text = "Score"
    tbl_shape.table.cell(1, 0).text = "Ours"
    tbl_shape.table.cell(1, 1).text = "94.1"

    buf = io.BytesIO()
    prs.save(buf)
    pptx_bytes = buf.getvalue()

    pages = structure.extract_pptx(pptx_bytes)
    elems = pages[1]

    # Group child matched by slide-space box
    grp_hits = structure.match_elements(elems, [0.04, 0.08, 0.22, 0.20])
    assert any(
        m.get("in_group")
        and m.get("text") == "Grouped Badge"
        and len(m["shape_path"]) == 2
        for m in grp_hits
    ), grp_hits

    # Chart matched with title, categories, series
    chart_hits = structure.match_elements(elems, [0.30, 0.08, 0.38, 0.46])
    chart_match = next((m for m in chart_hits if m.get("chart")), None)
    assert chart_match is not None, chart_hits
    assert chart_match["chart"]["title"] == "Accuracy Trend"
    assert chart_match["chart"]["categories"] == ["Q1", "Q2", "Q3"]
    assert chart_match["chart"]["series"][0]["name"] == "Accuracy"

    # Table matched with preview
    tbl_hits = structure.match_elements(elems, [0.04, 0.55, 0.42, 0.30])
    tbl_match = next((m for m in tbl_hits if m.get("table")), None)
    assert tbl_match is not None, tbl_hits
    assert tbl_match["table"]["rows"] == 2
    assert "94.1" in tbl_match["text"]


def test_install_and_status(tmp_path, monkeypatch):
    import json

    from agentreview import install as installer

    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path))
    # Pre-seed existing claude.json to verify non-destructive merge
    (tmp_path / ".claude.json").write_text(
        json.dumps({"existingKey": True, "mcpServers": {"other": {"command": "x"}}}),
        encoding="utf-8",
    )

    dry = installer.install(target="all", dry_run=True)
    assert dry["dry_run"] is True
    assert not (tmp_path / ".agents/skills/agentreview/SKILL.md").exists()

    res = installer.install(target="all", dry_run=False)
    assert any(a["changed"] for a in res["actions"])
    assert (tmp_path / ".agents/skills/agentreview/SKILL.md").exists()
    assert (tmp_path / ".claude/skills/agentreview/SKILL.md").exists()
    claude_data = json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8"))
    assert claude_data["existingKey"] is True
    assert "other" in claude_data["mcpServers"]
    assert claude_data["mcpServers"]["agentreview"]["args"] == ["mcp"]
    codex_toml = (tmp_path / ".codex/config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.agentreview]" in codex_toml

    # Second run is idempotent
    res2 = installer.install(target="all", dry_run=False)
    assert all(not a["changed"] for a in res2["actions"])

    st = installer.status(port=19999)
    assert st["integrations"]["agents_skill"] is True
    assert st["integrations"]["claude_skill"] is True
    assert st["integrations"]["claude_mcp"] is True
    assert st["integrations"]["codex_mcp"] is True
    for host, cfg in (
        ("gemini", ".gemini/settings.json"),
        ("cursor", ".cursor/mcp.json"),
    ):
        assert st["integrations"][host + "_mcp"]
        assert json.loads((tmp_path / cfg).read_text())["mcpServers"]["agentreview"][
            "args"
        ] == ["mcp"]
    assert (
        "linked=true" in (tmp_path / ".claude/skills/agentreview/SKILL.md").read_text()
    )


def test_invalid_settings_preserved(tmp_path, monkeypatch):
    from agentreview import install as installer

    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path))
    settings = tmp_path / ".gemini/settings.json"
    settings.parent.mkdir()
    settings.write_text("{invalid")
    with pytest.raises(ValueError):
        installer.install(target="gemini")
    assert settings.read_text() == "{invalid"


def test_docx_and_html_structure(client):
    import shutil
    import zipfile

    if shutil.which("soffice"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                "</Types>",
            )
            zf.writestr(
                "_rels/.rels",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                "</Relationships>",
            )
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Quarterly Revenue Summary 2026</w:t></w:r></w:p></w:body>"
                "</w:document>",
            )
        s = post(client, "", ("report.docx", buf.getvalue()))
        url = "/api/reviews/" + s["id"]
        client.post(
            url + "/comments",
            json={
                "version": 1,
                "page": 1,
                "text": "fix title",
                "box": [0.0, 0.0, 1.0, 0.4],
            },
        ).raise_for_status()
        fb = client.get(url + "/feedback").json()
        assert "Quarterly Revenue" in fb["comments"][0].get("matched_text", ""), fb

    html_doc = (
        b"<!doctype html><html><body style='padding:40px;font-family:sans-serif'>"
        b"<h1 id='report-title'>Model Benchmark Report</h1>"
        b"<p id='summary'>Latency dropped by 42 percent.</p>"
        b"</body></html>"
    )
    hs = post(client, "", ("report.html", html_doc))
    hurl = "/api/reviews/" + hs["id"]
    el_res = client.get(hurl + "/elements/1/1")
    assert el_res.status_code == 200
    assert el_res.headers.get("cache-control") == "no-store"
    assert any(e.get("selector") == "#report-title" for e in el_res.json())
    client.post(
        hurl + "/comments",
        json={
            "version": 1,
            "page": 1,
            "text": "highlight",
            "box": [0.0, 0.0, 0.9, 0.5],
        },
    ).raise_for_status()
    hfb = client.get(hurl + "/feedback").json()
    elems = hfb["comments"][0]["matched_elements"]
    assert any(e.get("selector") == "#report-title" for e in elems), elems
    assert "Model Benchmark Report" in hfb["comments"][0].get("matched_text", "")


def test_page_deletion_and_stale_revision(client):
    c = client
    pdf = io.BytesIO()
    sheet = Image.new("RGB", (150, 100), "white")
    sheet.save(pdf, "PDF", save_all=True, append_images=[sheet])
    s = post(c, "", ("pair.pdf", pdf.getvalue()))
    url = "/" + s["id"]
    update = post(c, url + "/revision", img("PDF"), 1)
    assert update["versions"][-1]["changes"][-1] == {
        "page": 2,
        "unexpected": True,
        "box": [0, 0, 1, 1],
    }
    assert (
        c.post(
            "/api/reviews" + url + "/revision",
            files={"file": img()},
            data={"version": 1},
        ).status_code
        == 409
    )
    assert c.get("/api/reviews" + url + "/pages/1/2").status_code == 200
    assert c.get("/api/reviews" + url + "/pages/2/2").status_code == 404


def test_no_changes_and_version_conflict(client):
    from concurrent.futures import ThreadPoolExecutor

    s = post(client, "", img())
    url = "/api/reviews/" + s["id"]

    def revise(_):
        return client.post(
            url + "/revision", data={"version": 1}, files={"file": img()}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(revise, [0, 1])) == [200, 409]
    assert client.get(url).json()["versions"][-1]["changes"] == []


def test_skill_only_install(tmp_path, monkeypatch):
    from agentreview import install as installer

    monkeypatch.setenv("AGENTREVIEW_CONFIG_HOME", str(tmp_path))
    for client in (".codex", ".claude", ".gemini", ".cursor"):
        (tmp_path / client).mkdir()
    result = installer.install(target="skill")
    assert [entry["action"] for entry in result["actions"]] == ["skill"]
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [
        tmp_path / ".agents/skills/agentreview/SKILL.md"
    ]

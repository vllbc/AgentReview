"""Location provenance and privacy across different project roots."""

import base64
import io
import json

import pytest
from PIL import Image

from agentreview import agents, client, desktop, locate, messages, privacy, server


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("T3CODE_THREAD_ID", raising=False)
    root = tmp_path / "checkout"
    (root / "src").mkdir(parents=True)
    (root / "src/Button.tsx").write_text(
        "export function Button(){\n  return <button>试用</button>\n}\n"
    )
    return root


def test_only_existing_project_coordinates_receive_project_label(project, tmp_path):
    frame = {
        "name": "Button",
        "file": "src/Button.tsx?secret=abc",
        "line": 2,
        "column": 5,
    }
    verified = locate.component_location(frame, project)
    assert verified == {
        "name": "Button",
        "file": "src/Button.tsx",
        "line": 2,
        "column": 5,
        "source": "project",
    }
    assert locate.component_location(frame)["source"] == "page"
    absolute = str(project / "src/Button.tsx")
    assert locate.component_location(dict(frame, file=absolute), project) == verified
    assert (
        locate.component_location(
            dict(frame, file="webpack:///./src/Button.tsx"), project
        )
        == verified
    )
    for params in [
        {"file": "missing.tsx"},
        {"file": "/Users/private/src/Button.tsx"},
        {"line": 12},
        {"column": 200},
    ]:
        info = locate.component_location(dict(frame, **params), project)
        assert info["source"] == "page" and "private" not in info["file"]
    assert (
        locate.component_location(dict(frame, file="../outside.tsx"), project)["source"]
        == "component"
    )
    assert (
        locate.component_location(dict(frame, line=True), project)["source"]
        == "component"
    )
    external = tmp_path / "Outside.tsx"
    external.write_text("export const outside='private'\nlocalOnly\n")
    (project / "src/Symlink.tsx").symlink_to(external)
    assert (
        locate.component_location(dict(frame, file="src/Symlink.tsx"), project)[
            "source"
        ]
        == "page"
    )
    text = messages.web_markdown(
        "r", "b", [{"component_stack": [verified, locate.component_location(frame)]}]
    )
    assert "项目内行列已核对" in text and "页面提供，未核对" in text


@pytest.mark.parametrize("fallback", [True, False])
def test_lookup_reads_only_local_ui_files(project, monkeypatch, fallback):
    if fallback:
        monkeypatch.setattr(locate.shutil, "which", lambda _: None)
    private = project.parent / "External.tsx"
    private.write_text("dont-collect-private")
    (project / "leak.tsx").symlink_to(private)
    (project / "notes.txt").write_text("dont-collect-private")
    (project / "src/.hidden.tsx").write_text("dont-collect-private")
    assert (
        locate.locate_source(
            project, ocr_text="dont-collect-private", document=str(private)
        )
        == []
    )
    assert locate.locate_source(project, ocr_text="试用")[0]["source"] == "candidate"
    candidates = locate.checked_candidates(
        project,
        [
            {"path": "src/Button.tsx", "line": 2, "snippet": "stale"},
            {"path": "../External.tsx", "line": 1},
            {"path": "leak.tsx", "line": 1},
        ],
    )
    assert (
        len(candidates) == 1
        and "试用" in candidates[0]["snippet"]
        and "stale" not in candidates[0]["snippet"]
    )


def test_queue_target_cannot_enrich_from_another_project(project, monkeypatch):
    monkeypatch.setattr(
        agents,
        "settings",
        lambda: {"agent": "t3", "session_id": "new", "project": str(project)},
    )
    monkeypatch.setattr(agents, "check", lambda tid: None)
    monkeypatch.setattr(agents, "deliver_with_reason", lambda *args: ("sent", None))
    data = io.BytesIO()
    Image.new("RGB", (40, 40), "blue").save(data, "PNG")
    shot = {
        "target": "previous",
        "text": "check",
        "png": base64.b64encode(data.getvalue()).decode(),
        "source_candidates": [
            {"path": "src/Button.tsx", "line": 2, "snippet": "unconfirmed"}
        ],
        "source_project": str(project),
        "ocr_text": "试用",
    }
    result = desktop.send(shot, "previous")
    assert "Button.tsx" not in result["markdown"]
    assert "source_candidates" not in server.feedback(result["id"])["comments"][0]
    assert client.history()["items"][0]["entries"][0]["source_label"] == "仅画面"


def test_auto_context_removes_private_url_parts_and_optional_logs():
    raw = "https://alice:xyz@example.org/invite/opaque-value?anything=private#anchor"
    assert privacy.safe_url(raw) == "https://example.org/invite/[REDACTED]"
    assert privacy.safe_url("https://example.org/user/hello%40example.org").endswith(
        "/[REDACTED]"
    )
    for value in [
        'password="hunter42"',
        "Authorization: Bearer hunter42",
        '{"apiKey":"hunter42"}',
        "POST /path?value=hunter42",
        "Cookie: a=hunter42",
        "https://demo.org/test?key=hunter42",
    ]:
        assert "hunter42" not in privacy.diagnostic(value)
    assert json.loads(json.dumps(privacy.clean({"text": "normal words"}))) == {
        "text": "normal words"
    }


def test_svg_structure_is_bounded_and_transformed(tmp_path):
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
      <g transform="translate(20 10) scale(2)">
        <rect id="card" x="10" y="10" width="40" height="20"/>
        <text x="12" y="48" font-size="10">表格</text>
        <path d="M 0 0 L 5 5 L 0 10 Z"/>
      </g>
      <script>secret()</script>
    </svg>""".encode()
    pages = __import__("agentreview.structure", fromlist=["extract_svg"]).extract_svg(
        svg
    )
    assert pages[1][0]["id"] == "card"
    assert pages[1][0]["box"] == [0.2, 0.3, 0.4, 0.4]
    assert any(e.get("text") == "表格" for e in pages[1])
    assert all(e["tag"] != "script" for e in pages[1])
    assert (
        __import__(
            "agentreview.structure", fromlist=["extract_document_structure_light"]
        ).extract_document_structure_light("x.svg", svg)
        == pages
    )


def test_docx_table_rows_are_separate(tmp_path):
    from zipfile import ZIP_DEFLATED, ZipFile

    data = b"""<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"""
    import io

    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", data)
    blocks = __import__(
        "agentreview.structure", fromlist=["extract_docx_paragraphs"]
    ).extract_docx_paragraphs(buf.getvalue())
    assert {
        (b.get("table_row"), b.get("table_col")) for b in blocks if b.get("table_row")
    } == {(1, 1), (1, 2)}

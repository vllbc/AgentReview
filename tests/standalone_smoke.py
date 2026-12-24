"""Smoke-test a moved or mounted app with no developer tools, external Python or user sessions."""

import argparse
import json
import os
import platform
import plistlib
import socket
import subprocess
import tempfile
import time
from pathlib import Path

PROBE = """
import asyncio, base64, importlib.util, io, json, os, platform, sys, sysconfig, uuid
from pathlib import Path
from PIL import Image
from agentreview import access, cli, install, updater, standalone
from agentreview import render, structure
from agentreview.standalone import app_path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

app = Path(sys.argv[1]).resolve()
version = sys.argv[2]
assert app == app_path() and standalone.selected_python(app) is None
assert updater.current_version() == version and updater.detect_install()['install_kind'] == 'standalone'
assert Path(install._executable_path()) == app/'Contents/Helpers/agentreview'
assert install._skill_source().is_relative_to(app)
assert Path(sysconfig.get_config_var("BINDIR")).is_relative_to(app)
assert not any(importlib.util.find_spec(mod) for mod in ('pytest','playwright','pptx','pypdfium2'))
assert sys.flags.isolated and sys.dont_write_bytecode
assert Path(sys.executable).resolve().is_relative_to(app)
assert all(not s or Path(s).is_relative_to(app) for s in sys.path), sys.path
samples = Path(sys.argv[3])
raw=(samples/'sample-paper.pdf').read_bytes()
images,pages=render.render_document("sample.pdf",raw)
assert len(images)==1 and max(images[0].size)==1800
match=structure.match_ocr_to_document(pages,'项目背景与目标')
assert match['page']==1 and match['matched_elements'][0]['box']
assert structure.match_ocr_to_document(structure.extract_document_structure_light("sample.pdf",raw),
                                       '项目背景与目标')['page']==1
deck=structure.extract_document_structure_light("sample.pptx",(samples/'sample-complex.pptx').read_bytes())
chart=structure.match_ocr_to_document(deck,'版本迭代吞吐趋势')
assert chart['matched_elements'][0]['shape_path']==[3]
brief=structure.extract_document_structure_light("sample.docx",(samples/'sample-brief.docx').read_bytes())
assert structure.match_ocr_to_document(brief,'核心交付物')['matched_elements'][0]['table_col']==2
png=io.BytesIO()
Image.new('RGB',(96,72),'teal').save(png, 'PNG')
job={'request_id':uuid.uuid4().hex,'manual_only':True, 'copy_markdown':True,
     'items':[{'png':base64.b64encode(png.getvalue()).decode(),'text':'移动后运行','target':''}]}
with access.client(cli.PORT) as http:
    health=http.get('/api/health').raise_for_status().json()
    assert health['version']==version
    def rpc(body):
        res=http.post('/api/client/rpc', json=body).raise_for_status().json()
        assert 'error' not in res, res
        return res
    first=rpc(job)
    assert first['delivery']=='local' and '移动后运行' in first['markdown']
    duplicate=rpc(job)
    assert duplicate['recovered'] and duplicate['batch']==first['batch']
    assert len(rpc({'client':'history'})['items'])==1
    assert not rpc({'client':'catalog','manual_only':True})['extras']['docs']
async def verify_mcp():
    params=StdioServerParameters(command='/usr/bin/arch',args=['-'+platform.machine(),install._executable_path(),'mcp'],
                                 env=dict(os.environ))
    async with stdio_client(params) as io_streams, ClientSession(*io_streams) as session:
        await session.initialize()
        feedback=await session.call_tool('review_get_feedback', {'id':first['id']})
        assert not feedback.isError and feedback.structuredContent['comments'][0]['text']=='移动后运行'
        assert feedback.structuredContent['batch']==first['batch']
asyncio.run(verify_mcp())
assert cli._stop_outdated_server(cli.PORT,expected=health)
print(json.dumps({'arch':platform.machine(),'version':version,'recovered':True,'mcp':True,'pdf':True,'office':True}))
"""

STOP = """
from agentreview import cli
cli._stop_outdated_server(cli.PORT)
"""


def check_extensions(run, isolated, env, uv):
    """Opt-in real installs in the disposable profile, through the same bridge as Settings."""
    session = [*isolated, "-m", "agentreview.standalone", "desktop"]
    install_env = {**env, "PATH": str(uv.parent) + ":" + env["PATH"]}
    for key in ("UV_CACHE_DIR", "UV_OFFLINE"):
        if key in os.environ:
            install_env[key] = os.environ[key]

    def service():
        result = run(
            [
                *isolated,
                "-c",
                """
import json
from agentreview import access, cli
with access.client(cli.PORT) as client:
    health = client.get('/api/health').raise_for_status().json()
    def rpc(name):
        return client.post('/api/client/rpc',json={'client':name,'manual_only':True}).raise_for_status().json()
    assert len(rpc('history')['items']) == 1
    print(json.dumps([health['instance'],rpc('catalog')['extras']]))
""",
            ]
        )
        return json.loads(result)

    assert "error" not in json.loads(run(session, '{"bootstrap":true}'))
    instance, state = service()
    assert not state["web"] and not state["docs"]
    for name in ("docs", "web", "docs"):
        response = json.loads(
            run(
                session,
                json.dumps({"client": "install_extras", "extra": name}),
                env=install_env,
                timeout=1020,
            )
        )
        assert response.get("ok"), response
        following, updated = service()
        assert updated[name] and all(updated[k] for k in ("web", "docs") if state[k])
        assert response["already_installed"] == state[name] == (instance == following)
        instance, state = following, updated
    # Simulate an interrupted environment repair. The next boot must still
    # provide the core, with the same history, even if an extra lost a file.
    root = Path(env["AGENTREVIEW_HOME"]) / "extensions"
    (active,) = root.glob("*/active.json")
    folder = active.parent / json.loads(active.read_text())["env"]
    assert folder.resolve().is_relative_to(root.resolve())
    (folder / "lib/python3.13/site-packages/playwright/__init__.py").unlink()
    assert "error" not in json.loads(run(session, '{"bootstrap":true}'))
    recovered, state = service()
    assert recovered != instance and not state["docs"] and not state["web"]


def verify_app(bundle, *, both=False, launch_check=False, extensions_uv=None):
    contents = bundle / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert "ARPythonPath" not in info and info["ARStandalone"]
    manifest = json.loads((contents / "Resources/Runtime/manifest.json").read_text())
    assert sorted(manifest["arches"]) == ["arm64", "x86_64"]
    assert manifest["version"] == info["CFBundleShortVersionString"]
    helper = contents / "Helpers/agentreview"
    assert b"/agentreview/Client.h" not in (contents / "MacOS/AgentReview").read_bytes()
    assert (contents / "Resources/brands/codex.png").is_file()
    codesign = ["/usr/bin/codesign", "--verify", "--strict", "--deep", str(bundle)]
    subprocess.run(codesign, check=True, timeout=30)
    for executable in [
        helper,
        helper.with_name("agentreview-pdf"),
        contents / "MacOS/AgentReview",
    ]:
        subprocess.run(
            ["/usr/bin/lipo", str(executable), "-verify_arch", "arm64", "x86_64"],
            check=True,
        )
    for arch in manifest["arches"]:
        python = contents / f"Resources/Runtime/{arch}/bin/python3"
        subprocess.run(["/usr/bin/lipo", str(python), "-verify_arch", arch], check=True)
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", str(python)], check=True
        )
        if arch != platform.machine() and not both:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            home = Path(tmp)
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": tmp,
                "CFFIXED_USER_HOME": tmp,
                "AGENTREVIEW_HOME": str(home / "data"),
                "AGENTREVIEW_CONFIG_HOME": str(home / "config"),
                "AGENTREVIEW_NO_NATIVE_OPEN": "1",
                "AGENTREVIEW_PORT": str(port),
                "LC_ALL": "en_US.UTF-8",
            }

            def run(args, input_text="", env=env, tmp=tmp, timeout=60):
                result = subprocess.run(
                    args,
                    text=True,
                    input=input_text,
                    capture_output=True,
                    timeout=timeout,
                    env=env,
                    cwd=tmp,
                    check=False,
                )
                if result.returncode:
                    raise RuntimeError(
                        f"{result.returncode} {result.stderr[-1500:]} {result.stdout[-400:]}"
                    )
                return result.stdout

            isolated = [str(python), "-I", "-B"]
            try:
                start = time.monotonic()
                boot = json.loads(
                    run(
                        [*isolated, "-m", "agentreview.standalone", "desktop"],
                        '{"bootstrap":true}',
                    )
                )
                assert boot.get("first_run") and not boot.get("target"), boot
                elapsed = round(time.monotonic() - start, 2)
                samples = Path(__file__).resolve().parents[1] / "examples"
                result = json.loads(
                    run(
                        [
                            *isolated,
                            "-c",
                            PROBE,
                            str(bundle),
                            manifest["version"],
                            str(samples),
                        ]
                    )
                )
                assert result["arch"] == arch
                assert (
                    run(["/usr/bin/arch", "-" + arch, str(helper), "--version"]).strip()
                    == manifest["version"]
                )
                if launch_check and arch == platform.machine():
                    report = home / "native-check.json"
                    cmd = ["/usr/bin/open", "-W", "-n", "-g", str(bundle)]
                    for key in (
                        "AGENTREVIEW_HOME",
                        "AGENTREVIEW_CONFIG_HOME",
                        "AGENTREVIEW_PORT",
                    ):
                        cmd.extend(["--env", f"{key}={env[key]}"])
                    run([*cmd, "--args", "--check-out", str(report)])
                    result["appkit"] = json.loads(report.read_text())["backend"]
                    assert result["appkit"] is True
                if extensions_uv and arch == platform.machine():
                    check_extensions(run, isolated, env, extensions_uv)
                    result["extensions_and_fallback"] = True
                print(
                    json.dumps(
                        {**result, "startup_seconds": elapsed, "standalone_cli": True}
                    ),
                    flush=True,
                )
            finally:
                if (home / "data" / f"service-{port}.path").exists():
                    run([*isolated, "-c", STOP])
    assert not list(bundle.rglob("__pycache__")), "runtime writes to the signed bundle"
    subprocess.run(codesign, check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument(
        "--both",
        action="store_true",
        help="Exercise both runtimes on Apple Silicon with Rosetta",
    )
    parser.add_argument(
        "--launch-check",
        action="store_true",
        help="Verify the native app via LaunchServices in a GUI session",
    )
    parser.add_argument(
        "--extensions-uv",
        type=Path,
        help="Also install docs and web with this uv executable. Requires network or a warm cache.",
    )
    args = parser.parse_args()
    uv = args.extensions_uv.absolute() if args.extensions_uv else None
    if uv and (uv.name != "uv" or not os.access(uv, os.X_OK)):
        parser.error("--extensions-uv must point to the uv executable")
    verify_app(
        args.app.resolve(),
        both=args.both,
        launch_check=args.launch_check,
        extensions_uv=uv,
    )

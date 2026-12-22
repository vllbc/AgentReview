"""macOS menu bar client. The native helper sends only confirmed selections via stdin."""

import base64
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import UploadFile
from PIL import Image, ImageDraw
from starlette.datastructures import Headers

from . import agents, live, locate, messages, updater, vision_opt
from .cli import ensure_server
from .server import Submission, add_recording, db, get, maybe_auto_prune, save, submit


def _sanitize_url(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        u = urlsplit(raw.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    netloc = f"{host}:{u.port}" if u.port else host
    return urlunsplit((u.scheme, netloc, u.path, "", ""))[:500]


def _sanitize_element(raw):
    if not isinstance(raw, dict):
        return None
    out = {}
    for k in ("role", "subrole", "title", "text", "description", "dom_id"):
        v = raw.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:200]
    classes = raw.get("dom_classes")
    if isinstance(classes, list):
        clean_cls = [
            c.strip()[:60] for c in classes if isinstance(c, str) and c.strip()
        ]
        if clean_cls:
            out["dom_classes"] = clean_cls[:8]
    ancestors = raw.get("ancestor_path")
    if isinstance(ancestors, list):
        clean_anc = [
            a.strip()[:80] for a in ancestors if isinstance(a, str) and a.strip()
        ]
        if clean_anc:
            out["ancestor_path"] = clean_anc[:6]
    return out or None


def _probe_duration_sec(video_path: Path, fallback_ms: int = 0) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        with suppress(OSError, ValueError, subprocess.SubprocessError):
            res = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(video_path),
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                val = float(res.stdout.strip())
                if val > 0:
                    return val
    return max(0.5, float(fallback_ms or 0) / 1000.0)


def _attach_recording(rid: str, entry: dict):
    src = Path(entry["video_path"])
    if not src.is_file():
        raise ValueError("录制文件不存在")
    video_path = src
    mime = "video/quicktime"
    keyframes_bytes: list[bytes] = []
    ffmpeg = shutil.which("ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if ffmpeg:
            mp4_out = tmp_dir / "clip.mp4"
            conv = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(src),
                    "-vf",
                    "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(mp4_out),
                ],
                capture_output=True,
                check=False,
                timeout=30,
            )
            if (
                conv.returncode == 0
                and mp4_out.is_file()
                and mp4_out.stat().st_size > 512
            ):
                video_path = mp4_out
                mime = "video/mp4"
            dur = _probe_duration_sec(video_path, int(entry.get("duration_ms") or 0))
            if dur <= 1.2:
                stamps = [0.0]
            elif dur <= 3.5:
                stamps = [0.1, dur * 0.5, max(0.2, dur - 0.15)]
            else:
                stamps = [
                    0.15,
                    dur * 0.33,
                    dur * 0.66,
                    max(0.2, dur - 0.2),
                ]
            for idx, ts in enumerate(stamps):
                kf_file = tmp_dir / f"kf-{idx:02d}.png"
                subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-ss",
                        f"{ts:.2f}",
                        "-i",
                        str(video_path),
                        "-vf",
                        "scale='min(1280,iw)':-2",
                        "-frames:v",
                        "1",
                        str(kf_file),
                    ],
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                if kf_file.is_file() and kf_file.stat().st_size > 100:
                    keyframes_bytes.append(kf_file.read_bytes())
        if keyframes_bytes:
            keyframes_bytes, kf_stats = vision_opt.dedup_keyframes(keyframes_bytes)
            vision_opt.record_token_savings(keyframe_saved=kf_stats.get("tokens_saved", 0))
        video_bytes = video_path.read_bytes()
        if not video_bytes or len(video_bytes) > 50 * 1024 * 1024:
            raise ValueError("录制文件过大或为空")
        # Ensure the review has at least 1 page thumbnail so it renders cleanly in Web UI
        page_num = 1
        with db(True) as con:
            s = get(con, rid)
            if s["versions"][0]["pages"] == 0 and keyframes_bytes:
                s["versions"][0]["pages"] = 1
                con.execute(
                    "INSERT INTO images VALUES(?,?,?,?)",
                    (rid, 1, 1, keyframes_bytes[0]),
                )
                save(con, s)
            page_num = max(1, s["versions"][0]["pages"])
        kf_uploads = [
            UploadFile(filename=f"kf-{i}.png", file=io.BytesIO(kb))
            for i, kb in enumerate(keyframes_bytes)
        ]
        note_parts = []
        if entry.get("application"):
            note_parts.append(f"[{str(entry['application'])[:80]}]")
        safe_url = _sanitize_url(entry.get("url"))
        if safe_url:
            note_parts.append(safe_url)
        elif entry.get("window"):
            note_parts.append(str(entry["window"])[:160])
        user_note = (entry.get("text") or "").strip()
        if user_note:
            note_parts.append(user_note)
        note = " ".join(note_parts)[:4000]
        saved = add_recording(
            rid,
            file=UploadFile(
                filename="recording.mp4" if mime == "video/mp4" else "recording.mov",
                file=io.BytesIO(video_bytes),
                headers=Headers({"content-type": mime}),
            ),
            version=1,
            page=page_num,
            duration_ms=int(entry.get("duration_ms") or 0),
            note=note,
            transcript="",
            keyframes=kf_uploads,
        )
        recs = saved.get("recordings") or []
        return recs[-1] if recs else None


def _clean_rect(raw, length=4):
    if not isinstance(raw, (list, tuple)) or len(raw) != length:
        return None
    try:
        return [round(float(v), 4) for v in raw]
    except (TypeError, ValueError):
        return None


def send(data, tid):
    entries = data.get("items") if isinstance(data.get("items"), list) else [data]
    if not entries:
        raise ValueError("没有待提交的批注")

    # The native queue may outlive the destination selected in the menu.
    # Never silently send a mixed batch to the last selected conversation.
    if any("target" in e and (e["target"] or None) != tid for e in entries):
        tid = None
    apps = [
        str(e.get("application")).strip()[:80]
        for e in entries
        if isinstance(e.get("application"), str) and e.get("application").strip()
    ]
    unique_apps = list(dict.fromkeys(apps))
    session_name = f"Desktop · {unique_apps[0]}" if len(unique_apps) == 1 else "Desktop"
    rid = live.create_session(session_name, tid, "desktop")
    crop_dir = agents.home() / "artifacts" / rid / "crops"
    rich_entries: list[dict] = []
    total_vision_saved = 0
    total_locator_saved = 0
    active_project = data.get("project") or data.get("folder")
    if not active_project:
        from . import client as _client

        first_doc = next(
            (e.get("document") for e in entries if isinstance(e.get("document"), str)),
            None,
        )
        active_project = _client.resolve_active_project(document=first_doc)

    for idx, entry in enumerate(entries, 1):
        safe_url = _sanitize_url(entry.get("url"))
        meta = {
            "text": (entry.get("text") or "").strip()[:4000],
            "application": str(entry.get("application") or "").strip()[:100] or None,
            "window": str(entry.get("window") or "").strip()[:200] or None,
            "document": str(entry.get("document") or "").strip()[:500] or None,
            "url": safe_url,
        }
        if entry.get("video_path"):
            rec = _attach_recording(rid, entry)
            if rec:
                meta["video_file_path"] = rec.get("path")
                meta["keyframe_paths"] = rec.get("keyframe_paths") or []
            rich_entries.append(meta)
            continue
        text = meta["text"]
        if not 0 < len(text) <= 4000:
            raise ValueError("请填写 1 至 4000 字批注")
        raw = base64.b64decode(entry["png"], validate=True)
        png_bytes, opt_info = vision_opt.optimize_image_for_ai(
            raw, orig_size=entry.get("orig_size")
        )
        total_vision_saved += int(opt_info.get("tokens_saved") or 0)
        crop_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        crop_file = crop_dir / f"crop-{idx}.png"
        crop_file.write_bytes(png_bytes)

        raw_before_file = None
        if isinstance(entry.get("raw_png"), str) and entry["raw_png"]:
            with suppress(ValueError, OSError):
                raw_before_bytes = base64.b64decode(entry["raw_png"], validate=True)
                raw_opt, _ = vision_opt.optimize_image_for_ai(
                    raw_before_bytes, orig_size=entry.get("orig_size")
                )
                raw_before_file = crop_dir / f"raw-{idx}.png"
                raw_before_file.write_bytes(raw_opt)

        item: dict = {}
        for k, limit in (
            ("application", 100),
            ("bundle_id", 160),
            ("window", 200),
            ("document", 500),
            ("kind", 40),
            ("ocr_text", 600),
            ("cursor_hex", 16),
        ):
            v = entry.get(k)
            if isinstance(v, str) and v.strip():
                val = v.strip()[:limit]
                if k == "ocr_text":
                    val = messages.redact_secrets(val)
                item[k] = val
        if safe_url:
            item["url"] = messages.redact_secrets(safe_url)
        for rk in ("screen_rect", "window_rect", "relative_box"):
            rect = _clean_rect(entry.get(rk))
            if rect:
                item[rk] = rect
        size_pt = _clean_rect(entry.get("size_pt"), length=2)
        if size_pt and size_pt[0] > 0 and size_pt[1] > 0:
            item["size_pt"] = size_pt
        if isinstance(entry.get("scale"), (int, float)) and 0.5 <= float(entry["scale"]) <= 4.0:
            item["scale"] = round(float(entry["scale"]), 2)
        if entry.get("appearance") in ("dark", "light"):
            item["appearance"] = entry["appearance"]
        elem = _sanitize_element(entry.get("element"))
        if elem:
            item["element"] = elem
        proj_dir = entry.get("project") or active_project
        src_cands = entry.get("source_candidates")
        src_proj = entry.get("source_project")
        if src_proj and proj_dir and str(src_proj) != str(proj_dir):
            src_cands = None
        if not isinstance(src_cands, list) and proj_dir:
            src_cands = locate.locate_source(
                proj_dir,
                url=item.get("url"),
                element=elem,
                ocr_text=item.get("ocr_text"),
                document=item.get("document"),
                limit=3,
            )
        if isinstance(src_cands, list) and src_cands:
            clean_cands = [
                {
                    "path": str(c.get("path", ""))[:260],
                    "line": int(c.get("line") or 1),
                    "confidence": float(c.get("confidence") or 0),
                    "reasons": [str(r)[:60] for r in (c.get("reasons") or [])[:3]],
                    "snippet": str(c.get("snippet", ""))[:600],
                }
                for c in src_cands[:3]
                if isinstance(c, dict) and c.get("path")
            ]
            if clean_cands:
                item["source_candidates"] = clean_cands
                if clean_cands[0]["confidence"] >= 0.68:
                    total_locator_saved += 1800
        item["crop_path"] = str(crop_file)
        if raw_before_file:
            item["raw_before_path"] = str(raw_before_file)
        item["vision_opt"] = {
            "mode": opt_info["mode"],
            "ai_size": opt_info["ai_size"],
            "tokens_saved": opt_info["tokens_saved"],
        }
        item.update(type="desktop", box=[0, 0, 1, 1])
        live.annotate(rid, item, text, png_bytes)
        meta.update(
            element=elem,
            ocr_text=item.get("ocr_text"),
            cursor_hex=item.get("cursor_hex"),
            relative_box=item.get("relative_box"),
            size_pt=item.get("size_pt"),
            scale=item.get("scale"),
            appearance=item.get("appearance"),
            source_candidates=item.get("source_candidates"),
            crop_path=str(crop_file),
        )
        rich_entries.append(meta)

    vision_opt.record_token_savings(
        vision_saved=total_vision_saved, locator_saved=total_locator_saved
    )
    state = submit(rid, Submission(version=1, notify=bool(tid)))
    for entry in entries:
        if entry.get("video_path"):
            Path(entry["video_path"]).unlink(missing_ok=True)
    out = {
        "id": rid,
        "batch": state["batch"],
        "count": len(entries),
        "delivery": state.get("delivery", "local"),
        "tokens_saved": total_vision_saved + total_locator_saved,
        "message": messages.desktop_message(rid, state["batch"]),
        "markdown": messages.desktop_markdown(rid, state["batch"], rich_entries),
    }
    if state.get("delivery_error"):
        out["delivery_error"] = state["delivery_error"]
    return out


def _render_app_icon(size: int) -> Image.Image:
    """Draw a crisp macOS squircle app icon matching the AgentReview brand."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    pad = int(size * 0.08)
    box = (pad, pad, size - pad, size - pad)
    radius = int((size - 2 * pad) * 0.225)

    draw.rounded_rectangle(box, radius=radius, fill=(20, 24, 38, 255))
    inset = max(1, size // 128)
    inner = (pad + inset, pad + inset, size - pad - inset, size - pad - inset)
    draw.rounded_rectangle(
        inner,
        radius=max(2, radius - 1),
        outline=(99, 130, 246, 70),
        width=max(1, size // 64),
    )

    d_l = int(size * 0.27)
    d_t = int(size * 0.22)
    d_r = int(size * 0.71)
    d_b = int(size * 0.78)
    draw.rounded_rectangle(
        (d_l, d_t, d_r, d_b),
        radius=max(3, int(size * 0.065)),
        fill=(255, 255, 255, 250),
    )

    lw = max(2, int(size * 0.042))
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.33), int(size * 0.62), int(size * 0.33) + lw),
        radius=lw // 2,
        fill=(24, 24, 27, 220),
    )
    draw.rounded_rectangle(
        (int(size * 0.34), int(size * 0.43), int(size * 0.56), int(size * 0.43) + lw),
        radius=lw // 2,
        fill=(148, 163, 184, 210),
    )
    bar_y = int(size * 0.69)
    bars = [
        (0.35, 0.56, (203, 213, 225, 255)),
        (0.45, 0.51, (37, 99, 235, 255)),
        (0.55, 0.59, (203, 213, 225, 255)),
    ]
    bw = max(2, int(size * 0.072))
    for bx_f, bt_f, col in bars:
        bx = int(size * bx_f)
        bt = int(size * bt_f)
        draw.rounded_rectangle(
            (bx, bt, bx + bw, bar_y), radius=max(1, bw // 4), fill=col
        )

    cx = int(size * 0.69)
    cy = int(size * 0.69)
    cr = int(size * 0.145)
    draw.ellipse(
        (cx - cr, cy - cr, cx + cr, cy + cr),
        fill=(37, 99, 235, 255),
        outline=(20, 24, 38, 255),
        width=max(2, size // 36),
    )
    ir = max(2, int(cr * 0.38))
    draw.ellipse((cx - ir, cy - ir, cx + ir, cy + ir), fill=(255, 255, 255, 255))
    return im


def _build_icns(dest_icns: Path):
    """Build macOS AppIcon.icns using iconutil."""
    dest_icns.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for s in (16, 32, 64, 128, 256, 512):
            _render_app_icon(s).save(iconset / f"icon_{s}x{s}.png", "PNG")
            _render_app_icon(s * 2).save(iconset / f"icon_{s}x{s}@2x.png", "PNG")
        subprocess.run(
            ["/usr/bin/iconutil", "-c", "icns", str(iconset), "-o", str(dest_icns)],
            check=True,
        )


def default_app_bundle() -> Path:
    apps = Path("/Applications")
    if apps.is_dir() and os.access(apps, os.W_OK):
        return apps / "AgentReview.app"
    user_apps = Path.home() / "Applications"
    user_apps.mkdir(parents=True, exist_ok=True)
    return user_apps / "AgentReview.app"


LOCAL_SIGNING_CERT = "AgentReview Local Signer"


def has_stable_signing() -> bool:
    """Return True if the installed macOS app bundle uses a certificate-backed signature."""
    if sys.platform != "darwin":
        return False
    bundle = default_app_bundle()
    if not bundle.is_dir():
        return False
    dr = subprocess.run(
        ["/usr/bin/codesign", "-d", "-r", "-", str(bundle)],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    out = (dr.stdout or "") + (dr.stderr or "")
    return "certificate leaf" in out or "anchor apple" in out


def _resolve_codesign_identity(*, portable: bool = False) -> str:
    """Choose the most stable available macOS code-signing identity."""
    explicit = os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip()
    if explicit:
        return explicit
    try:
        out = subprocess.check_output(
            ["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "-"
    import re

    names = re.findall(r'"([^"]+)"', out)
    if portable:
        for name in names:
            if name.startswith("Developer ID Application:"):
                return name
        return "-"
    if LOCAL_SIGNING_CERT in names:
        return LOCAL_SIGNING_CERT
    for prefix in ("Developer ID Application:", "Apple Development:"):
        for name in names:
            if name.startswith(prefix):
                return name
    return "-"


def setup_local_signing() -> dict:
    """Create a persistent self-signed code-signing cert in login Keychain so TCC survives rebuilds."""
    if sys.platform != "darwin":
        raise ValueError("本地签名证书仅支持 macOS")
    if _resolve_codesign_identity(portable=False) == LOCAL_SIGNING_CERT:
        binary = build(force=True)
        return {
            "ok": True,
            "identity": LOCAL_SIGNING_CERT,
            "already_configured": True,
            "app": str(binary.parents[2]),
            "next": "已使用持久化证书签名，后续更新不再重置录屏与辅助功能权限。",
        }
    keychain = str(Path.home() / "Library/Keychains/login.keychain-db")
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        cnf = td / "cert.cnf"
        key = td / "key.pem"
        cert = td / "cert.pem"
        p12 = td / "identity.p12"
        cnf.write_text(
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = ext\n"
            "prompt = no\n"
            "[dn]\n"
            f"CN = {LOCAL_SIGNING_CERT}\n"
            "[ext]\n"
            "basicConstraints = CA:FALSE\n"
            "keyUsage = critical, digitalSignature\n"
            "extendedKeyUsage = critical, codeSigning\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-days",
                "3650",
                "-config",
                str(cnf),
            ],
            check=True,
            capture_output=True,
        )
        p12_pass = "agentreview-local-cert"
        exp = subprocess.run(
            [
                "openssl",
                "pkcs12",
                "-export",
                "-legacy",
                "-out",
                str(p12),
                "-inkey",
                str(key),
                "-in",
                str(cert),
                "-passout",
                f"pass:{p12_pass}",
            ],
            capture_output=True,
            check=False,
        )
        if exp.returncode != 0:
            subprocess.run(
                [
                    "openssl",
                    "pkcs12",
                    "-export",
                    "-out",
                    str(p12),
                    "-inkey",
                    str(key),
                    "-in",
                    str(cert),
                    "-passout",
                    f"pass:{p12_pass}",
                ],
                check=True,
                capture_output=True,
            )
        subprocess.run(
            [
                "/usr/bin/security",
                "import",
                str(p12),
                "-k",
                keychain,
                "-P",
                p12_pass,
                "-T",
                "/usr/bin/codesign",
            ],
            check=True,
            capture_output=True,
        )
        # Prompts Touch ID / login password once to trust this cert for Code Signing.
        subprocess.run(
            [
                "/usr/bin/security",
                "add-trusted-cert",
                "-r",
                "trustRoot",
                "-p",
                "codeSign",
                "-k",
                keychain,
                str(cert),
            ],
            check=True,
        )
    if _resolve_codesign_identity(portable=False) != LOCAL_SIGNING_CERT:
        raise RuntimeError(
            "证书已导入但尚未生效，请在「钥匙串访问」中将 AgentReview Local Signer 设为代码签名始终信任"
        )
    binary = build(force=True)
    return {
        "ok": True,
        "identity": LOCAL_SIGNING_CERT,
        "already_configured": False,
        "app": str(binary.parents[2]),
        "next": "请最后一次在系统设置中重新勾选 AgentReview 的录屏与辅助功能权限并重启；此后所有重编更新都将永久保留权限。",
    }


def _ensure_clang():
    """Verify Xcode Command Line Tools are installed before invoking clang."""
    res = subprocess.run(
        ["/usr/bin/xcode-select", "-p"],
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or not Path("/usr/bin/clang").is_file():
        raise RuntimeError(
            "首次编译 Mac 客户端需要 Xcode Command Line Tools，请先在终端运行："
            "xcode-select --install（安装完成后重试 agentreview desktop）"
        )


def build(
    app_dir: Path | None = None,
    *,
    force: bool = False,
    portable: bool = False,
    universal: bool = False,
):
    if sys.platform != "darwin":
        raise ValueError("桌面原型仅支持 macOS")
    bundle = app_dir or default_app_bundle()
    app = bundle / "Contents"
    binary = app / "MacOS/AgentReview"
    icns = app / "Resources/AppIcon.icns"
    src = Path(__file__).with_name("Desktop.m")
    binary.parent.mkdir(parents=True, exist_ok=True)
    need_build = (
        force
        or not binary.exists()
        or not icns.exists()
        or any(
            binary.stat().st_mtime_ns < f.stat().st_mtime_ns
            for f in (src, src.with_name("Client.inc"), src.with_name("Client.h"))
        )
    )
    if need_build:
        _ensure_clang()
        _build_icns(icns)
        plist_data = {
            "CFBundleExecutable": "AgentReview",
            "CFBundleIdentifier": "local.agentreview.desktop",
            "CFBundleName": "AgentReview",
            "CFBundleDisplayName": "AgentReview",
            "CFBundleShortVersionString": updater.current_version(),
            "CFBundleVersion": "7",
            "CFBundlePackageType": "APPL",
            "CFBundleIconFile": "AppIcon",
            "LSUIElement": True,
            "NSHighResolutionCapable": True,
        }
        if not portable:
            plist_data["ARPythonPath"] = sys.executable
        (app / "Info.plist").write_bytes(plistlib.dumps(plist_data))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "AgentReview"
            cmd = ["/usr/bin/clang"]
            if universal:
                cmd.extend(["-arch", "arm64", "-arch", "x86_64"])
            cmd.extend(
                [
                    "-fobjc-arc",
                    "-Wno-deprecated-declarations",
                    "-framework",
                    "Cocoa",
                    "-framework",
                    "Carbon",
                    "-framework",
                    "AVFoundation",
                    "-framework",
                    "CoreMedia",
                    "-framework",
                    "Vision",
                    "-framework",
                    "ServiceManagement",
                    "-framework",
                    "QuartzCore",
                    "-framework",
                    "ImageIO",
                    "-weak_framework",
                    "ScreenCaptureKit",
                    str(src),
                    "-o",
                    str(out),
                ]
            )
            subprocess.run(cmd, check=True)
            shutil.copy2(out, binary)
            binary.chmod(0o755)
        identity = _resolve_codesign_identity(portable=portable)
        sign_cmd = ["/usr/bin/codesign", "--force"]
        if identity.startswith("Developer ID Application:"):
            sign_cmd.extend(["--options", "runtime", "--timestamp"])
        sign_cmd.extend(["-s", identity, str(bundle)])
        for cstemp in (app / "MacOS").glob("*.cstemp"):
            cstemp.unlink(missing_ok=True)
        sign_ok = False
        try:
            signed = subprocess.run(sign_cmd, check=False, timeout=25)
            sign_ok = signed.returncode == 0
            if not sign_ok and (
                os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip() or identity == "-"
            ):
                signed.check_returncode()
        except subprocess.TimeoutExpired:
            if os.getenv("AGENTREVIEW_CODESIGN_ID", "").strip() or identity == "-":
                raise
        if not sign_ok:
            for cstemp in (app / "MacOS").glob("*.cstemp"):
                cstemp.unlink(missing_ok=True)
            shutil.rmtree(app / "_CodeSignature", ignore_errors=True)
            subprocess.run(
                ["/usr/bin/codesign", "--force", "-s", "-", str(bundle)],
                check=True,
                timeout=20,
            )
        lsreg = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        if Path(lsreg).is_file():
            subprocess.run([lsreg, "-f", str(bundle)], check=False, capture_output=True)
    return binary


def build_dmg(output: Path | None = None, *, universal: bool = True) -> dict:
    """Package a portable AgentReview.app into a standard macOS drag-to-Applications DMG."""
    if sys.platform != "darwin":
        raise ValueError("DMG 打包仅支持 macOS")
    out_path = (
        Path(output).expanduser().resolve()
        if output
        else (Path.cwd() / "dist/AgentReview-macOS.dmg").resolve()
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        app_bundle = stage / "AgentReview.app"
        build(app_dir=app_bundle, force=True, portable=True, universal=universal)
        (stage / "Applications").symlink_to("/Applications")

        rw_dmg = Path(tmp) / "AgentReview-rw.dmg"
        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                "AgentReview",
                "-srcfolder",
                str(stage),
                "-ov",
                "-format",
                "UDRW",
                str(rw_dmg),
            ],
            check=True,
            capture_output=True,
        )

        mount_dir = Path(tmp) / "mnt"
        mount_dir.mkdir()
        attached = False
        try:
            subprocess.run(
                [
                    "/usr/bin/hdiutil",
                    "attach",
                    "-readwrite",
                    "-noverify",
                    "-noautoopen",
                    "-mountpoint",
                    str(mount_dir),
                    str(rw_dmg),
                ],
                check=True,
                capture_output=True,
            )
            attached = True
            icns_src = app_bundle / "Contents/Resources/AppIcon.icns"
            if icns_src.exists():
                shutil.copy2(icns_src, mount_dir / ".VolumeIcon.icns")
                subprocess.run(
                    [
                        "/usr/bin/SetFile",
                        "-c",
                        "icnC",
                        str(mount_dir / ".VolumeIcon.icns"),
                    ],
                    check=False,
                    capture_output=True,
                )
                subprocess.run(
                    ["/usr/bin/SetFile", "-a", "C", str(mount_dir)],
                    check=False,
                    capture_output=True,
                )
        finally:
            if attached:
                subprocess.run(
                    ["/usr/bin/hdiutil", "detach", str(mount_dir), "-quiet"],
                    check=False,
                    capture_output=True,
                )

        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "convert",
                str(rw_dmg),
                "-format",
                "UDZO",
                "-imagekey",
                "zlib-level=9",
                "-o",
                str(out_path),
            ],
            check=True,
            capture_output=True,
        )

    return {
        "dmg": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "app_bundle": "AgentReview.app",
        "portable": True,
        "universal": universal,
    }


def _lock_path() -> Path:
    env_home = os.getenv("AGENTREVIEW_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve() / "desktop.lock"
    return Path.home() / "Library/Application Support/AgentReview/desktop.lock"


def _lock_held() -> bool:
    import fcntl

    lock_path = _lock_path()
    if not lock_path.exists():
        return False
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def launch(local=False, check=False):
    binary = build()
    bundle = binary.parents[2]
    if check:
        return json.loads(subprocess.check_output([binary, "--check"]))
    if _lock_held():
        raise ValueError(
            "桌面批注已运行。请从菜单栏选择「打开 AgentReview…」切换会话。"
        )
    env = dict(os.environ, AR_PYTHON=sys.executable)
    for key in ("AR_FIRST_RUN", "AR_MANUAL_ONLY"):
        env.pop(key, None)
    if local:
        env.pop("T3CODE_THREAD_ID", None)
    tid = agents.resolve(local)
    agents.check(tid)
    env["AR_TARGET"] = tid or ""
    env["AR_LABEL"] = agents.desktop_label(tid)
    if local:
        env["AR_MANUAL_ONLY"] = "1"
    elif not (agents.home() / "agent.json").exists():
        env["AR_FIRST_RUN"] = "1"
    ensure_server()
    with tempfile.TemporaryDirectory() as tmp:
        ready = Path(tmp) / "ready"
        # Launch via LaunchServices (`open`) so macOS TCC attributes Screen Recording
        # and Accessibility permissions to AgentReview.app itself, not the parent terminal/T3.
        cmd = ["/usr/bin/open", "-n", "-g", str(bundle)]
        for k in (
            "AR_PYTHON",
            "AR_TARGET",
            "AR_LABEL",
            "AR_FIRST_RUN",
            "AR_SHOW_CLIENT",
            "AR_MANUAL_ONLY",
            "AGENTREVIEW_HOME",
            "AGENTREVIEW_PORT",
            "T3CODE_THREAD_ID",
        ):
            if k in env:
                cmd.extend(["--env", f"{k}={env[k]}"])
        cmd.extend(["--args", str(ready)])
        subprocess.run(cmd, check=True)
        for _ in range(100):
            if ready.exists():
                raw = ready.read_text(encoding="utf-8").strip()
                pid = int(raw) if raw.isdigit() else 0
                return {
                    "pid": pid,
                    "app": str(bundle),
                    "agent": agents.desktop_label(tid),
                    "linked": bool(tid),
                    "shortcut": "⌥⇧A",
                }
            time.sleep(0.05)
        if _lock_held():
            raise ValueError(
                "桌面批注已运行。请从菜单栏选择「打开 AgentReview…」切换会话。"
            )
        raise ValueError("桌面批注启动失败，检查是否已运行或 ⌥⇧A 被占用")


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        if data.get("client"):
            from .client import request

            print(json.dumps(request(data)))
        elif data.get("bootstrap"):
            ensure_server()
            maybe_auto_prune()
            tid = None
            try:
                tid = agents.resolve()
            except ValueError:
                tid = None
            print(
                json.dumps(
                    {
                        "target": tid or "",
                        "label": agents.desktop_label(tid),
                        "first_run": not (agents.home() / "agent.json").exists(),
                    }
                )
            )
        else:
            ensure_server()
            maybe_auto_prune()
            print(
                json.dumps(
                    send(
                        data, data.get("target", os.getenv("T3CODE_THREAD_ID")) or None
                    )
                )
            )
    except Exception as exc:  # noqa: BLE001 - return an error to the native dialog
        print(json.dumps({"error": str(exc)[:300]}))

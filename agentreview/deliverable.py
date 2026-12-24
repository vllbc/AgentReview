"""Native macOS deliverable opening, review-context state, and dock wakeup.

Zero heavy dependencies (stdlib only) so the core desktop install stays lightweight.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from . import agents, artifacts, install

_LOCK = threading.RLock()

_BROWSER_EXTS = frozenset({".html", ".htm", ".svg"})
_PREVIEW_EXTS = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".tif", ".heic"}
)
_SLIDE_EXTS = frozenset({".pptx", ".ppt", ".key"})
_DOC_EXTS = frozenset({".docx", ".doc", ".pages", ".rtf"})

_SLIDE_APPS = ("Keynote", "Microsoft PowerPoint", "LibreOffice", "WPS Office")
_DOC_APPS = ("Pages", "Microsoft Word", "LibreOffice", "WPS Office")


def active_review_path() -> Path:
    return agents.home() / "active_review.json"


def home_scope_tag() -> str:
    """Stable short tag isolating distributed notifications per AGENTREVIEW_HOME."""
    return hashlib.sha256(str(agents.home().resolve()).encode("utf-8")).hexdigest()[:16]


def _native_launch_disabled() -> bool:
    if os.getenv("AGENTREVIEW_NO_NATIVE_OPEN", "").strip() in ("1", "true", "yes"):
        return True
    return bool(
        os.getenv("PYTEST_CURRENT_TEST")
        and os.getenv("AGENTREVIEW_ALLOW_NATIVE_OPEN", "").strip() not in ("1", "true", "yes")
    )


def _app_installed_macos(app_name: str) -> bool:
    for root in (Path("/Applications"), Path.home() / "Applications"):
        if (root / f"{app_name}.app").is_dir():
            return True
    if app_name == "LibreOffice" and shutil.which("soffice"):
        return True
    if not _native_launch_disabled() and Path("/usr/bin/open").is_file():
        with suppress(OSError, subprocess.SubprocessError):
            res = subprocess.run(
                ["/usr/bin/open", "-Ra", app_name],
                capture_output=True,
                timeout=3,
                check=False,
            )
            return res.returncode == 0
    return False


def detect_office_app(ext: str) -> str | None:
    """Return the first installed macOS app capable of opening a slide/document file."""
    if sys.platform != "darwin":
        return None
    ext = (ext or "").lower()
    candidates = _SLIDE_APPS if ext in _SLIDE_EXTS else _DOC_APPS if ext in _DOC_EXTS else ()
    for name in candidates:
        if _app_installed_macos(name):
            return name
    return None


def _run_open(cmd: list[str], *, detach: bool = False) -> bool:
    if _native_launch_disabled():
        return True
    try:
        if detach:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _default_browser_bundle_macos() -> str | None:
    """Resolve the user's default HTTPS browser bundle ID on macOS (<1ms, zero subprocesses)."""
    if sys.platform != "darwin":
        return None
    with suppress(OSError, AttributeError, ValueError, RuntimeError):
        import ctypes

        cs = ctypes.CDLL(
            "/System/Library/Frameworks/CoreServices.framework/CoreServices"
        )
        cf = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cs.LSCopyDefaultHandlerForURLScheme.argtypes = [ctypes.c_void_p]
        cs.LSCopyDefaultHandlerForURLScheme.restype = ctypes.c_void_p

        kCFStringEncodingUTF8 = 0x08000100
        scheme = cf.CFStringCreateWithCString(None, b"https", kCFStringEncodingUTF8)
        bundle_cf = None
        try:
            bundle_cf = cs.LSCopyDefaultHandlerForURLScheme(scheme)
            if not bundle_cf:
                return None
            buf = ctypes.create_string_buffer(256)
            if cf.CFStringGetCString(bundle_cf, buf, len(buf), kCFStringEncodingUTF8):
                bid = buf.value.decode("utf-8", errors="ignore").strip()
                if bid and "." in bid:
                    return bid
        finally:
            if bundle_cf:
                cf.CFRelease(bundle_cf)
            if scheme:
                cf.CFRelease(scheme)
    return None


def _open_in_browser_macos(target: str) -> bool:
    """Open HTML/SVG/URL visually in the default browser (never raw XML in an editor)."""
    if urlsplit(target).scheme in ("http", "https"):
        return _run_open(["/usr/bin/open", target])
    bundle_id = _default_browser_bundle_macos()
    if bundle_id and _run_open(["/usr/bin/open", "-b", bundle_id, target]):
        return True
    for fallback_app in ("Safari", "Google Chrome", "Arc", "Brave Browser", "Firefox"):
        if _app_installed_macos(fallback_app) and _run_open(
            ["/usr/bin/open", "-a", fallback_app, target]
        ):
            return True
    return _run_open(["/usr/bin/open", target])


def open_deliverable(
    target: str,
    *,
    kind: str = "file",
    viewer: str = "auto",
    web_fallback_url: str | None = None,
) -> dict:
    """Open a deliverable natively on macOS, falling back cleanly when needed.

    viewer:
      - "auto" (default): native app on macOS, web viewer on other platforms
      - "native": prefer native app
      - "web": explicit Web viewer fallback
    """
    mode = (viewer or "auto").strip().lower()
    if mode not in ("auto", "native", "web"):
        raise ValueError(f"不支持的打开方式：{viewer}（可选 auto / native / web）")

    if mode == "web" or (mode == "auto" and sys.platform != "darwin"):
        return {"viewer_mode": "web", "opened_with": "web", "opened": False}

    if sys.platform != "darwin":
        opened = False
        if not _native_launch_disabled():
            with suppress(OSError, ValueError):
                opened = bool(webbrowser.open(target))
        return {
            "viewer_mode": "native" if opened else "web",
            "opened_with": "browser" if opened else "web",
            "opened": opened,
        }

    is_url = kind == "web" or urlsplit(target).scheme in ("http", "https")
    if is_url:
        ok = _run_open(["/usr/bin/open", target])
        return {"viewer_mode": "native", "opened_with": "browser", "opened": ok}

    path = Path(target).expanduser().resolve()
    ext = path.suffix.lower()

    if ext in _BROWSER_EXTS:
        ok = _open_in_browser_macos(str(path))
        return {"viewer_mode": "native", "opened_with": "browser", "opened": ok}

    if ext in _PREVIEW_EXTS:
        ok = _run_open(["/usr/bin/open", str(path)])
        return {"viewer_mode": "native", "opened_with": "default_app", "opened": ok}

    if ext in _SLIDE_EXTS or ext in _DOC_EXTS:
        app = detect_office_app(ext)
        if app:
            ok = _run_open(["/usr/bin/open", str(path)])
            if not ok:
                ok = _run_open(["/usr/bin/open", "-a", app, str(path)])
            return {"viewer_mode": "native", "opened_with": app, "opened": ok}
        # No Keynote/Pages/PowerPoint/Word/LibreOffice installed -> QuickLook fallback.
        ql = shutil.which("qlmanage") or (
            "/usr/bin/qlmanage" if Path("/usr/bin/qlmanage").is_file() else None
        )
        if ql:
            ok = _run_open([ql, "-p", str(path)], detach=True)
            if ok:
                return {"viewer_mode": "native", "opened_with": "quicklook", "opened": True}
        # Final fallback: paired local web preview.
        if web_fallback_url:
            ok = _run_open(["/usr/bin/open", web_fallback_url])
            return {"viewer_mode": "web", "opened_with": "web", "opened": ok}
        return {"viewer_mode": "web", "opened_with": "web", "opened": False}

    ok = _run_open(["/usr/bin/open", str(path)])
    return {"viewer_mode": "native", "opened_with": "default_app", "opened": ok}


def post_native_notification(name: str = "local.agentreview.review_context") -> bool:
    """Wake the running macOS AgentReview app via scoped NSDistributedNotificationCenter."""
    if sys.platform != "darwin" or _native_launch_disabled():
        return False
    scope = home_scope_tag()
    # Lightweight CoreFoundation call via ctypes — zero subprocesses, <1ms, never blocks.
    try:
        import ctypes

        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFNotificationCenterGetDistributedCenter.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFNotificationCenterPostNotification.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_bool,
        ]
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        kCFStringEncodingUTF8 = 0x08000100
        center = cf.CFNotificationCenterGetDistributedCenter()
        cf_name = cf.CFStringCreateWithCString(None, name.encode("utf-8"), kCFStringEncodingUTF8)
        cf_obj = cf.CFStringCreateWithCString(None, scope.encode("utf-8"), kCFStringEncodingUTF8)
        try:
            cf.CFNotificationCenterPostNotification(center, cf_name, cf_obj, None, True)
            return True
        finally:
            if cf_name:
                cf.CFRelease(cf_name)
            if cf_obj:
                cf.CFRelease(cf_obj)
    except (OSError, AttributeError, ValueError, RuntimeError):
        return False


def summon_native_dock() -> bool:
    """Wake or launch AgentReview.app via LaunchServices so the floating dock enters review mode."""
    if sys.platform != "darwin" or _native_launch_disabled():
        return False
    notified = post_native_notification()
    # Only auto-launch the installed .app for the user's real home (never hijack from isolated tests).
    if os.getenv("AGENTREVIEW_HOME") or os.getenv("AGENTREVIEW_CONFIG_HOME"):
        return notified
    from .desktop import _lock_held, default_app_bundle

    if _lock_held():
        return True
    bundle = default_app_bundle()
    if bundle.is_dir():
        return _run_open(["/usr/bin/open", "-g", str(bundle)])
    return notified


@contextmanager
def _state_writer(path: Path):
    """CLI and server share this file. Lock the sibling, which survives replace()."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _LOCK:
        if os.name != "posix":
            yield
            return
        import fcntl

        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def _write_state(payload: dict | None, *, expected: dict | None = None) -> bool:
    p = active_review_path()
    with _state_writer(p):
        if expected is not None and _read_state() != expected:
            return False
        if payload is None:
            p.unlink(missing_ok=True)
            return True
        install.atomic_write(p, json.dumps(payload, ensure_ascii=False))
        with suppress(OSError):
            os.chmod(p, 0o600)
        return True


def _read_state() -> dict | None:
    p = active_review_path()
    with _LOCK:
        if not p.is_file():
            return None
        with suppress(OSError, ValueError):
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("review_id"):
                return data
    return None


def set_active_review(
    review_id: str,
    *,
    name: str,
    kind: str = "file",
    version: int = 1,
    deliverable_path: str | None = None,
    snapshot_path: str | None = None,
    deliverable_url: str | None = None,
    target: str | None = None,
    agent_label: str | None = None,
    linked: bool = False,
    web_url: str | None = None,
    opened_with: str | None = None,
    project: str | None = None,
    summon: bool = True,
) -> dict:
    """Persist active deliverable review context and wake the macOS floating dock."""
    now = time.time()
    state = {
        "review_id": review_id,
        "name": (name or "Deliverable")[:160],
        "kind": "web" if kind == "web" else "file",
        "version": int(version or 1),
        "deliverable_path": str(deliverable_path) if deliverable_path else "",
        "snapshot_path": str(snapshot_path) if snapshot_path else "",
        "deliverable_url": str(deliverable_url) if deliverable_url else "",
        "target": target or "",
        "agent_label": agent_label or ("仅复制" if not linked else ""),
        "linked": bool(linked),
        "web_url": web_url or "",
        "opened_with": opened_with or "",
        "project": str(project) if project else "",
        "revision_version": int(version or 1),
        "revision_at": 0.0,
        "pending_verify": False,
        "updated_at": now,
    }
    _write_state(state)
    if summon:
        summon_native_dock()
    return state


def notify_revision(
    review_state: dict,
    *,
    deliverable_path: str | None = None,
    snapshot_path: str | None = None,
    kind: str = "revision",
) -> dict | None:
    """Update active review state when the agent submits vN or completes a round."""
    rid = review_state.get("id")
    if not rid:
        return None
    cur = _read_state()
    deliv = review_state.get("deliverable") or {}
    version = int(review_state.get("version") or 1)
    # A background completion belongs in history. Only an explicit open can
    # select a different document or bring back a dismissed one.
    if not cur or cur["review_id"] != rid or version < int(cur.get("version") or 1):
        return None
    now = time.time()
    prev_path = (cur or {}).get("deliverable_path") or deliv.get("path") or ""
    next_path = str(deliverable_path) if deliverable_path else (deliv.get("path") or prev_path)
    next_snap = str(snapshot_path) if snapshot_path else (deliv.get("snapshot_path") or (cur or {}).get("snapshot_path") or "")
    updated = {
        **(cur or {}),
        "review_id": rid,
        "name": (review_state.get("name") or (cur or {}).get("name") or "Deliverable")[:160],
        "kind": "web" if review_state.get("web") else "file",
        "version": version,
        "deliverable_path": next_path,
        "snapshot_path": next_snap,
        "prefer_snapshot": False,
        "deliverable_url": deliv.get("url") or (cur or {}).get("deliverable_url") or "",
        "target": (cur or {}).get("target", ""),
        "agent_label": (cur or {}).get("agent_label") or review_state.get("agent") or "",
        "linked": bool(review_state.get("linked")),
        "web_url": (cur or {}).get("web_url") or "",
        "revision_version": version,
        "revision_at": now,
        "revision_kind": kind,
        "pending_verify": bool(review_state.get("pending_verify")),
        "updated_at": now,
    }
    if not _write_state(updated, expected=cur):
        return None
    post_native_notification()
    return updated


def get_active_review() -> dict | None:
    """Return live active review state merged with latest SQLite metadata."""
    state = _read_state()
    if not state:
        return None
    rid = state.get("review_id")
    if not rid:
        return None
    from . import server, verify

    db_file = agents.home() / "review.db"
    if not db_file.is_file():
        return state
    try:
        with server.db() as con:
            row = con.execute("SELECT data FROM reviews WHERE id=?", (rid,)).fetchone()
            if not row:
                _write_state(None, expected=state)
                return None
            s = json.loads(row[0])
            binding = con.execute(
                "SELECT thread, path FROM bindings WHERE id=?", (rid,)
            ).fetchone()
    except (OSError, ValueError, KeyError, RuntimeError):
        return state

    if s.get("status") == "transferred":
        _write_state(None, expected=state)
        return None

    deliv = s.get("deliverable") or {}
    merged = dict(state)
    merged["version"] = int(s.get("version") or merged.get("version") or 1)
    merged["status"] = s.get("status") or "draft"
    merged["name"] = (s.get("name") or merged.get("name") or "Deliverable")[:160]
    merged["linked"] = bool(s.get("linked"))
    if binding and binding[0] and binding[0] != merged.get("target"):
        merged["target"] = binding[0]
        merged["agent_label"] = agents.desktop_label(binding[0])
    if binding and binding[1] and not merged.get("snapshot_path"):
        merged["snapshot_path"] = binding[1]
    if deliv.get("path"):
        merged["deliverable_path"] = deliv["path"]
    if deliv.get("snapshot_path"):
        merged["snapshot_path"] = deliv["snapshot_path"]
    if deliv.get("url"):
        merged["deliverable_url"] = deliv["url"]
    if s.get("agent") and not merged.get("agent_label"):
        merged["agent_label"] = s["agent"]
    if policy := s.get("file_policy"):
        merged["file_policy"] = policy
        if policy.get("restored") or policy["disk"] == merged["version"]:
            merged["deliverable_path"] = policy["path"]
            merged["prefer_snapshot"] = False
    merged["pending_verify"] = bool(s.get("pending_verify"))
    pend = verify.pending_verification(review_id=rid) if merged["pending_verify"] else None
    if pend:
        merged["pending_verify_info"] = pend
    merged["has_rendered_pages"] = bool(
        (s.get("versions") or [{}])[-1].get("pages", 0) > 0
    )
    return merged


def clear_active_review(review_id: str | None = None) -> dict:
    cur = _read_state()
    if cur and (review_id is None or cur.get("review_id") == review_id) and _write_state(None, expected=cur):
        post_native_notification()
        return {"ok": True, "cleared": cur.get("review_id")}
    return {"ok": True, "cleared": None}


def resolve_review_file(s):
    """Resolve only on explicit open. Never hash a PDF in the dock poll loop."""
    policy = s.get("file_policy") or {}
    delivery = s.get("deliverable") or {}
    version = s["version"]
    latest = s["versions"][-1]
    snap = delivery.get("snapshot_path")
    if policy.get("restored") or policy.get("disk") == version:
        target = policy["path"]
        if not Path(target).is_file():
            raise ValueError("原稿已移动或删除，请检查文件位置")
        return target
    source = delivery.get("path") or latest.get("source_path")
    if source and Path(source).is_file() and source != snap:
        expected = latest.get("snapshot_digest")
        if not expected or (Path(source).stat().st_size <= 50*1024*1024
                            and hashlib.sha256(Path(source).read_bytes()).hexdigest() == expected):
            return source
    if snap and Path(snap).is_file():
        expected = latest.get("snapshot_digest")
        if expected and hashlib.sha256(Path(snap).read_bytes()).hexdigest() != expected:
            raise ValueError("修订文件和快照已变化，请重新选择交付物")
        return snap
    return ""


def binding_target(review_id: str) -> str:
    """Return the receiver originally bound to a review, without consulting current settings."""
    from . import server

    if not artifacts.valid_id(review_id):
        return ""
    with server.db() as con:
        row = con.execute("SELECT thread FROM bindings WHERE id=?", (review_id,)).fetchone()
    return str(row[0]) if row and row[0] else ""


def resume_link(review_id: str) -> dict:
    """Resume a trusted review from an ``agentreview://`` URL.

    The URL contains only an opaque review id. The deliverable path and the
    original receiver are read from the private local database, so a browser
    link cannot choose an arbitrary file or silently switch conversations.
    """
    from . import server

    if not artifacts.valid_id(review_id):
        raise ValueError("无效的审阅链接")
    with server.db() as con:
        review = server.get(con, review_id)
        bound = con.execute("SELECT thread FROM bindings WHERE id=?", (review_id,)).fetchone()
    if review.get("status") in {"transferred", "deleted"}:
        raise ValueError("这条审阅已经结束，请从历史记录打开新的审阅")
    deliv = review.get("deliverable") or {}
    kind = "web" if review.get("web") or deliv.get("kind") == "web" else "file"
    target = (deliv.get("url") or "") if kind == "web" else resolve_review_file(review)
    if kind == "web" and urlsplit(target).scheme not in ("http", "https"):
        raise ValueError("审阅链接不是受支持的 HTTP(S) 地址")
    if not target:
        raise ValueError("找不到这条审阅对应的交付物文件")
    opened = open_deliverable(target, kind=kind, viewer="native")
    if opened.get("viewer_mode") != "native" or not opened.get("opened"):
        raise ValueError("无法用系统应用打开交付物")
    target_id = str(bound[0]) if bound and bound[0] else ""
    receiver_label = review.get("agent") or ""
    if target_id and not receiver_label:
        with suppress(ValueError, TypeError, KeyError):
            receiver_label = agents.desktop_label(target_id)
    if not receiver_label:
        receiver_label = "仅复制"
    state = set_active_review(
        review_id,
        name=review.get("name") or Path(target).name,
        kind=kind,
        version=int(review.get("version") or 1),
        deliverable_path=target if kind == "file" else None,
        snapshot_path=deliv.get("snapshot_path") or None,
        deliverable_url=target if kind == "web" else None,
        target=target_id,
        agent_label=receiver_label,
        linked=bool(target_id or review.get("linked")),
        web_url=f"http://127.0.0.1:{os.getenv('AGENTREVIEW_PORT', '7823')}/#{review_id}",
        opened_with=opened.get("opened_with"),
    )
    return {"ok": True, "id": review_id, "version": state["version"], "bound_target": target_id, **opened}


def reopen_active_review(review_id: str | None = None) -> dict:
    """Reopen the latest deliverable version natively (handles Office file locks/caches)."""
    state = get_active_review()
    if not state or (review_id and state.get("review_id") != review_id):
        raise ValueError("当前没有正在审阅的交付物")
    if state.get("kind") == "web":
        url = state.get("deliverable_url") or state.get("web_url")
        if not url:
            raise ValueError("缺少可打开的网页地址")
        res = open_deliverable(url, kind="web", viewer="native")
        return {"ok": True, "target": url, "version": state["version"], **res}

    return open_review_file(state["review_id"], state["version"])


def open_review_file(rid, version):
    """Open exactly the reviewed revision without switching the active recipient."""
    from . import server

    with server.db() as con:
        review = server.get(con, rid, version)
    if not version or (review.get("deliverable") or {}).get("kind") != "file":
        raise ValueError("请选择文件审阅")
    chosen = resolve_review_file(review)
    snap = review.get("deliverable", {}).get("snapshot_path")
    if not chosen:
        raise ValueError("找不到最新版本的交付物文件")
    res = open_deliverable(chosen, kind="file", viewer="native")
    return {"ok": True, "target": chosen, "snapshot_only": chosen == snap, "version": version, **res}

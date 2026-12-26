"""Local discovery. No agent execution, account probing or transcript export."""

import json
import os
import sqlite3
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from threading import Lock

from . import t3

_ORIG_T3_COMMAND = t3.command
_FILE_META_LOCK = Lock()
_CLAUDE_CACHE: dict[str, tuple[int, int, tuple | None]] = {}
_PI_CACHE: dict[str, tuple[int, int, tuple | None]] = {}
_GEMINI_CACHE: dict[str, tuple[int, int, tuple | None]] = {}
_MAX_FILE_CACHE = 512


def _cache_put(cache: dict, key: str, value: tuple) -> None:
    with _FILE_META_LOCK:
        if len(cache) >= _MAX_FILE_CACHE:
            cache.clear()
        cache[key] = value


def _parse_iso_ts(raw) -> float:
    if isinstance(raw, (int, float)):
        return float(raw / 1000.0 if raw > 1e12 else raw)
    if isinstance(raw, str) and raw.strip():
        with suppress(ValueError):
            return datetime.fromisoformat(raw.strip()).timestamp()
    return 0.0

# App bundles and CLI aliases are separate signals. A GUI alone is not a transport.
CATALOG = {
    "t3": ("T3 Code", ["T3 Code", "T3 Code (Beta)"], ["t3"]),
    "codex": ("Codex", ["Codex"], ["codex"]),
    "claude": ("Claude Code", ["Claude"], ["claude"]),
    "gemini": ("Gemini CLI", ["Gemini"], ["gemini"]),
    "cursor": ("Cursor", ["Cursor"], ["cursor-agent"]),
    "opencode": ("OpenCode", ["OpenCode"], ["opencode"]),
    "copilot": ("GitHub Copilot", [], ["copilot"]),
    "vscode": (
        "VS Code",
        ["Visual Studio Code", "Visual Studio Code - Insiders"],
        ["code"],
    ),
    "windsurf": ("Windsurf", ["Windsurf"], ["windsurf"]),
    "zed": ("Zed", ["Zed"], ["zed"]),
    "kiro": ("Kiro", ["Kiro"], ["kiro-cli"]),
    "agy": ("Antigravity", ["Antigravity"], ["agy"]),
    "trae": ("Trae", ["Trae", "Trae CN"], ["trae"]),
    "aider": ("Aider", [], ["aider"]),
    "pi": ("Pi", [], ["pi"]),
    "qwen": ("Qwen Code", [], ["qwen"]),
    "cline": ("Cline", [], ["cline"]),
}


def scan():
    from .agents import installed

    skip_t3 = os.getenv("AGENTREVIEW_NO_T3", "").strip() in ("1", "true", "yes")
    rows = []
    for key, (name, apps, aliases) in CATALOG.items():
        if key == "t3" and skip_t3:
            continue
        binary = next((p for alias in aliases if (p := installed(alias))), None)
        app = next(
            (
                str(p)
                for root in (Path("/Applications"), Path.home() / "Applications")
                for a in apps
                if (p := root / (a + ".app")).is_dir()
            ),
            None,
        )
        if binary or app:
            mode = (
                {
                    "t3": "原对话",
                    "codex": "对话队列 / 续接",
                    "claude": "在线发送 / 续接",
                    "opencode": "在线发送 / 续接",
                    "gemini": "在线发送 / 启动",
                    "pi": "在线发送 / 续接",
                    "agy": "在线发送 / 续接",
                }.get(key)
                if binary
                else ("本地服务" if key == "opencode" and app else None)
            )
            mode_en = (
                {
                    "t3": "Native chat",
                    "codex": "Chat queue / Resume",
                    "claude": "Live send / Resume",
                    "opencode": "Live send / Resume",
                    "gemini": "Live send / Launch",
                    "pi": "Live send / Resume",
                    "agy": "Live send / Resume",
                }.get(key)
                if binary
                else ("Local server" if key == "opencode" and app else None)
            )
            rows.append(
                {
                    "id": key,
                    "name": name if binary else Path(app).stem,
                    "binary": binary,
                    "app": app,
                    "mode": mode or "复制",
                    "mode_en": mode_en or "Copy",
                }
            )
    return rows


def codex_sessions(root):
    for db in sorted(
        root.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True
    ):
        with (
            suppress(sqlite3.Error),
            closing(
                sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.3)
            ) as con,
        ):
            cols = {r[1] for r in con.execute("pragma table_info(threads)")}
            title = "coalesce(nullif(name,''), title)" if "name" in cols else "title"
            updated_col = "updated_at" if "updated_at" in cols else "0"
            branch_col = "git_branch" if "git_branch" in cols else "''"
            orig_col = "originator" if "originator" in cols else "''"
            src_col = "source" if "source" in cols else "''"
            query = (
                f"select id,cwd,substr({title},1,80),{updated_col},{branch_col},"
                f"{orig_col},{src_col} from threads where archived=0"
            )
            if "agent_role" in cols:
                query += " and agent_role is null"
            for sid, cwd, title_val, updated_at, branch, orig, src in con.execute(
                query + " order by updated_at desc limit 300"
            ):
                orig_s = str(orig or "").strip()
                src_s = str(src or "").strip()
                # T3-hosted Codex threads belong in the T3 Code tab (native T3 IPC),
                # and headless one-shot `codex exec` runs are not interactive chats.
                if orig_s.lower() == "t3 code" or orig_s == "codex_exec" or src_s == "exec":
                    continue
                if orig_s.lower() == "codex desktop":
                    meta = {
                        "surface": "gui_desktop",
                        "surface_label": "Codex Desktop",
                        "delivery_mode": "queue_or_resume",
                    }
                elif src_s.lower() == "vscode" or "vscode" in orig_s.lower():
                    meta = {
                        "surface": "gui_ide",
                        "surface_label": "VS Code",
                        "delivery_mode": "queue_or_resume",
                    }
                else:
                    meta = {
                        "surface": "tui_history",
                        "surface_label": "CLI 历史",
                        "delivery_mode": "terminal_resume",
                    }
                yield sid, cwd, title_val, _parse_iso_ts(updated_at), (branch or ""), meta
            return


def claude_sessions(root):
    # Scan bounded metadata lines across the file (aiTitle/customTitle can appear mid-file).
    # Incremental (mtime_ns, size) cache makes repeated reads ~250x faster while staying exact.
    if not root.is_dir():
        return
    entries: list[tuple[int, int, Path]] = []
    with suppress(OSError):
        for proj_dir in os.scandir(root):
            if not proj_dir.is_dir(follow_symlinks=False):
                continue
            with suppress(OSError):
                for item in os.scandir(proj_dir.path):
                    if not item.name.endswith(".jsonl") or not item.is_file(
                        follow_symlinks=False
                    ):
                        continue
                    with suppress(OSError):
                        st = item.stat(follow_symlinks=False)
                        entries.append((st.st_mtime_ns, st.st_size, Path(item.path)))
    entries.sort(key=lambda x: x[0], reverse=True)
    for mtime_ns, size, p in entries[:200]:
        key = str(p)
        with _FILE_META_LOCK:
            hit = _CLAUDE_CACHE.get(key)
        if hit and hit[0] == mtime_ns and hit[1] == size:
            if hit[2] is not None:
                yield hit[2]
            continue
        parsed = None
        with suppress(OSError, ValueError), p.open("rb") as f:
            sid = str(uuid.UUID(p.stem))
            cwd = custom_title = ai_title = slug = entrypoint = None
            has_main_event = False
            saw_any = False

            def _scan_lines(raw_chunk: bytes) -> None:
                nonlocal cwd, custom_title, ai_title, slug, entrypoint, has_main_event, saw_any
                for line in raw_chunk.splitlines():
                    if len(line) > 32768 or not line:
                        continue
                    want_cwd = cwd is None and b'"cwd"' in line
                    want_ep = entrypoint is None and b'"entrypoint"' in line
                    want_title = (
                        b'"customTitle"' in line
                        or b'"aiTitle"' in line
                        or (slug is None and b'"slug"' in line)
                    )
                    if not want_cwd and not want_title and not want_ep:
                        continue
                    with suppress(ValueError):
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            continue
                        saw_any = True
                        if event.get("isSidechain"):
                            continue
                        has_main_event = True
                        if not cwd and isinstance(event.get("cwd"), str):
                            cwd = event["cwd"]
                        if not entrypoint and isinstance(event.get("entrypoint"), str):
                            entrypoint = event["entrypoint"].strip().lower()
                        if isinstance(event.get("customTitle"), str) and event["customTitle"].strip():
                            custom_title = event["customTitle"]
                        if isinstance(event.get("aiTitle"), str) and event["aiTitle"].strip():
                            ai_title = event["aiTitle"]
                        if isinstance(event.get("slug"), str) and event["slug"].strip():
                            slug = event["slug"]

            if size <= 524_288:
                _scan_lines(f.read())
            else:
                head = f.read(65_536)
                nl_end = head.rfind(b"\n")
                _scan_lines(head[:nl_end] if nl_end > 0 else head)
                tail_pos = max(65_536, size - 65_536)
                f.seek(tail_pos)
                tail = f.read(65_536)
                nl_start = tail.find(b"\n")
                _scan_lines(tail[nl_start + 1 :] if nl_start >= 0 else tail)
                if cwd is None:
                    f.seek(65_536)
                    mid = f.read(min(458_752, max(0, tail_pos - 65_536)))
                    if mid:
                        nl_s = mid.find(b"\n")
                        nl_e = mid.rfind(b"\n")
                        if nl_s >= 0 and nl_e > nl_s:
                            _scan_lines(mid[nl_s + 1 : nl_e])
            title = custom_title or ai_title or slug
            # Skip T3-hosted threads (belong in T3 Code tab with native IPC) and internal title caches.
            is_t3_hosted = (entrypoint == "t3-code") or (
                isinstance(cwd, str) and "/.t3/caches/" in cwd
            )
            if cwd and not is_t3_hosted and (has_main_event or not saw_any):
                if entrypoint and "desktop" in entrypoint:
                    meta = {
                        "surface": "gui_desktop",
                        "surface_label": "Claude Desktop",
                        "delivery_mode": "terminal_resume",
                    }
                elif entrypoint and any(k in entrypoint for k in ("vscode", "ide", "cursor", "jetbrains")):
                    meta = {
                        "surface": "gui_ide",
                        "surface_label": "IDE 插件",
                        "delivery_mode": "terminal_resume",
                    }
                else:
                    meta = {
                        "surface": "tui_history",
                        "surface_label": "CLI 历史",
                        "delivery_mode": "terminal_resume",
                    }
                parsed = (sid, cwd, title, float(mtime_ns) / 1e9, "", meta)
        _cache_put(_CLAUDE_CACHE, key, (mtime_ns, size, parsed))
        if parsed is not None:
            yield parsed


def opencode_server_url() -> str | None:
    """Return a validated loopback OpenCode local HTTP server URL (never non-loopback)."""
    from urllib.parse import urlsplit

    raw = (os.getenv("OPENCODE_SERVER_URL") or "").strip().rstrip("/")
    if not raw:
        if os.getenv("AGENTREVIEW_NO_LIVE_OPENCODE") == "1" or os.getenv("PYTEST_CURRENT_TEST"):
            return None
        raw = "http://127.0.0.1:4096"
    parts = urlsplit(raw)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        return None
    return raw


def opencode_directory(row):
    location = row.get("location")
    directory = location.get("directory") if isinstance(location,dict) else None
    raw = directory or row.get("directory") or row.get("cwd")
    return str(Path(raw).resolve()) if isinstance(raw,str) and Path(raw).is_absolute() else ""


def opencode_endpoint(base, timeout):
    """Negotiate via read-only requests. Never retry a POST on another API."""
    import httpx

    for prefix in ("/api", ""):
        res = httpx.get(f"{base}{prefix}/session", timeout=timeout, trust_env=False)
        if res.status_code in (404,405) or (res.status_code==200 and "text/html" in res.headers.get("content-type","")):
            continue
        res.raise_for_status()
        payload = res.json()
        items = payload if isinstance(payload,list) else payload.get("data",payload.get("items",payload.get("sessions"))) if isinstance(payload,dict) else None
        if isinstance(items,list):
            return prefix,items
    raise ValueError("OpenCode GUI 服务未提供可用的会话接口")


def opencode_live_http_sessions(project=None) -> list[dict]:
    """Probe running OpenCode Desktop / local HTTP server (`opencode serve`) in <150ms."""
    base = opencode_server_url()
    if not base:
        return []
    import httpx

    folder = str(Path(project).resolve()) if project else None
    rows: list[dict] = []
    with suppress(OSError, ValueError, httpx.HTTPError):
        _, items = opencode_endpoint(base, 0.15)
        for s in items[:40]:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("id") or "").strip()
            cwd = opencode_directory(s)
            if not sid or sid.startswith("-") or not cwd or not Path(cwd).is_dir():
                continue
            resolved = str(Path(cwd).resolve())
            if folder and resolved != folder:
                continue
            title = " ".join(str(s.get("title") or f"{Path(resolved).name} · OpenCode").split())[:60]
            time_obj = s.get("time") if isinstance(s.get("time"), dict) else {}
            updated = _parse_iso_ts(time_obj.get("updated") or s.get("updated_at") or s.get("updatedAt"))
            rows.append(
                {
                    "id": sid,
                    "title": title,
                    "project": resolved,
                    "updated_at": updated,
                    "surface": "gui_http",
                    "surface_label": "OpenCode GUI",
                    "delivery_mode": "http_api",
                    "server_url": base,
                }
            )
    rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
    return rows


def opencode_sessions(root=None):
    """Read OpenCode historical sessions from local SQLite (`~/.local/share/opencode/opencode.db`)."""
    xdg = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    db = Path(root) / "opencode.db" if root else (xdg / "opencode/opencode.db")
    if not db.is_file():
        return
    with (
        suppress(sqlite3.Error),
        closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as con,
    ):
        cols = {r[1] for r in con.execute("pragma table_info(session)")}
        if "id" not in cols:
            return
        cwd_col = "directory" if "directory" in cols else ("cwd" if "cwd" in cols else "''")
        title_col = "title" if "title" in cols else "''"
        upd_col = (
            "time_updated"
            if "time_updated" in cols
            else ("updated_at" if "updated_at" in cols else "0")
        )
        where = " where time_archived is null" if "time_archived" in cols else ""
        query = f"select id,{cwd_col},{title_col},{upd_col} from session{where} order by {upd_col} desc limit 120"
        for sid, cwd, title_val, upd in con.execute(query):
            if not sid or not cwd:
                continue
            meta = {
                "surface": "tui_history",
                "surface_label": "CLI 历史",
                "delivery_mode": "terminal_resume",
            }
            yield str(sid), str(cwd), str(title_val or ""), _parse_iso_ts(upd), "", meta


def pi_sessions():
    root = Path(
        os.getenv("PI_CODING_AGENT_SESSION_DIR", Path.home() / ".pi/agent/sessions")
    )
    if not root.is_dir():
        return
    entries: list[tuple[int, int, Path]] = []
    for p in root.glob("*/*.jsonl"):
        with suppress(OSError):
            st = p.stat()
            entries.append((st.st_mtime_ns, st.st_size, p))
    entries.sort(key=lambda x: x[0], reverse=True)
    for mtime_ns, size, p in entries[:120]:
        key = str(p)
        with _FILE_META_LOCK:
            hit = _PI_CACHE.get(key)
        if hit and hit[0] == mtime_ns and hit[1] == size:
            if hit[2] is not None:
                yield hit[2]
            continue
        parsed = None
        with suppress(OSError, ValueError, KeyError), p.open("rb") as f:
            header = json.loads(f.readline(8192))
            if isinstance(header, dict) and header.get("type") == "session":
                title = header.get("name") or header.get("title")
                for _ in range(40):
                    raw = f.readline(8192)
                    if not raw:
                        break
                    if b'"name"' in raw or b'"title"' in raw:
                        with suppress(ValueError):
                            ev = json.loads(raw)
                            if isinstance(ev, dict) and ev.get("type") in (
                                "session_info",
                                "session",
                            ):
                                title = ev.get("name") or ev.get("title") or title
                ts = _parse_iso_ts(header.get("timestamp")) or (float(mtime_ns) / 1e9)
                fallback = f"{Path(header['cwd']).name} · Pi"
                parsed = (header["id"], header["cwd"], title or fallback, ts, "")
        _cache_put(_PI_CACHE, key, (mtime_ns, size, parsed))
        if parsed is not None:
            yield parsed


def gemini_sessions():
    root = Path(os.getenv("GEMINI_HOME", Path.home() / ".gemini")) / "tmp"
    if not root.is_dir():
        return
    entries: list[tuple[int, int, Path]] = []
    for p in root.glob("*/chats/session-*.json"):
        with suppress(OSError):
            st = p.stat()
            entries.append((st.st_mtime_ns, st.st_size, p))
    entries.sort(key=lambda x: x[0], reverse=True)
    for mtime_ns, size, p in entries[:80]:
        key = str(p)
        with _FILE_META_LOCK:
            hit = _GEMINI_CACHE.get(key)
        if hit and hit[0] == mtime_ns and hit[1] == size:
            if hit[2] is not None:
                yield hit[2]
            continue
        parsed = None
        with suppress(OSError, ValueError, KeyError):
            data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict):
                sid = str(data.get("sessionId") or p.stem.removeprefix("session-"))
                cwd = data.get("projectPath") or data.get("cwd") or str(Path.home())
                title = data.get("summary") or data.get("title") or f"Gemini · {sid[:8]}"
                ts = _parse_iso_ts(
                    data.get("lastUpdated") or data.get("startTime")
                ) or (float(mtime_ns) / 1e9)
                parsed = (sid, cwd, title, ts, "")
        _cache_put(_GEMINI_CACHE, key, (mtime_ns, size, parsed))
        if parsed is not None:
            yield parsed


def agy_sessions(folder):
    from .agents import installed

    binary = installed("agy")
    if not binary:
        return
    result = subprocess.run(
        [binary, "conversations", "list", "--limit", "0", "--sort", "age"],
        capture_output=True,
        text=True,
        check=True,
        timeout=4,
    )
    for line in reversed(result.stdout.splitlines()):
        fields = line.split(None, 6)
        if fields:
            with suppress(ValueError):
                ts = (
                    _parse_iso_ts(f"{fields[3]}T{fields[4]}")
                    if len(fields) >= 5
                    else 0.0
                )
                yield (
                    str(uuid.UUID(fields[0])),
                    str(folder or Path.home()),
                    fields[-1]
                    if len(fields) == 7 and fields[-1] != "(untitled)"
                    else f"未命名 · {fields[3]} {fields[4]}"
                    if len(fields) >= 5
                    else None,
                    ts,
                    "",
                )


def _t3_registered_projects() -> list[Path]:
    """Read active T3 Code project workspace roots from local statev2.sqlite (read-only, <8ms)."""
    t3_home_env = os.getenv("T3CODE_HOME", "").strip()
    if not t3_home_env and os.getenv("PYTEST_CURRENT_TEST"):
        return []
    base = Path(t3_home_env).expanduser() if t3_home_env else (Path.home() / ".t3")
    db = base / "userdata/statev2.sqlite"
    if not db.is_file():
        return []
    roots: list[Path] = []
    with (
        suppress(sqlite3.Error, OSError),
        closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as con,
    ):
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "projection_projects" not in tables:
            return []
        if "orchestration_v2_projection_threads" in tables:
            query = """
                SELECT p.workspace_root
                FROM projection_projects p
                JOIN orchestration_v2_projection_threads t ON t.project_id = p.project_id
                WHERE p.deleted_at IS NULL AND p.archived_at IS NULL
                  AND t.deleted_at IS NULL AND t.archived_at IS NULL
                GROUP BY p.project_id
                ORDER BY MAX(t.updated_at) DESC
                LIMIT 20
            """
        else:
            query = """
                SELECT workspace_root
                FROM projection_projects
                WHERE deleted_at IS NULL AND archived_at IS NULL
                ORDER BY updated_at DESC
                LIMIT 20
            """
        for (ws,) in con.execute(query):
            if isinstance(ws, str) and ws.strip():
                roots.append(Path(ws.strip()))
    return roots


def _t3_project_candidates(project=None) -> list[str]:
    if project:
        return [str(Path(project).resolve())]
    seen: list[str] = []
    candidates: list[Path] = _t3_registered_projects()
    candidates.append(Path.home())
    with suppress(OSError):
        candidates.append(Path.cwd())
    with suppress(OSError, ValueError):
        from . import agents

        cfg = agents.settings()
        if cfg.get("project"):
            candidates.append(Path(cfg["project"]))
    for c in candidates:
        with suppress(OSError):
            resolved = str(c.expanduser().resolve())
            if Path(resolved).is_dir() and resolved not in seen:
                seen.append(resolved)
    return seen or [str(Path.home().resolve())]


def _t3_sessions_sqlite(project=None, *, history: bool = False) -> list[dict] | None:
    """Fast direct read of T3 Code's local statev2.sqlite (~5-35ms vs ~1,200ms CLI fan-out)."""
    if os.getenv("AGENTREVIEW_T3") or t3.command is not _ORIG_T3_COMMAND:
        return None
    t3_home_env = os.getenv("T3CODE_HOME", "").strip()
    if not t3_home_env and os.getenv("PYTEST_CURRENT_TEST"):
        return None
    base = Path(t3_home_env).expanduser() if t3_home_env else (Path.home() / ".t3")
    db = base / "userdata/statev2.sqlite"
    if not db.is_file():
        return None
    resolved_project = str(Path(project).expanduser().resolve()) if project else None
    with (
        suppress(sqlite3.Error, OSError),
        closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as con,
    ):
        cols = {
            r[1]
            for r in con.execute("PRAGMA table_info(orchestration_v2_projection_threads)")
        }
        if not {"thread_id", "project_id", "title", "payload_json", "updated_at"}.issubset(cols):
            return None
        prov_col = "t.provider_instance_id" if "provider_instance_id" in cols else "''"
        apt_col = "t.active_provider_thread_id" if "active_provider_thread_id" in cols else "''"
        params: list[str] = []
        where_proj = ""
        if resolved_project:
            where_proj = (
                " AND (p.workspace_root = ?"
                " OR json_extract(t.payload_json, '$.worktreePath') = ?)"
            )
            params.extend([resolved_project, resolved_project])
        query = f"""
            SELECT t.thread_id,
                   coalesce(nullif(json_extract(t.payload_json, '$.worktreePath'), ''), p.workspace_root),
                   t.title,
                   {prov_col},
                   t.updated_at,
                   t.created_at,
                   json_extract(t.payload_json, '$.settledOverride'),
                   json_extract(t.payload_json, '$.settledAt'),
                   json_extract(t.payload_json, '$.unsettledAt'),
                   {apt_col}
            FROM orchestration_v2_projection_threads t
            JOIN projection_projects p ON p.project_id = t.project_id
            WHERE p.deleted_at IS NULL AND p.archived_at IS NULL
              AND t.deleted_at IS NULL AND t.archived_at IS NULL
              AND json_extract(t.payload_json, '$.lineage.parentThreadId') IS NULL
              {where_proj}
            ORDER BY t.updated_at DESC
            LIMIT 300
        """
        rows: list[dict] = []
        seen_ids: set[str] = set()
        for (
            tid,
            t_proj,
            title_val,
            prov,
            upd,
            crt,
            s_over,
            s_at,
            u_at,
            apt,
        ) in con.execute(query, params):
            if not tid or tid in seen_ids:
                continue
            if s_over == "settled":
                settled = True
            elif s_over == "unsettled":
                settled = False
            else:
                settled = bool(s_at and (not u_at or str(s_at) > str(u_at)))
            if settled and not history:
                continue
            seen_ids.add(tid)
            row: dict = {
                "id": str(tid),
                "project": str(t_proj or resolved_project or ""),
                "title": " ".join(str(title_val or "未命名").split()),
            }
            if history:
                psid = ""
                if isinstance(apt, str) and ":native-thread:" in apt:
                    psid = apt.rsplit(":native-thread:", 1)[-1]
                row.update(
                    source="t3",
                    provider=str(prov or ""),
                    **({"provider_session_id": psid} if psid else {}),
                    settled=settled,
                    updated_at=_parse_iso_ts(upd or crt),
                    surface="gui_t3",
                    surface_label="T3 GUI",
                    delivery_mode="t3_ipc",
                )
            rows.append(row)
        return rows
    return None


def t3_sessions(project=None, *, history=False):
    """Settled is a completion marker. Archived threads and children stay hidden."""
    fast_rows = _t3_sessions_sqlite(project, history=history)
    if fast_rows is not None:
        return fast_rows
    folders = _t3_project_candidates(project)

    def _fetch_one(folder: str):
        try:
            threads = json.loads(
                t3.command("thread", "list", "--project", folder, "--json", timeout=4)
            )
            return folder, threads if isinstance(threads, list) else []
        except (FileNotFoundError, OSError, ValueError, subprocess.SubprocessError):
            return folder, []

    if len(folders) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(folders))) as pool:
            fetched = list(pool.map(_fetch_one, folders))
    else:
        fetched = [_fetch_one(folders[0])]

    rows = []
    seen_ids: set[str] = set()
    for folder, threads in fetched:
        for t in threads:
            if (
                not isinstance(t, dict)
                or not t.get("threadId")
                or t.get("archived")
                or t.get("parentThreadId")
            ):
                continue
            if t.get("settled") and not history:
                continue
            tid = t["threadId"]
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
            t_proj = (
                t.get("worktreePath")
                or t.get("workspacePath")
                or t.get("projectPath")
                or t.get("cwd")
                or folder
            )
            row = {
                "id": tid,
                "project": str(t_proj),
                "title": " ".join(str(t.get("title") or "未命名").split()),
            }
            if history:
                row.update(
                    source="t3",
                    provider=str(t.get("providerInstanceId") or ""),
                    **({"provider_session_id":t["providerSessionId"]} if isinstance(t.get("providerSessionId"),str) and t["providerSessionId"] else {}),
                    settled=bool(t.get("settled")),
                    updated_at=_parse_iso_ts(t.get("updatedAt") or t.get("createdAt")),
                    surface="gui_t3",
                    surface_label="T3 GUI",
                    delivery_mode="t3_ipc",
                )
            rows.append(row)
    if history and len(rows) > 1 and any(r.get("updated_at") for r in rows):
        rows.sort(key=lambda r: float(r.get("updated_at") or 0), reverse=True)
    return rows


def recent(agent, project=None, *, include_meta=False):
    """Return local candidates for explicit selection only."""
    result = []
    folder = Path(project).resolve() if project else None
    try:
        if agent == "codex":
            rows = codex_sessions(
                Path(os.getenv("CODEX_HOME", Path.home() / ".codex"))
                .expanduser()
                .resolve()
            )
        elif agent == "claude":
            rows = claude_sessions(
                Path(os.getenv("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
                / "projects"
            )
        elif agent == "pi":
            rows = pi_sessions()
        elif agent == "opencode":
            oc_home = os.getenv("OPENCODE_DATA_DIR")
            rows = opencode_sessions(Path(oc_home).expanduser().resolve() if oc_home else None)
        elif agent == "gemini":
            rows = gemini_sessions()
        elif agent == "agy":
            rows = agy_sessions(folder)
        elif agent == "t3":
            return t3_sessions(folder)[:60]
        else:
            return []
        for entry in rows:
            sid, cwd, title = entry[:3]
            updated_at = entry[3] if len(entry) > 3 else 0.0
            branch = entry[4] if len(entry) > 4 else ""
            extra_meta = entry[5] if len(entry) > 5 and isinstance(entry[5], dict) else {}
            if (
                not isinstance(cwd, str)
                or not Path(cwd).is_absolute()
                or not Path(cwd).is_dir()
            ):
                continue
            with suppress(ValueError, TypeError):
                if agent not in ("gemini", "opencode"):
                    sid = str(uuid.UUID(str(sid)))
                else:
                    sid = str(sid).strip()
                    if not sid or sid.startswith("-"):
                        continue
                path = Path(cwd).resolve()
                if folder and path != folder:
                    continue
                item = {
                    "id": sid,
                    "project": str(path),
                    "title": " ".join(str(title or "未命名").split())[:50],
                }
                if include_meta:
                    if updated_at:
                        item["updated_at"] = float(updated_at)
                    if branch:
                        item["branch"] = str(branch)[:60]
                    for mk in ("surface", "surface_label", "delivery_mode", "server_url"):
                        if extra_meta.get(mk):
                            item[mk] = extra_meta[mk]
                    if "surface" not in item:
                        item["surface"] = "tui_history"
                        item["surface_label"] = "CLI 历史"
                        item["delivery_mode"] = "terminal_resume"
                result.append(item)
                if len(result) >= 60:
                    break
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return result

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

    rows = []
    for key, (name, apps, aliases) in CATALOG.items():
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
                    "codex": "原终端直投 / 入队",
                    "claude": "原终端直投 / 续接",
                    "gemini": "原终端直投 / 启动",
                    "pi": "原终端直投 / 续接",
                    "agy": "终端续接",
                }.get(key)
                if binary
                else None
            )
            rows.append(
                {
                    "id": key,
                    "name": name if binary else Path(app).stem,
                    "binary": binary,
                    "app": app,
                    "mode": mode or "复制",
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
            query = f"select id,cwd,substr({title},1,80),{updated_col},{branch_col} from threads where archived=0"
            if "agent_role" in cols:
                query += " and agent_role is null"
            for sid, cwd, title, updated_at, branch in con.execute(
                query + " order by updated_at desc limit 300"
            ):
                yield sid, cwd, title, _parse_iso_ts(updated_at), (branch or "")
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
            cwd = custom_title = ai_title = slug = None
            has_main_event = False
            saw_any = False
            for idx, line in enumerate(f):
                if idx >= 4000:
                    break
                if len(line) > 32768:
                    continue
                want_cwd = cwd is None and b'"cwd"' in line
                want_title = (
                    b'"customTitle"' in line
                    or b'"aiTitle"' in line
                    or b'"slug"' in line
                )
                if not want_cwd and not want_title:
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
                    if isinstance(event.get("customTitle"), str) and event["customTitle"].strip():
                        custom_title = event["customTitle"]
                    if isinstance(event.get("aiTitle"), str) and event["aiTitle"].strip():
                        ai_title = event["aiTitle"]
                    if isinstance(event.get("slug"), str) and event["slug"].strip():
                        slug = event["slug"]
            title = custom_title or ai_title or slug
            if cwd and (has_main_event or not saw_any):
                parsed = (sid, cwd, title, float(mtime_ns) / 1e9, "")
        _cache_put(_CLAUDE_CACHE, key, (mtime_ns, size, parsed))
        if parsed is not None:
            yield parsed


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


def _t3_project_candidates(project=None) -> list[str]:
    if project:
        return [str(Path(project).resolve())]
    seen: list[str] = []
    candidates = [Path.home()]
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


def t3_sessions(project=None, *, history=False):
    """Settled is a completion marker. Archived threads and children stay hidden."""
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
        with ThreadPoolExecutor(max_workers=min(3, len(folders))) as pool:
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
                t.get("projectPath")
                or t.get("workspacePath")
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
                    settled=bool(t.get("settled")),
                    updated_at=_parse_iso_ts(t.get("updatedAt") or t.get("createdAt")),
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
            if (
                not isinstance(cwd, str)
                or not Path(cwd).is_absolute()
                or not Path(cwd).is_dir()
            ):
                continue
            with suppress(ValueError, TypeError):
                if agent != "gemini":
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
                result.append(item)
                if len(result) >= 60:
                    break
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return result

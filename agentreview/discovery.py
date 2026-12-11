"""Local discovery. No agent execution, account probing or transcript export."""

import json
import os
import sqlite3
import subprocess
import uuid
from contextlib import closing, suppress
from pathlib import Path

from . import t3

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
                    "codex": "入队或续接",
                    "claude": "终端续接",
                    "gemini": "终端启动",
                    "pi": "终端续接",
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
            query = f"select id,cwd,substr({title},1,80) from threads where archived=0"
            if "agent_role" in cols:
                query += " and agent_role is null"
            for sid, cwd, title in con.execute(
                query + " order by updated_at desc limit 300"
            ):
                yield sid, cwd, title
            return


def claude_sessions(root):
    # Read bounded metadata from the beginning/end. Never use message bodies as titles.
    paths = [
        (p.stat().st_mtime, p)
        for p in root.glob("*/*.jsonl")
        if p.is_file() and not p.is_symlink()
    ]
    for _, p in sorted(paths, reverse=True)[:200]:
        with suppress(OSError, ValueError), p.open("rb") as f:
            sid = str(uuid.UUID(p.stem))
            head = f.read(32768)
            f.seek(max(len(head), p.stat().st_size - 8192))
            cwd = title = None
            for line in head.splitlines() + f.read(8192).splitlines():
                with suppress(ValueError):
                    event = json.loads(line)
                    if not isinstance(event, dict) or event.get("isSidechain"):
                        continue
                    cwd = cwd or event.get("cwd")
                    title = (
                        event.get("customTitle")
                        or event.get("aiTitle")
                        or event.get("slug")
                        or title
                    )
            if cwd:
                yield sid, cwd, title


def pi_sessions():
    root = Path(
        os.getenv("PI_CODING_AGENT_SESSION_DIR", Path.home() / ".pi/agent/sessions")
    )
    for p in sorted(
        root.glob("*/*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True
    )[:120]:
        with suppress(OSError, ValueError, KeyError), p.open("rb") as f:
            header = json.loads(f.readline(8192))
            if isinstance(header, dict) and header.get("type") == "session":
                yield header["id"], header["cwd"], header.get("timestamp")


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
                yield (
                    str(uuid.UUID(fields[0])),
                    str(folder or Path.home()),
                    fields[-1]
                    if len(fields) == 7 and fields[-1] != "(untitled)"
                    else f"未命名 · {fields[3]} {fields[4]}"
                    if len(fields) >= 5
                    else None,
                )


def t3_sessions(project=None, *, history=False):
    """Settled is a completion marker. Archived threads and children stay hidden."""
    folder = str(Path(project or Path.home()).resolve())
    try:
        threads = json.loads(
            t3.command("thread", "list", "--project", folder, "--json", timeout=4)
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if not isinstance(threads, list):
        return []
    rows = []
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
        row = {
            "id": t["threadId"],
            "project": folder,
            "title": " ".join(str(t.get("title") or "未命名").split()),
        }
        if history:
            row.update(
                source="t3",
                provider=str(t.get("providerInstanceId") or ""),
                settled=bool(t.get("settled")),
            )
        rows.append(row)
    return rows


def recent(agent, project=None):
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
        elif agent == "agy":
            rows = agy_sessions(folder)
        elif agent == "t3":
            return t3_sessions(folder)[:60]
        else:
            return []
        for sid, cwd, title in rows:
            if (
                not isinstance(cwd, str)
                or not Path(cwd).is_absolute()
                or not Path(cwd).is_dir()
            ):
                continue
            with suppress(ValueError, TypeError):
                sid = str(uuid.UUID(str(sid)))
                path = Path(cwd).resolve()
                if folder and path != folder:
                    continue
                result.append(
                    {
                        "id": sid,
                        "project": str(path),
                        "title": " ".join(str(title or "未命名").split())[:50],
                    }
                )
                if len(result) >= 60:
                    break
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return result

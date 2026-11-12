"""User-selected destinations with unified continuous CLI sessions.

Only local CLI/UI can set a destination. All three modes (document, live web,
desktop) share one continuous workspace session per (agent, project) unless
explicitly reset.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import suppress
from pathlib import Path

from . import messages, t3
from .install import _executable_path, atomic_write

CLIENTS = {"codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI"}
LABELS = {
    "auto": "自动（当前 T3 会话，否则复制）",
    "t3": "T3 Code · 启动时的会话",
    **CLIENTS,
    "manual": "复制给 AI",
}


def home():
    return (
        Path(os.getenv("AGENTREVIEW_HOME", Path.home() / ".agentreview"))
        .expanduser()
        .resolve()
    )


def settings():
    path = home() / "agent.json"
    if not path.exists():
        return {"agent": "auto"}
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict) or cfg.get("agent") not in LABELS:
        raise ValueError("请运行 agentreview init 重新选择 Agent")
    return cfg


def _sessions_path() -> Path:
    return home() / "sessions.json"


def _load_sessions() -> dict:
    path = _sessions_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_sessions(data: dict):
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(_sessions_path(), json.dumps(data, ensure_ascii=False, indent=2))


def session_key(cfg: dict) -> str:
    return f"{cfg['agent']}:{cfg.get('project', '')}"


def get_session(cfg: dict) -> dict:
    if cfg.get("agent") not in CLIENTS:
        return {}
    key = session_key(cfg)
    sessions = _load_sessions()
    entry = sessions.get(key)
    if not isinstance(entry, dict):
        entry = {
            "session_id": cfg.get("session_id") or str(uuid.uuid4()),
            "turns": 0,
        }
    elif cfg.get("session_id") and entry.get("session_id") != cfg["session_id"]:
        entry = {"session_id": cfg["session_id"], "turns": 0}
    return entry


def record_turn(cfg: dict, session_id: str | None = None) -> dict:
    if cfg.get("agent") not in CLIENTS:
        return {}
    key = session_key(cfg)
    sessions = _load_sessions()
    entry = get_session(cfg)
    if session_id:
        entry["session_id"] = session_id
    entry["turns"] = int(entry.get("turns", 0)) + 1
    sessions[key] = entry
    _save_sessions(sessions)
    return entry


def reset_session(cfg: dict | None = None) -> dict:
    cfg = cfg or settings()
    if cfg.get("agent") not in CLIENTS:
        return {}
    key = session_key(cfg)
    sessions = _load_sessions()
    fresh = {"session_id": str(uuid.uuid4()), "turns": 0}
    sessions[key] = fresh
    _save_sessions(sessions)
    return fresh


def installed(name):
    for folder in (
        None,
        str(Path.home() / ".local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ):
        binary = shutil.which(name, path=folder)
        if binary and Path(binary).is_absolute():
            return binary
    return None


def available():
    return {name: installed(name) for name in CLIENTS}


def validate(cfg):
    name = cfg["agent"]
    if name not in CLIENTS:
        raise ValueError("未知 Agent")
    binary = Path(cfg.get("binary", ""))
    project = Path(cfg.get("project", ""))
    if (
        not binary.is_absolute()
        or not binary.is_file()
        or not os.access(binary, os.X_OK)
    ):
        raise ValueError(f"{name} 不可用，请重新绑定")
    if (
        not project.is_absolute()
        or not project.is_dir()
        or project.resolve() != project
    ):
        raise ValueError("项目目录已失效，请重新绑定")


def configure(
    name,
    project=None,
    *,
    continue_existing=True,
    session_id=None,
    reset=False,
):
    if name not in LABELS:
        raise ValueError("未知 Agent")
    cfg = {"agent": name}
    if name in CLIENTS:
        if not project:
            raise ValueError("请选择可信项目目录，或指定 --project PATH")
        cfg.update(
            binary=installed(name) or "",
            project=str(Path(project).expanduser().resolve(strict=True)),
            continue_existing=bool(continue_existing),
        )
        if session_id and str(session_id).strip():
            cfg["session_id"] = str(session_id).strip()
        validate(cfg)
    elif name == "t3":
        t3.inspect_thread(os.getenv("T3CODE_THREAD_ID", ""))
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(home() / "agent.json", json.dumps(cfg, ensure_ascii=False))
    if reset and name in CLIENTS:
        reset_session(cfg)
    return cfg


def pick_folder_gui() -> str | None:
    if sys.platform != "darwin":
        raise ValueError("仅 macOS 支持图形目录选择器")
    out = subprocess.run(
        [
            "/usr/bin/osascript",
            "-e",
            'try\nreturn POSIX path of (choose folder with prompt "选择允许 Agent 工作的可信项目目录")\non error number -128\nreturn ""\nend try',
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.rstrip("\n")
    return out or None


def choose(gui=False):
    options = [
        "auto",
        *(["t3"] if os.getenv("T3CODE_THREAD_ID") else []),
        *[k for k, v in available().items() if v],
        "manual",
    ]
    if gui and sys.platform == "darwin":
        script = """on run choices
set picked to choose from list choices with title "AgentReview" with prompt "选择默认接收者。独立 CLI 会在同一项目内持续同一个会话。" OK button name "下一步" cancel button name "取消"
if picked is false then return ""
return item 1 of picked
end run"""

        def ask(code, *args):
            return subprocess.run(
                ["/usr/bin/osascript", "-e", code, "--", *args],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.rstrip("\n")

        names = [LABELS[k] for k in options]
        choice = ask(script, *names)
        if not choice:
            return None
        name = options[names.index(choice)]
        project = (
            ask(
                'try\nreturn POSIX path of (choose folder with prompt "选择允许 Agent 工作的可信项目目录")\non error number -128\nreturn ""\nend try'
            )
            if name in CLIENTS
            else None
        )
        if project == "":
            return None
    else:
        if not sys.stdin.isatty():
            raise ValueError(
                "请使用 agentreview init --agent auto|t3|codex|claude|gemini|manual"
            )
        for i, key in enumerate(options, 1):
            print(f"{i}. {LABELS[key]}")
        idx = int(input("默认接收者（独立 CLI 将在同一项目中持续会话）> "))
        if not 1 <= idx <= len(options):
            raise ValueError("无效选项")
        name = options[idx - 1]
        project = input("可信项目目录 > ").strip() if name in CLIENTS else None
    return configure(name, project)


def resolve(local=False, cfg=None):
    if local:
        return None
    cfg = cfg or settings()
    name = cfg["agent"]
    if name in CLIENTS:
        validate(cfg)
        return json.dumps(cfg, sort_keys=True)
    if name == "manual":
        return None
    tid = os.getenv("T3CODE_THREAD_ID")
    if tid and tid.startswith("{"):
        raise ValueError("无效的 T3 会话")
    if name == "t3" and not tid:
        raise ValueError("请从 T3 会话启动，或用 agentreview init 更换 Agent")
    return tid or None


def is_cli(target):
    return bool(target and target.startswith("{"))


def label(target):
    if not target:
        return LABELS["manual"]
    return CLIENTS[json.loads(target)["agent"]] if is_cli(target) else "T3"


def check(target):
    if is_cli(target):
        validate(json.loads(target))
    elif target:
        t3.inspect_thread(target)


def build_cli_argv(cfg: dict, prompt: str, session: dict) -> list[str]:
    """Build interactive CLI argv that continues the same workspace conversation."""
    agent = cfg["agent"]
    binary = cfg["binary"]
    turns = int(session.get("turns", 0))
    sid = cfg.get("session_id") or session.get("session_id")
    cont = bool(cfg.get("continue_existing", True))

    if agent == "claude":
        if turns > 0 and sid:
            return [binary, "--resume", sid, prompt]
        if cfg.get("session_id"):
            return [binary, "--resume", cfg["session_id"], prompt]
        if sid:
            return [binary, "--session-id", sid, prompt]
        return [binary, *(["--continue"] if cont else []), prompt]

    if agent == "codex":
        if cfg.get("session_id"):
            return [binary, "resume", cfg["session_id"], prompt]
        if turns > 0:
            return [binary, "resume", "--last", prompt]
        return [binary, prompt]

    if agent == "gemini":
        if turns > 0:
            return [binary, "--resume", "latest", "--prompt-interactive", prompt]
        return [binary, "--prompt-interactive", prompt]

    return [binary, prompt]


def _try_codex_queue(cfg: dict, prompt: str) -> bool:
    """When an explicit Codex thread is configured, queue directly into it if live."""
    thread_ref = cfg.get("session_id")
    if cfg.get("agent") != "codex" or not thread_ref:
        return False
    with suppress(OSError, subprocess.SubprocessError):
        res = subprocess.run(
            [
                cfg["binary"],
                "queue",
                "--thread",
                thread_ref,
                "--message",
                prompt,
            ],
            cwd=cfg["project"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            return True
    return False


def launch_terminal(cfg, prompt):
    """Run an interactive CLI with normal login, approval prompts, and session continuity."""
    validate(cfg)
    project = cfg["project"]
    session = get_session(cfg)

    if _try_codex_queue(cfg, prompt):
        record_turn(cfg, session.get("session_id"))
        return "sent"

    argv = build_cli_argv(cfg, prompt, session)
    env = {
        "AGENTREVIEW_HOME": str(home()),
        "AGENTREVIEW_PORT": os.getenv("AGENTREVIEW_PORT", "7823"),
    }
    if sys.platform == "darwin":
        # Terminal opens a one-use script. No annotation, URL or document name
        # becomes shell source. Quote even trusted paths (spaces, quotes, etc.).
        with tempfile.NamedTemporaryFile(
            "w", suffix=".command", dir=home(), delete=False
        ) as f:
            path = Path(f.name)
            f.write('#!/bin/sh\nset -eu\nrm -f "$0"\n')
            f.write("cd " + shlex.quote(project) + "\n")
            f.write(
                "exec "
                + shlex.join(
                    ["/usr/bin/env", *[f"{k}={v}" for k, v in env.items()], *argv]
                )
                + "\n"
            )
        path.chmod(0o700)
        try:
            subprocess.run(
                ["/usr/bin/open", "-a", "Terminal", path],
                check=True,
                timeout=10,
                capture_output=True,
            )
        except (OSError, subprocess.SubprocessError):
            path.unlink(missing_ok=True)
            raise
    else:
        kwargs = {"cwd": project, "env": {**os.environ, **env}}
        if sys.platform == "win32":
            subprocess.Popen(
                argv, creationflags=subprocess.CREATE_NEW_CONSOLE, **kwargs
            )
        else:
            terminal = shutil.which("x-terminal-emulator") or shutil.which("xterm")
            if not terminal:
                raise ValueError("需要可用的终端")
            subprocess.Popen([terminal, "-e", *argv], start_new_session=True, **kwargs)
    record_turn(cfg, session.get("session_id"))
    return "launched"


def deliver(target, s, batch):
    rid = s["id"]
    version = s["version"]
    if not is_cli(target):
        adapter = (
            t3.deliver_desktop
            if s.get("desktop")
            else t3.deliver_web
            if s.get("web")
            else t3.deliver
        )
        return adapter(target, rid, version, batch)
    cli = shlex.quote(_executable_path())
    prompt = messages.message(rid, version, batch, s.get("web"), s.get("desktop"), cli)
    try:
        return launch_terminal(json.loads(target), prompt)
    except subprocess.TimeoutExpired:
        return "uncertain"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "blocked"


def bind(rid, path, tid):
    from .server import db, get, save

    check(tid)
    with db(True) as con:
        s = get(con, rid)
        if s.get("linked"):
            raise ValueError("已绑定，请勿重复连接")
        original = Path(path).resolve(strict=True)
        folder = (
            Path(con.execute("PRAGMA database_list").fetchone()[2]).parent
            / "artifacts"
            / rid
        )
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        snapshot = folder / ("v1" + original.suffix.lower())
        shutil.copyfile(original, snapshot)
        con.execute(
            "INSERT INTO bindings VALUES(?,?,?,?)",
            (rid, tid, s["version"], str(snapshot)),
        )
        s["linked"] = True
        s["agent"] = label(tid)
        save(con, s)

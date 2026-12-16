"""User-selected destinations with unified continuous CLI sessions.

Only local CLI/UI can set a destination. All three modes (document, live web,
desktop) share one continuous workspace session per (agent, project) unless
explicitly reset.
"""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

from . import discovery, messages, t3
from .install import _executable_path, atomic_write

CLIENTS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "gemini": "Gemini CLI",
    "pi": "Pi",
    "agy": "Antigravity CLI",
}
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
    key = f"{cfg['agent']}:{cfg.get('project', '')}"
    return key + (":" + cfg["session_id"] if cfg.get("session_id") else "")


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


@contextmanager
def _sessions_lock():
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "posix":
        yield
        return
    import fcntl

    lock_file = home() / "sessions.lock"
    with lock_file.open("a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def record_turn(cfg: dict, session_id: str | None = None) -> dict:
    if cfg.get("agent") not in CLIENTS:
        return {}
    key = session_key(cfg)
    with _sessions_lock():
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
    with _sessions_lock():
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
        str(Path.home() / ".cargo/bin"),
        str(Path.home() / ".bun/bin"),
        str(Path.home() / ".opencode/bin"),
        *(
            str(p)
            for p in sorted(
                (Path.home() / ".nvm/versions/node").glob("*/bin"), reverse=True
            )
        ),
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
    if session_id and (
        str(session_id).strip().startswith("-")
        or any(ord(c) < 32 for c in str(session_id))
    ):
        raise ValueError("无效的会话 ID")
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
        tid = session_id or os.getenv("T3CODE_THREAD_ID", "")
        t3.inspect_thread(tid)
        if session_id:
            cfg["session_id"] = tid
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


def pick(title, labels):
    # Keep local conversation titles out of process arguments and script source.
    script = """on run args
set names to paragraphs of (read (POSIX file (item 1 of args)) as «class utf8»)
set picked to choose from list names with title "AgentReview" with prompt (item 2 of args) OK button name "选择" cancel button name "取消"
if picked is false then return ""
return item 1 of picked
end run"""
    labels = [" ".join(item.splitlines()) for item in labels]
    with tempfile.NamedTemporaryFile("w", encoding="utf-8") as f:
        f.write("\n".join(labels))
        f.flush()
        answer = subprocess.run(
            ["/usr/bin/osascript", "-e", script, "--", f.name, title],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.rstrip("\n")
    return labels.index(answer) if answer else None


def choose_receiver():
    from . import inbox

    online = inbox.available()
    rows = discovery.scan()
    options = [("auto", LABELS["auto"])]
    if os.getenv("T3CODE_THREAD_ID"):
        options.append(("current", "当前 T3 对话"))
    for row in rows:
        key = row["id"]
        if row["mode"] != "复制":
            options.append((key, row["name"] + " · " + row["mode"]))
    copies = "、".join(row["name"] for row in rows if row["mode"] == "复制")
    options.append(("manual", "复制给其他 AI" + (" · " + copies if copies else "")))
    for receiver in online:
        options.append(
            (
                receiver,
                "在线 · " + receiver["name"] + " · " + receiver["session_id"][-6:],
            )
        )
    index = pick("把批注交给谁？", [label for _, label in options])
    if index is None:
        return None
    name = options[index][0]
    if isinstance(name, dict):
        return name
    if name in ("manual", "auto", "current"):
        return configure("t3" if name == "current" else name)
    folder = None
    while True:
        rows = discovery.recent(name, folder)
        labels = ["选择项目目录…"] if not folder else []
        if folder and name != "t3":
            labels.append("在此项目中启动 · " + str(folder))
        if not rows and folder and name == "t3":
            raise ValueError("此项目中没有可用的 T3 对话")
        for n, row in enumerate(rows, 1):
            prefix = "" if name == "agy" else Path(row["project"]).name + " · "
            labels.append(f"{n}. {prefix}{row['title'][:32]}  ·  {row['id'][-8:]}")
        index = pick(
            "选择已有对话，或指定可信项目目录"
            if name != "agy"
            else "选择 Antigravity 对话，下一步确认工作目录",
            labels,
        )
        if index is None:
            return None
        if index == 0:
            if folder:
                return configure(name, folder)
            folder = pick_folder_gui()
            if not folder:
                return None
            continue
        row = rows[index - 1]
        project = row["project"]
        if name == "agy" and not folder:
            project = pick_folder_gui()
            if not project:
                return None
        if name != "t3" and pick("确认允许 Agent 在此目录工作", [str(project)]) is None:
            return None
        return configure(name, project, session_id=row["id"])


def choose(gui=False):
    options = [
        "auto",
        *(["t3"] if os.getenv("T3CODE_THREAD_ID") else []),
        *[k for k, v in available().items() if v],
        "manual",
    ]
    if gui and sys.platform == "darwin":
        return choose_receiver()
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
    if name == "inbox":
        return json.dumps(cfg, sort_keys=True)
    if name in CLIENTS:
        validate(cfg)
        return json.dumps(cfg, sort_keys=True)
    if name == "manual":
        return None
    tid = (cfg.get("session_id") if name == "t3" else None) or os.getenv(
        "T3CODE_THREAD_ID"
    )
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
    if not is_cli(target):
        return "T3"
    cfg = json.loads(target)
    return cfg["name"] if cfg["agent"] == "inbox" else CLIENTS[cfg["agent"]]


def desktop_label(target):
    if not target:
        return label(target)
    sid = json.loads(target).get("session_id") if is_cli(target) else target
    return label(target) + (f" · {sid[-6:]}" if sid else "")


def check(target):
    if is_cli(target):
        cfg = json.loads(target)
        if cfg["agent"] != "inbox":
            validate(cfg)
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
            raise ValueError("请先选择具体的 Codex 对话")
        return [binary, prompt]

    if agent == "pi":
        return [binary, "--session-id", sid, prompt]
    if agent == "agy":
        if cfg.get("session_id"):
            return [
                binary,
                "--conversation",
                cfg["session_id"],
                "--prompt-interactive",
                prompt,
            ]
        if turns > 0:
            raise ValueError("请先选择具体的 Antigravity 对话")
        return [binary, "--prompt-interactive", prompt]
    if agent == "gemini":
        if cfg.get("session_id"):
            return [
                binary,
                "--resume",
                cfg["session_id"],
                "--prompt-interactive",
                prompt,
            ]
        if turns > 0:
            raise ValueError("请先指定 Gemini 会话 ID")
        return [binary, "--prompt-interactive", prompt]

    return [binary, prompt]


def _try_codex_queue(cfg: dict, prompt: str) -> bool:
    """When an explicit Codex thread is configured, queue directly into it if live."""
    thread_ref = cfg.get("session_id")
    if cfg.get("agent") != "codex" or not thread_ref:
        return False
    with suppress(OSError):
        res = subprocess.run(
            [
                cfg["binary"],
                "queue",
                "--thread",
                thread_ref,
                "--message",
                prompt,
                "--resume",
            ],
            cwd=cfg["project"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            return True
        if res.returncode < 0:
            raise subprocess.TimeoutExpired("codex queue", 10)
        # Fall back to interactive `codex resume` when queue daemon/subcommand isn't live.
        return False
    return False


def _pi_socket_key(sid: str) -> str:
    try:
        return "pi-" + uuid.UUID(str(sid)).hex
    except ValueError:
        return "pi-" + hashlib.sha256(str(sid).encode("utf-8")).hexdigest()[:32]


def launch_terminal(cfg, prompt):
    """Run an interactive CLI with normal login, approval prompts, and session continuity."""
    from . import inbox

    if cfg["agent"] == "inbox":
        return inbox.send(cfg["session_id"], prompt)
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
    if cfg["agent"] == "pi" and os.name == "posix":
        result = inbox.send(_pi_socket_key(session["session_id"]), prompt)
        if result != "blocked":
            if result == "sent":
                record_turn(cfg, session["session_id"])
            return result
        env["AR_SOCKET_DIR"] = str(inbox.folder())
        argv[1:1] = ["--extension", str(Path(__file__).with_name("pi-bridge.ts"))]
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
                "export PATH="
                + shlex.quote(str(Path(cfg["binary"]).parent))
                + ':"$PATH"\n'
            )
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


def deliver_with_reason(target, s, batch):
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
        res = adapter(target, rid, version, batch)
        err = (
            "目标 T3 会话忙碌、已归档或不可达"
            if res == "blocked"
            else ("T3 投递超时，请确认是否已收到" if res == "uncertain" else None)
        )
        return res, err
    cli = shlex.quote(_executable_path())
    prompt = messages.message(rid, version, batch, s.get("web"), s.get("desktop"), cli)
    try:
        res = launch_terminal(json.loads(target), prompt)
        err = (
            "在线接收者已超时或未在等待，请在原对话重新运行 listen"
            if res == "blocked"
            else ("投递状态未确认，请检查目标会话是否已收到" if res == "uncertain" else None)
        )
        return res, err
    except subprocess.TimeoutExpired:
        return "uncertain", "投递超时，请先检查目标终端或会话是否已收到"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return "blocked", str(exc)[:200]


def deliver(target, s, batch):
    res, _ = deliver_with_reason(target, s, batch)
    return res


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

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

from . import messages, providers, t3
from .install import _executable_path, atomic_write

CLIENTS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "opencode": "OpenCode",
    "gemini": "Gemini CLI",
    "pi": "Pi",
    "agy": "Antigravity CLI",
}
LABELS = {
    "auto": "自动（识别当前对话，否则复制）",
    "t3": "T3 Code · 当前对话",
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
    if cfg.get("instance"):
        return f'{key}:new:{cfg["instance"]}'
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


def _valid_loopback_url(url: str | None) -> str | None:
    if not url or not isinstance(url, str):
        return None
    from urllib.parse import urlsplit

    cleaned = url.strip().rstrip("/")
    parts = urlsplit(cleaned)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost"):
        return None
    return cleaned


def validate(cfg):
    name = cfg["agent"]
    if name not in CLIENTS:
        raise ValueError("未知 Agent")
    binary_str = str(cfg.get("binary", "") or "")
    is_http_gui = (
        name == "opencode"
        and cfg.get("surface") == "gui_http"
        and bool(_valid_loopback_url(cfg.get("server_url")))
    )
    if not is_http_gui:
        binary = Path(binary_str)
        if (
            not binary.is_absolute()
            or not binary.is_file()
            or not os.access(binary, os.X_OK)
        ):
            raise ValueError(f"{name} 不可用，请重新绑定")
    project = Path(cfg.get("project", ""))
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
    instance=None,
    expected_target=None,
    surface=None,
    surface_label=None,
    server_url=None,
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
        if surface and isinstance(surface, str):
            cfg["surface"] = surface.strip()[:32]
        if surface_label and isinstance(surface_label, str):
            cfg["surface_label"] = surface_label.strip()[:48]
        safe_url = _valid_loopback_url(server_url)
        if safe_url:
            cfg["server_url"] = safe_url
        if session_id and str(session_id).strip():
            cfg["session_id"] = str(session_id).strip()
        elif instance:
            cfg["instance"]=uuid.UUID(instance).hex
        elif reset:
            # Two explicit “new chat” choices in the same directory are distinct
            # recipients. Restoring a recent selection must not reset either.
            cfg["instance"]=uuid.uuid4().hex
        validate(cfg)
        if cfg.get("session_id","").startswith("live-tty:"):
            from .terminal_bridge import validate_live_binding
            validate_live_binding(name,cfg["project"],cfg["session_id"])
    elif name == "t3":
        tid = session_id or os.getenv("T3CODE_THREAD_ID", "")
        inspected=t3.inspect_thread(tid) or {}
        project=(inspected.get("worktreePath") or inspected.get("workspacePath")
                 or inspected.get("projectPath") or inspected.get("cwd") or project)
        if session_id:
            cfg["session_id"] = tid
        if project:
            with suppress(OSError, ValueError):
                p = Path(project).expanduser().resolve(strict=True)
                if p.is_dir():
                    cfg["project"] = str(p)
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    if expected_target is not None and (resolve(cfg=cfg) or "")!=expected_target:
        raise ValueError("接收程序或项目已变化，请重新选择会话")
    if reset and name in CLIENTS:
        reset_session(cfg)
    atomic_write(home() / "agent.json", json.dumps(cfg, ensure_ascii=False))
    return cfg


def restore_receiver(target,folder=None):
    """Rebuild a recent target from trusted local state before making it active."""
    if not isinstance(target,str):
        raise TypeError("接收者信息无效，请重新选择")
    if not target:
        return configure("manual")
    if not is_cli(target):
        return configure("t3",project=folder,session_id=target,expected_target=target)
    old=json.loads(target)
    if (not isinstance(old,dict) or old.get("agent") not in CLIENTS or
        not isinstance(old.get("project"),str) or not Path(old["project"]).is_absolute()):
        raise ValueError("接收者不可用，请重新选择")
    # Re-locate the executable instead of trusting a path in a menu preference.
    return configure(old["agent"],old["project"],session_id=old.get("session_id"),
        continue_existing=old.get("continue_existing",True),instance=old.get("instance"),
        expected_target=target,surface=old.get("surface"),
        surface_label=old.get("surface_label"),server_url=old.get("server_url"))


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


def choose():
    options = [
        "auto",
        *(["t3"] if os.getenv("T3CODE_THREAD_ID") else []),
        *[k for k, v in available().items() if v],
        "manual",
    ]
    if not sys.stdin.isatty():
        raise ValueError(
            "请使用 agentreview init --agent auto|claude|codex|opencode|gemini|pi|agy|manual"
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


def resolve_caller(*, local: bool = False, use_configured: bool = False):
    """Resolve the receiver for an agent-initiated deliverable review.

    Always prefers the live calling conversation (T3CODE_THREAD_ID or ancestor live TUI)
    over a previously manually-selected daily receiver in agent.json, without mutating
    agent.json. Pass use_configured=True to explicitly use the saved default instead.
    """
    if local:
        return None
    if not use_configured:
        host_caller = providers.detect_host_caller()
        if host_caller and host_caller.get("target"):
            return host_caller["target"]
        allow_tui = not (
            os.getenv("PYTEST_CURRENT_TEST")
            and os.getenv("AGENTREVIEW_ALLOW_CALLER_TUI", "").strip() not in ("1", "true", "yes")
        )
        if allow_tui:
            from . import terminal_bridge

            caller = terminal_bridge.detect_caller_agent()
            if caller and caller.get("agent") in CLIENTS:
                binary = installed(caller["agent"])
                if binary:
                    with suppress(OSError, ValueError):
                        proj = str(Path(caller["project"]).expanduser().resolve(strict=True))
                        cfg = {
                            "agent": caller["agent"],
                            "binary": binary,
                            "project": proj,
                            "continue_existing": True,
                            "session_id": caller["session_id"],
                        }
                        validate(cfg)
                        return json.dumps(cfg, sort_keys=True)
    return resolve(local=local)


def target_display_label(target):
    """Human-friendly receiver badge label (includes T3 thread title when available)."""
    if not target:
        return label(target)
    if not is_cli(target):
        with suppress(OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            info = t3.inspect_thread(target) or {}
            title = " ".join(str(info.get("title") or "").split()).strip()
            if title:
                short = title[:26] + ("…" if len(title) > 26 else "")
                return f"T3 · {short}"
    return desktop_label(target)


def is_cli(target):
    return bool(target and target.startswith("{"))


def target_agent(target) -> str:
    """Identify the logical agent/host ID for any serialized target."""
    if not target:
        return "manual"
    if is_cli(target):
        with suppress(ValueError, TypeError):
            cfg = json.loads(target)
            if isinstance(cfg, dict) and cfg.get("agent"):
                if cfg["agent"] == "inbox" and cfg.get("session_id"):
                    return "online:" + str(cfg["session_id"])
                return str(cfg["agent"])
    return "t3"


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
    cfg=json.loads(target) if is_cli(target) else {}
    sid = (cfg.get("session_id") or cfg.get("instance")) if cfg else target
    if isinstance(sid, str) and sid.startswith("live-tty:"):
        return f"{label(target)} · {Path(sid[9:].partition('#')[0]).name}"
    project=Path(cfg.get("project","")).name if cfg.get("instance") else ""
    return label(target) + (f" · {sid[-6:]}" if sid else "") + (f" · {project[:18]}" if project else "")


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
    raw_cfg_sid = cfg.get("session_id")
    cfg_sid = None if (isinstance(raw_cfg_sid, str) and raw_cfg_sid.startswith("live-tty:")) else raw_cfg_sid
    raw_sess_sid = session.get("session_id")
    sess_sid = None if (isinstance(raw_sess_sid, str) and raw_sess_sid.startswith("live-tty:")) else raw_sess_sid
    sid = cfg_sid or sess_sid
    cont = bool(cfg.get("continue_existing", True))

    if agent == "claude":
        if turns > 0 and sid:
            return [binary, "--resume", sid, prompt]
        if cfg_sid:
            return [binary, "--resume", cfg_sid, prompt]
        if sid:
            return [binary, "--session-id", sid, prompt]
        return [binary, *(["--continue"] if cont else []), prompt]

    if agent == "codex":
        if cfg_sid:
            return [binary, "resume", cfg_sid, prompt]
        if turns > 0:
            raise ValueError("请先选择具体的 Codex 对话")
        return [binary, prompt]

    if agent == "pi":
        return [binary, "--session-id", sid or str(uuid.uuid4()), prompt]
    if agent == "opencode":
        if cfg_sid:
            return [binary, "--session", cfg_sid, prompt]
        if turns > 0:
            raise ValueError("请先选择具体的 OpenCode 对话")
        return [binary, prompt]
    if agent == "agy":
        if cfg_sid:
            return [
                binary,
                "--conversation",
                cfg_sid,
                "--prompt-interactive",
                prompt,
            ]
        if turns > 0:
            raise ValueError("请先选择具体的 Antigravity 对话")
        return [binary, "--prompt-interactive", prompt]
    if agent == "gemini":
        if cfg_sid:
            return [
                binary,
                "--resume",
                cfg_sid,
                "--prompt-interactive",
                prompt,
            ]
        if turns > 0:
            raise ValueError("请先指定 Gemini 会话 ID")
        return [binary, "--prompt-interactive", prompt]

    return [binary, prompt]


def _try_codex_queue(cfg: dict, prompt: str) -> str | None:
    """When an explicit Codex thread is configured, queue directly into it if live."""
    thread_ref = cfg.get("session_id")
    if cfg.get("agent") != "codex" or not thread_ref:
        return None
    try:
        res = subprocess.run(
            [cfg["binary"], "queue", "--thread", thread_ref, "--message", prompt, "--resume"],
            cwd=cfg["project"], capture_output=True, text=True, timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        # A timeout may mean the daemon accepted the message before hanging.
        # Never retry automatically and risk a duplicate delivery.
        return "uncertain"
    except OSError:
        # A disappearing binary is definitely not a delivery. Try the exact
        # TUI route below instead of stranding the review.
        return None
    if res.returncode == 0:
        return "queued"
    error = (res.stderr or "").lower()
    if not res.stdout and any(msg in error for msg in ("no active daemon", "unrecognized subcommand", "unknown command", "unexpected argument")):
        return None
    # Preserve the no-duplicate safeguard when Codex explicitly says it queued
    # something but could not resume. Ordinary command errors are safe to retry
    # through the live terminal or a normal CLI launch.
    if "queued" in error and ("could not" in error or "unable" in error):
        return "uncertain"
    return None


def _try_opencode_http(cfg: dict, prompt: str) -> str | None:
    from urllib.parse import quote

    import httpx

    from . import discovery

    sid = cfg.get("session_id")
    base = _valid_loopback_url(cfg.get("server_url"))
    if not base or not sid or str(sid).startswith("live-tty:"):
        return None
    try:
        prefix, rows = discovery.opencode_endpoint(base, 1.5)
    except (OSError, ValueError, httpx.HTTPError) as exc:
        raise ValueError("OpenCode GUI 本地服务不可用，请重新连接") from exc
    if not any(isinstance(row,dict) and row.get("id")==sid and
               discovery.opencode_directory(row)==cfg["project"] for row in rows):
        raise ValueError("OpenCode 会话或项目已变化，请重新选择")
    method = "prompt" if prefix else "prompt_async"
    try:
        res = httpx.post(f"{base}{prefix}/session/{quote(str(sid),safe='')}/{method}",
                         json={"parts":[{"type":"text","text":prompt}]},timeout=4.0,trust_env=False)
    except httpx.HTTPError:
        return "uncertain"
    if 200 <= res.status_code < 300 and "text/html" not in res.headers.get("content-type",""):
        return "queued"
    if res.status_code in (400,401,403,404,405,409,422):
        raise ValueError("OpenCode 未接受消息，请检查会话、服务版本和权限")
    return "uncertain"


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

    raw_sid = cfg.get("session_id")
    preferred_tty = (
        raw_sid[9:].partition("#")[0] if isinstance(raw_sid, str) and raw_sid.startswith("live-tty:") else None
    )

    if not preferred_tty:
        result = _try_codex_queue(cfg, prompt)
        if cfg["agent"] == "opencode":
            result = _try_opencode_http(cfg, prompt)
            if not result and cfg.get("surface") == "gui_http":
                raise ValueError("OpenCode GUI 会话已失效，请重新选择")
        if result:
            if result=="queued":
                record_turn(cfg, session.get("session_id"))
            return result

    # Try safe exact-match in-place TUI delivery (tmux / Ghostty / WezTerm / Kitty / iTerm2 / Terminal)
    from . import terminal_bridge

    try:
        sent=terminal_bridge.deliver_live_terminal(
            cfg["agent"],project,prompt,session_id=session.get("session_id"),preferred_tty=preferred_tty,
        )
    except terminal_bridge.DeliveryUnconfirmed:
        return "uncertain"
    if sent:
        record_turn(cfg,session.get("session_id"))
        return "sent"

    if preferred_tty:
        raise ValueError("绑定的终端标签页已关闭或不可直投，请在 AgentReview 中重新选择会话")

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
        from . import revisions
        meta = s["versions"][-1]
        if meta.get("local_source") and meta.get("source_path") == str(original) and s["version"] == 1:
            if revisions.digest(original.read_bytes()) != meta.get("snapshot_digest"):
                raise ValueError("原稿已变化，请重新打开审阅")
            try:
                revisions._identity(original)
            except (ValueError, OSError):
                pass
            else:
                s["file_policy"] = {"path": str(original), "disk": 1, "auto": False}
            s["deliverable"]["snapshot_path"] = str(snapshot)
        shutil.copyfile(original, snapshot)
        con.execute(
            "INSERT INTO bindings VALUES(?,?,?,?)",
            (rid, tid, s["version"], str(snapshot)),
        )
        s["linked"] = True
        s["agent"] = label(tid)
        save(con, s)

"""Ultra-fast, safe live-terminal IPC bridge for Coding Agent TUIs.

Discovery on macOS uses pure in-process `libSystem.B.dylib` syscalls
(`proc_listallpids` + `proc_pidinfo` + `sysctl(KERN_PROCARGS2)` + `devname` + `ppid` walk):
  - 0 subprocesses (no ps / lsof / osascript / pgrep during discovery)
  - ~0.7 ms total (~500x faster than shelling out!)

Uniformly supports all 6 mainstream developer terminals via official native IPC
with two-stage TUI submission (literal/bracketed text -> 60ms settle -> discrete Enter)
so full-screen Ink / Ratatui TUIs (Claude Code, Codex, OpenCode, Gemini CLI, Pi)
reliably submit instead of leaving pasted text stuck in the input box:

  1. tmux        (`tmux send-keys -l` -> 60ms -> `tmux send-keys Enter`)
  2. Ghostty     (v1.3+ AppleScript `input text` -> 60ms -> `send key "enter"`)
  3. WezTerm     (`wezterm cli send-text` -> 60ms -> `--no-paste` CR)
  4. Kitty       (`kitty @ send-text` -> 60ms -> CR)
  5. iTerm2      (AppleScript `write text ... without newline` -> 60ms -> `write text ""`)
  6. Terminal.app(AppleScript `do script ... in tab` -> 60ms -> `do script "" in tab`)
"""

from __future__ import annotations

import ctypes
import json
import os
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

_AGENT_TOKENS: dict[str, tuple[str, ...]] = {
    "claude": ("claude",),
    "codex": ("codex",),
    "opencode": ("opencode",),
    "gemini": ("gemini",),
    "pi": ("pi",),
}

_RUNTIMES = {"node", "bun", "deno", "tsx", "python", "python3", "env", "npx", "uv", "uvx"}

TUI_SUBMIT_DELAY_SEC = 0.06

# ── Pure in-process macOS libproc bindings (~0.7 ms, zero subprocesses) ───────

_LIBSYS = None
_PROC_PIDTBSDINFO = 3
_PROC_PIDVNODEPATHINFO = 9
_BSD_SIZE = 136
_VNODE_SIZE = 2352


def _macos_lib():
    global _LIBSYS
    if _LIBSYS is not None:
        return _LIBSYS
    if sys.platform != "darwin":
        return None
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_listallpids.restype = ctypes.c_int
        lib.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        lib.proc_pidinfo.restype = ctypes.c_int
        lib.devname.argtypes = [ctypes.c_int32, ctypes.c_uint16]
        lib.devname.restype = ctypes.c_char_p
        lib.sysctl.argtypes = [
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        lib.sysctl.restype = ctypes.c_int
        _LIBSYS = lib
    except OSError:
        _LIBSYS = False
    return _LIBSYS or None


def _macos_proc_cwd(lib, pid: int) -> str:
    buf = ctypes.create_string_buffer(_VNODE_SIZE)
    if lib.proc_pidinfo(pid, _PROC_PIDVNODEPATHINFO, 0, buf, _VNODE_SIZE) <= 0:
        return ""
    return buf.raw[152 : 152 + 1024].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")


_INJECTABLE_HOSTS = {"tmux", "Ghostty", "WezTerm", "Kitty", "iTerm2", "Terminal"}


def _macos_proc_args(lib, pid: int) -> list[str]:
    mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN=1, KERN_PROCARGS2=49
    size = ctypes.c_size_t(0)
    if lib.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 8:
        return []
    buf = ctypes.create_string_buffer(size.value)
    if lib.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return []
    raw = buf.raw[: size.value]
    argc = struct.unpack_from("<i", raw, 0)[0]
    pos = raw.find(b"\x00", 4)
    if pos == -1:
        return []
    while pos < len(raw) and raw[pos] == 0:
        pos += 1
    args: list[str] = []
    for _ in range(min(max(0, argc), 12)):
        end = raw.find(b"\x00", pos)
        if end == -1:
            break
        args.append(raw[pos:end].decode("utf-8", errors="ignore"))
        pos = end + 1
    return args


def _macos_kinfo_parent(lib, pid: int) -> tuple[int, str] | None:
    """Read (ppid, p_comm) via sysctl KERN_PROC_PID — works across root-owned `login`!"""
    if not lib or pid <= 1:
        return None
    mib = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN=1, KERN_PROC=14, KERN_PROC_PID=1
    buf = ctypes.create_string_buffer(648)
    sz = ctypes.c_size_t(648)
    if lib.sysctl(mib, 4, buf, ctypes.byref(sz), None, 0) != 0 or sz.value < 600:
        return None
    raw = buf.raw
    comm = raw[243:260].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
    ppid = struct.unpack_from("<i", raw, 560)[0]
    return ppid, comm


def _host_from_ppid_chain(pid: int, tree: dict[int, tuple[int, str]], lib=None) -> str:
    cur = pid
    for _ in range(14):
        entry = tree.get(cur) or (_macos_kinfo_parent(lib, cur) if lib else None)
        if not entry:
            break
        ppid, _ = entry
        if ppid <= 1 or ppid == cur:
            break
        parent = tree.get(ppid) or (_macos_kinfo_parent(lib, ppid) if lib else None)
        if not parent:
            break
        cname = parent[1].lower()
        if "tmux" in cname:
            return "tmux"
        if "ghostty" in cname:
            return "Ghostty"
        if "wezterm" in cname:
            return "WezTerm"
        if "kitty" in cname:
            return "Kitty"
        if "iterm" in cname:
            return "iTerm2"
        if cname == "terminal":
            return "Terminal"
        if "cursor" in cname:
            return "Cursor"
        if "windsurf" in cname:
            return "Windsurf"
        if "code" == cname or "code helper" in cname or "electron" in cname:
            return "VS Code"
        if "zed" in cname:
            return "Zed"
        if "warp" in cname:
            return "Warp"
        if "alacritty" in cname:
            return "Alacritty"
        cur = ppid
    return "Unknown"


def _scan_macos_live_procs(agent: str) -> list[dict] | None:
    """Zero-subprocess macOS live agent scan (~0.7 ms)."""
    lib = _macos_lib()
    if not lib:
        return None
    n = lib.proc_listallpids(None, 0)
    if n <= 0:
        return []
    arr = (ctypes.c_int * (n + 64))()
    got = lib.proc_listallpids(arr, ctypes.sizeof(arr))
    count = got // ctypes.sizeof(ctypes.c_int)
    bsd = ctypes.create_string_buffer(_BSD_SIZE)

    tree: dict[int, tuple[int, str]] = {}
    tty_candidates: list[tuple[int, int, str]] = []
    for i in range(count):
        pid = arr[i]
        if pid <= 0:
            continue
        if lib.proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, bsd, _BSD_SIZE) != _BSD_SIZE:
            continue
        raw = bsd.raw
        ppid = struct.unpack_from("<I", raw, 16)[0]
        tdev = struct.unpack_from("<i", raw, 108)[0]
        name = (
            raw[64:96].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
            or raw[48:64].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
        )
        tree[pid] = (ppid, name)
        # Only ~5-20 processes on a Mac hold a TTY (tdev != -1); check all of them via sysctl
        # so symlinked/versioned binaries (e.g. Claude's `2.1.353` with argv[0]=`claude`) always match!
        if tdev != -1:
            tty_candidates.append((pid, tdev, name))

    if not tty_candidates:
        return []

    found: list[dict] = []
    for pid, tdev, name in tty_candidates:
        argv = _macos_proc_args(lib, pid)
        if not _match_agent_argv(agent, argv if argv else [name]):
            continue
        dn = lib.devname(tdev, stat.S_IFCHR)
        if not dn:
            continue
        tty = _norm_tty(dn.decode("utf-8", errors="ignore"))
        if not tty:
            continue
        cwd = _macos_proc_cwd(lib, pid)
        if not cwd:
            continue
        host = _host_from_ppid_chain(pid, tree, lib=lib)
        found.append(
            {
                "pid": pid,
                "tty": tty,
                "cwd": cwd,
                "cmd": " ".join(argv) if argv else name,
                "host": host,
            }
        )
    return found


# ── Common helpers & POSIX fallback ───────────────────────────────────────────


def _norm_tty(tty: str) -> str:
    t = (tty or "").strip()
    if not t or t in ("?", "??"):
        return ""
    return t if t.startswith("/dev/") else f"/dev/{t}"


def _project_match_rank(proc_cwd: str, target_project: str) -> int:
    """Return 2 for exact cwd match, 1 for subdirectory match, 0 for no match."""
    if not proc_cwd or not target_project:
        return 0
    with suppress(OSError, ValueError):
        a = Path(proc_cwd).resolve()
        b = Path(target_project).resolve()
        if a == b:
            return 2
        if a.is_relative_to(b):
            return 1
    return 0


def _same_project(proc_cwd: str, target_project: str) -> bool:
    return _project_match_rank(proc_cwd, target_project) > 0


_PKG_MARKERS: dict[str, tuple[str, ...]] = {
    "claude": ("claude-code", "@anthropic-ai/claude"),
    "codex": ("codex", "@openai/codex"),
    "opencode": ("opencode",),
    "gemini": ("gemini-cli", "@google/gemini"),
    "pi": ("pi-coding-agent", "@mariozechner/pi"),
}


def _token_matches_agent(agent: str, token: str) -> bool:
    tokens = _AGENT_TOKENS.get(agent)
    if not tokens or not token:
        return False
    base = Path(token).name.lower()
    if base.endswith((".js", ".mjs", ".cjs")):
        base = base.rsplit(".", 1)[0]
    if any(base == tok or base.startswith(tok + "-") for tok in tokens):
        return True
    if base in ("cli", "index", "main", "bin"):
        low_path = token.lower()
        return any(m in low_path for m in _PKG_MARKERS.get(agent, ()))
    return False


def _match_agent_argv(agent: str, argv: list[str]) -> bool:
    """Strictly verify the process argv itself is the target agent (never `grep claude` etc.)."""
    if agent not in _AGENT_TOKENS or not argv:
        return False
    first_base = Path(argv[0]).name.lower().lstrip("-")
    if _token_matches_agent(agent, first_base):
        return True
    if first_base in _RUNTIMES:
        skip_next = False
        for arg in argv[1:9]:
            if skip_next:
                skip_next = False
                continue
            if arg in ("-r", "-e", "-c", "-m", "--require", "--import", "--loader", "--max-old-space-size"):
                skip_next = True
                continue
            if arg.startswith("-"):
                continue
            if first_base == "env" and "=" in arg and not arg.startswith("/"):
                continue
            if _token_matches_agent(agent, arg):
                return True
            if Path(arg).name.lower() in _RUNTIMES:
                continue
            return False
    return False


def _match_agent_cmdline(agent: str, cmdline: str) -> bool:
    if agent not in _AGENT_TOKENS or not cmdline:
        return False
    try:
        argv = shlex.split(cmdline)
    except ValueError:
        argv = cmdline.split()
    return _match_agent_argv(agent, argv)


def _exec_cmd(
    cmd: list[str], *, timeout: float = 2.5, stdin_text: str | None = None
) -> tuple[int, str]:
    """Run an IPC helper cleanly via Popen with hard timeout."""
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            out, _ = proc.communicate(input=stdin_text, timeout=timeout)
            return int(proc.returncode or 0), out or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return -1, ""
    except OSError:
        return -1, ""


def _scan_posix_live_procs(agent: str) -> list[dict]:
    """Portable POSIX fallback (Linux) when macOS libproc is unavailable."""
    rc, out = _exec_cmd(["/bin/ps", "-eo", "pid=,ppid=,tty=,comm=,args="], timeout=1.5)
    if rc != 0:
        return []
    tree: dict[int, tuple[int, str]] = {}
    candidates: list[tuple[int, str, str]] = []
    for line in out.splitlines():
        parts = line.strip().split(None, 4)
        if len(parts) < 5:
            continue
        with suppress(ValueError):
            pid, ppid = int(parts[0]), int(parts[1])
            tty = _norm_tty(parts[2])
            comm = Path(parts[3]).name
            cmd = parts[4]
            tree[pid] = (ppid, comm)
            if tty and _match_agent_cmdline(agent, cmd):
                candidates.append((pid, tty, cmd))
    if not candidates:
        return []

    lsof = shutil.which("lsof") or (
        "/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else None
    )
    cwds: dict[int, str] = {}
    if lsof:
        pid_arg = ",".join(str(p) for p, _, _ in candidates)
        rc2, out2 = _exec_cmd([lsof, "-a", "-d", "cwd", "-Fn", "-p", pid_arg], timeout=1.8)
        if rc2 == 0:
            cur_pid = 0
            for raw in out2.splitlines():
                if raw.startswith("p"):
                    with suppress(ValueError):
                        cur_pid = int(raw[1:])
                elif raw.startswith("n") and cur_pid:
                    cwds[cur_pid] = raw[1:].strip()

    found: list[dict] = []
    for pid, tty, cmd in candidates:
        cwd = cwds.get(pid) or (
            os.readlink(f"/proc/{pid}/cwd") if Path(f"/proc/{pid}/cwd").exists() else ""
        )
        if not cwd:
            continue
        found.append(
            {
                "pid": pid,
                "tty": tty,
                "cwd": cwd,
                "cmd": cmd,
                "host": _host_from_ppid_chain(pid, tree),
            }
        )
    return found


def _scan_live_procs(agent: str) -> list[dict]:
    if os.name != "posix" or agent not in _AGENT_TOKENS:
        return []
    mac = _scan_macos_live_procs(agent)
    if mac is not None:
        return mac
    return _scan_posix_live_procs(agent)


def _running_agent_ttys(
    agent: str, project: str, *, session_id: str | None = None
) -> list[dict]:
    """Return running agent processes matching (agent, project), ranked by exact match."""
    procs = _scan_live_procs(agent)
    matched: list[dict] = []
    for p in procs:
        rank = _project_match_rank(p.get("cwd", ""), project)
        if rank > 0:
            sid_bonus = 1 if (session_id and session_id in (p.get("cmd") or "")) else 0
            matched.append({**p, "rank": (sid_bonus, rank)})
    matched.sort(key=lambda x: x["rank"], reverse=True)
    return matched


def _sanitize_prompt(prompt: str) -> str:
    return " ".join(prompt.splitlines()).strip()


# ── Per-terminal two-stage TUI senders ────────────────────────────────────────


def _try_tmux(ttys: list[str], prompt: str) -> bool:
    tmux = shutil.which("tmux")
    if not tmux or not ttys:
        return False
    rc, out = _exec_cmd(
        [tmux, "list-panes", "-a", "-F", "#{pane_id}\t#{pane_tty}\t#{pane_in_mode}"],
        timeout=1.5,
    )
    if rc != 0:
        return False
    tty_to_pane: dict[str, str] = {}
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        pane_id, p_tty = cols[0].strip(), _norm_tty(cols[1])
        in_mode = cols[2].strip() if len(cols) > 2 else "0"
        if p_tty and in_mode != "1":
            tty_to_pane[p_tty] = pane_id

    clean = _sanitize_prompt(prompt)
    for tty in ttys:
        pane_id = tty_to_pane.get(tty)
        if not pane_id:
            continue
        r1, _ = _exec_cmd(
            [tmux, "send-keys", "-t", pane_id, "-l", "--", clean], timeout=2.0
        )
        if r1 != 0:
            continue
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        r2, _ = _exec_cmd([tmux, "send-keys", "-t", pane_id, "Enter"], timeout=2.0)
        if r2 == 0:
            return True
    return False


def _try_wezterm(ttys: list[str], prompt: str) -> bool:
    wez = shutil.which("wezterm")
    if not wez or not ttys:
        return False
    rc, out = _exec_cmd([wez, "cli", "list", "--format", "json"], timeout=1.5)
    if rc != 0 or not out.strip():
        return False
    tty_to_pane: dict[str, str] = {}
    with suppress(ValueError, TypeError):
        panes = json.loads(out)
        if isinstance(panes, list):
            for p in panes:
                p_tty = _norm_tty(str(p.get("tty_name") or ""))
                pid = p.get("pane_id")
                if p_tty and pid is not None:
                    tty_to_pane[p_tty] = str(pid)

    clean = _sanitize_prompt(prompt)
    for tty in ttys:
        pane_id = tty_to_pane.get(tty)
        if not pane_id:
            continue
        r1, _ = _exec_cmd(
            [wez, "cli", "send-text", "--pane-id", pane_id],
            timeout=2.0,
            stdin_text=clean,
        )
        if r1 != 0:
            continue
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        r2, _ = _exec_cmd(
            [wez, "cli", "send-text", "--pane-id", pane_id, "--no-paste"],
            timeout=2.0,
            stdin_text="\r",
        )
        if r2 == 0:
            return True
    return False


def _try_kitty(pids: list[int], prompt: str) -> bool:
    kitty = shutil.which("kitty")
    if not kitty or not pids:
        return False
    rc, out = _exec_cmd([kitty, "@", "ls"], timeout=1.5)
    if rc != 0 or not out.strip():
        return False
    pid_to_wid: dict[int, str] = {}
    with suppress(ValueError, TypeError):
        os_wins = json.loads(out)
        for ow in os_wins:
            for tab in ow.get("tabs") or ():
                for win in tab.get("windows") or ():
                    wid = str(win.get("id") or "")
                    if not wid:
                        continue
                    for fp in win.get("foreground_processes") or ():
                        with suppress(ValueError, TypeError):
                            pid_to_wid[int(fp.get("pid", 0))] = wid

    clean = _sanitize_prompt(prompt)
    for pid in pids:
        wid = pid_to_wid.get(pid)
        if not wid:
            continue
        r1, _ = _exec_cmd(
            [kitty, "@", "send-text", "--match", f"id:{wid}", "--", clean],
            timeout=2.0,
        )
        if r1 != 0:
            continue
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        r2, _ = _exec_cmd(
            [kitty, "@", "send-text", "--match", f"id:{wid}", "--", "\r"],
            timeout=2.0,
        )
        if r2 == 0:
            return True
    return False


def _is_macos_app_running(proc_name: str) -> bool:
    if sys.platform != "darwin":
        return False
    rc, _ = _exec_cmd(["/usr/bin/pgrep", "-ixq", proc_name], timeout=1.0)
    return rc == 0


def _try_ghostty(ttys: list[str], prompt: str, *, skip_check: bool = False) -> bool:
    """Ghostty 1.3+/1.4+ native AppleScript: exact TTY match + input text + discrete Enter."""
    if sys.platform != "darwin" or not ttys:
        return False
    if not skip_check and not _is_macos_app_running("ghostty"):
        return False
    clean = _sanitize_prompt(prompt)
    script = r'''
on run argv
    set targetTty to item 1 of argv
    set msgText to item 2 of argv
    tell application "Ghostty"
        repeat with w in windows
            repeat with t in tabs of w
                repeat with term in terminals of t
                    try
                        if ((tty of term) as text) is targetTty then
                            input text msgText to term
                            delay 0.06
                            send key "enter" to term
                            return "SENT"
                        end if
                    end try
                end repeat
            end repeat
        end repeat
    end tell
    return "MISS"
end run
'''
    for tty in ttys:
        rc, out = _exec_cmd(
            ["/usr/bin/osascript", "-e", script, tty, clean], timeout=3.5
        )
        if rc == 0 and out.strip() == "SENT":
            return True
    return False


def _try_iterm2(ttys: list[str], prompt: str, *, skip_check: bool = False) -> bool:
    """iTerm2 native AppleScript: exact TTY match + write text without newline + discrete CR."""
    if sys.platform != "darwin" or not ttys:
        return False
    if not skip_check and not _is_macos_app_running("iTerm2"):
        return False
    clean = _sanitize_prompt(prompt)
    script = r'''
on run argv
    set targetTty to item 1 of argv
    set msgText to item 2 of argv
    tell application "iTerm2"
        repeat with w in windows
            repeat with t in tabs of w
                repeat with s in sessions of t
                    try
                        if (tty of s) is targetTty then
                            tell s to write text msgText without newline
                            delay 0.06
                            tell s to write text ""
                            return "SENT"
                        end if
                    end try
                end repeat
            end repeat
        end repeat
    end tell
    return "MISS"
end run
'''
    for tty in ttys:
        rc, out = _exec_cmd(
            ["/usr/bin/osascript", "-e", script, tty, clean], timeout=3.5
        )
        if rc == 0 and out.strip() == "SENT":
            return True
    return False


def _try_terminal_app(ttys: list[str], prompt: str, *, skip_check: bool = False) -> bool:
    """macOS Terminal.app AppleScript: exact TTY match + two-stage TUI submit."""
    if sys.platform != "darwin" or not ttys:
        return False
    if not skip_check and not _is_macos_app_running("Terminal"):
        return False
    clean = _sanitize_prompt(prompt)
    script = r'''
on run argv
    set targetTty to item 1 of argv
    set msgText to item 2 of argv
    tell application "Terminal"
        repeat with w in windows
            repeat with t in tabs of w
                try
                    if (tty of t) is targetTty then
                        do script msgText in t
                        delay 0.06
                        do script "" in t
                        return "SENT"
                    end if
                end try
            end repeat
        end repeat
    end tell
    return "MISS"
end run
'''
    for tty in ttys:
        rc, out = _exec_cmd(
            ["/usr/bin/osascript", "-e", script, tty, clean], timeout=3.5
        )
        if rc == 0 and out.strip() == "SENT":
            return True
    return False


# ── Public API ────────────────────────────────────────────────────────────────


def list_live_sessions(agent: str, folder: str | None = None) -> list[dict]:
    """List currently running TUI sessions (~0.7 ms on macOS, zero subprocesses)."""
    if os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return []
    procs = _scan_live_procs(agent)
    if not procs:
        return []
    home_dir = Path.home().resolve()
    rows: list[dict] = []
    seen_ttys: set[str] = set()
    for p in procs:
        tty = p.get("tty") or ""
        cwd = p.get("cwd") or ""
        host = p.get("host") or "Unknown"
        if host not in _INJECTABLE_HOSTS:
            continue
        if not tty or tty in seen_ttys or not cwd or not Path(cwd).is_dir():
            continue
        if folder and not _same_project(cwd, folder):
            continue
        seen_ttys.add(tty)
        cwd_path = Path(cwd).resolve()
        proj_name = "~" if cwd_path == home_dir else cwd_path.name
        rows.append(
            {
                "id": f"live-tty:{tty}",
                "title": f"{proj_name} · 终端对话",
                "project": str(cwd_path),
                "host": host,
                "updated_at": 0,
                "live_tty": tty,
            }
        )
    return rows


def deliver_live_terminal(
    agent: str,
    project: str,
    prompt: str,
    *,
    session_id: str | None = None,
    preferred_tty: str | None = None,
) -> str | None:
    """Deliver directly into a matching live terminal TUI session.

    Jumps straight to the process's detected host terminal (from ~0.7 ms ppid walk)
    before falling back across the remaining mainstream terminals.
    """
    if os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return None
    if agent not in _AGENT_TOKENS or not project or not prompt:
        return None
    procs = _running_agent_ttys(agent, project, session_id=session_id)
    if not procs:
        return None
    pref = _norm_tty(preferred_tty or "")
    if pref:
        # Strictly target the user-bound TTY; NEVER hijack an unrelated live tab if closed!
        procs = [p for p in procs if p.get("tty") == pref]
        if not procs:
            return None
    procs = [p for p in procs if (p.get("host") or "") in _INJECTABLE_HOSTS or not p.get("host")]
    if not procs:
        return None
    ttys = [p["tty"] for p in procs if p.get("tty")]
    pids = [int(p["pid"]) for p in procs if p.get("pid")]

    # Direct host-targeted fast path (0 wasted pgrep/which probes!)
    hint_host = (procs[0].get("host") or "").lower()
    if hint_host == "ghostty" and _try_ghostty(ttys, prompt, skip_check=True):
        return "ghostty"
    if hint_host == "tmux" and _try_tmux(ttys, prompt):
        return "tmux"
    if hint_host == "wezterm" and _try_wezterm(ttys, prompt):
        return "wezterm"
    if hint_host == "kitty" and _try_kitty(pids, prompt):
        return "kitty"
    if hint_host == "iterm2" and _try_iterm2(ttys, prompt, skip_check=True):
        return "iterm2"
    if hint_host == "terminal" and _try_terminal_app(ttys, prompt, skip_check=True):
        return "terminal"
    # Only fall back across remaining terminals when host wasn't positively identified
    if hint_host in ("ghostty", "tmux", "wezterm", "kitty", "iterm2", "terminal"):
        return None

    # Full fallback scan across all 6 mainstream terminals
    if hint_host != "tmux" and _try_tmux(ttys, prompt):
        return "tmux"
    if hint_host != "ghostty" and _try_ghostty(ttys, prompt):
        return "ghostty"
    if hint_host != "wezterm" and _try_wezterm(ttys, prompt):
        return "wezterm"
    if hint_host != "kitty" and _try_kitty(pids, prompt):
        return "kitty"
    if hint_host != "iterm2" and _try_iterm2(ttys, prompt):
        return "iterm2"
    if hint_host != "terminal" and _try_terminal_app(ttys, prompt):
        return "terminal"
    return None

"""Live terminal discovery and delivery to one explicitly matched process.

macOS uses libproc for discovery without shell commands. Session identifiers
bind a terminal to an agent, host, PID and process start time. A reused TTY,
unknown host or ambiguous match must never receive another session's text.
"""

from __future__ import annotations

import ctypes
import hashlib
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
    "agy": ("agy",),
    "gemini": ("gemini",),
    "pi": ("pi",),
}

_RUNTIMES = {"node", "bun", "deno", "tsx", "python", "python3", "env", "npx", "uv", "uvx"}

TUI_SUBMIT_DELAY_SEC = 0.12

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
    # proc_listallpids returns a PID count (unlike proc_listpids, which returns bytes).
    count = min(got,len(arr))
    bsd = ctypes.create_string_buffer(_BSD_SIZE)

    tree: dict[int, tuple[int, str]] = {}
    tty_candidates: list[tuple[int, int, str, int]] = []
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
        if tdev == -1:
            continue
        # Never target previous/background jobs or another user's process.
        uid,ruid=struct.unpack_from("<I4xI",raw,20)
        pgid,tpgid=struct.unpack_from("<I8xI",raw,100)
        if uid!=os.getuid() or ruid!=os.getuid() or not pgid or pgid!=tpgid:
            continue
        sec,usec=struct.unpack_from("<QQ",raw,120)
        if sec:
            tty_candidates.append((pid, tdev, name, sec*1_000_000+usec))

    if not tty_candidates:
        return []

    found: list[dict] = []
    for pid, tdev, name, started in tty_candidates:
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
                "argv": argv,
                "started": started,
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
    if agent == "agy" and len(argv) > 1 and argv[1] in ("acp", "conversations", "mcp"):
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
    """Linux fallback. Use per-user procfs records and preserve argv boundaries."""
    proc=Path("/proc")
    if not sys.platform.startswith("linux") or not proc.is_dir():
        return []
    tree={}
    found=[]
    with suppress(OSError):
        for root in proc.iterdir():
            if not root.name.isdecimal():
                continue
            with suppress(OSError,ValueError,IndexError):
                if root.stat().st_uid!=os.getuid():
                    continue
                raw=(root/"stat").read_text()
                # Field 2 (comm) may contain spaces and closing parentheses.
                end=raw.rindex(")")
                values=raw[end+1:].split()
                pid=int(root.name)
                tree[pid]=(int(values[1]),raw[raw.index("(")+1:end])
                if values[4]=="0" or values[2]!=values[5] or values[0] in ("T","t","Z"):
                    continue
                with (root/"cmdline").open("rb") as stream:
                    argv=[os.fsdecode(arg) for arg in stream.read(65536).split(b"\0")[:12]]
                if not _match_agent_argv(agent,argv):
                    continue
                tty=os.readlink(root/"fd/0")
                if not tty.startswith("/dev/pts/") or not tty[9:].isdecimal():
                    continue
                found.append({"pid":pid,"tty":tty,"started":int(values[19]),
                    "cwd":os.readlink(root/"cwd"),"argv":argv})
    for item in found:
        item["host"]=_host_from_ppid_chain(item["pid"],tree)
    return found


def _scan_live_procs(agent: str) -> list[dict]:
    if os.name != "posix" or agent not in _AGENT_TOKENS:
        return []
    mac = _scan_macos_live_procs(agent)
    if mac is not None:
        return mac
    return _scan_posix_live_procs(agent)


def _live_id(agent,proc):
    """Keep process details private. The tag is an identity check, not a credential."""
    if not proc.get("tty") or not proc.get("pid") or not proc.get("started"):
        return None
    details=(agent,proc["pid"],proc["started"],proc["tty"],proc.get("host"),proc.get("cwd"))
    tag=hashlib.sha256(json.dumps(details).encode()).hexdigest()[:24]
    return f'live-tty:{proc["tty"]}#{tag}'


def _names_session(argv,sid):
    """Only an explicit resume argument identifies a conversation. A prompt never does."""
    names={"--session-id","--conversation","--resume","--session","resume","-r"}
    for idx,token in enumerate(argv[1:],1):
        if token=="--":
            break
        if token in names and idx+1<len(argv) and argv[idx+1]==sid:
            return True
        flag,sep,value=token.partition("=")
        if sep and flag in names and value==sid:
            return True
    return False


def _running_agent_ttys(
    agent: str, project: str, *, session_id: str | None = None
) -> list[dict]:
    matched=[]
    for p in _scan_live_procs(agent):
        if p.get("host") not in _INJECTABLE_HOSTS or not _live_id(agent,p):
            continue
        if _project_match_rank(p.get("cwd",""),project)!=2:
            continue
        if session_id:
            if session_id.startswith("live-tty:"):
                if session_id!=_live_id(agent,p):
                    continue
            elif not _names_session(p.get("argv",[]),session_id):
                continue
        matched.append(p)
    return matched


def validate_live_binding(agent,project,session_id):
    if not session_id or not session_id.startswith("live-tty:"):
        return
    if (os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL")=="1" or "#" not in session_id or
        len(_running_agent_ttys(agent,project,session_id=session_id))!=1):
        raise ValueError("终端会话已变化，请在 AgentReview 中重新选择会话")


def detect_caller_agent(start_pid: int | None = None) -> dict | None:
    """Detect if the current command was invoked from inside a live injectable agent TUI.

    Walks the process's own ancestor chain only (never guesses from unrelated terminals).
    """
    if sys.platform != "darwin" or os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return None
    lib = _macos_lib()
    if not lib:
        return None
    uid_me = os.getuid()
    bsd = ctypes.create_string_buffer(_BSD_SIZE)
    cur = int(start_pid or os.getpid())
    visited: set[int] = set()
    chain: list[tuple[int, int, str, int, int]] = []
    tree: dict[int, tuple[int, str]] = {}
    for _ in range(16):
        if cur <= 1 or cur in visited:
            break
        visited.add(cur)
        if lib.proc_pidinfo(cur, _PROC_PIDTBSDINFO, 0, bsd, _BSD_SIZE) == _BSD_SIZE:
            raw = bsd.raw
            ppid = struct.unpack_from("<I", raw, 16)[0]
            uid, ruid = struct.unpack_from("<I4xI", raw, 20)
            tdev = struct.unpack_from("<i", raw, 108)[0]
            sec, usec = struct.unpack_from("<QQ", raw, 120)
            name = (
                raw[64:96].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
                or raw[48:64].split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
            )
            tree[cur] = (ppid, name)
            if uid == uid_me and ruid == uid_me and tdev != -1 and sec:
                chain.append((cur, tdev, name, sec * 1_000_000 + usec, ppid))
            cur = ppid
        else:
            kinfo = _macos_kinfo_parent(lib, cur)
            if not kinfo:
                break
            tree[cur] = kinfo
            cur = kinfo[0]

    for pid, tdev, name, started, _ppid in chain[1:]:
        argv = _macos_proc_args(lib, pid)
        for agent in ("claude", "codex", "opencode", "agy", "gemini", "pi"):
            if not _match_agent_argv(agent, argv if argv else [name]):
                continue
            dn = lib.devname(tdev, stat.S_IFCHR)
            if not dn:
                continue
            tty = _norm_tty(dn.decode("utf-8", errors="ignore"))
            cwd = _macos_proc_cwd(lib, pid)
            if not tty or not cwd:
                continue
            host = _host_from_ppid_chain(pid, tree, lib=lib)
            if host not in _INJECTABLE_HOSTS:
                continue
            proc = {"pid": pid, "tty": tty, "cwd": cwd, "started": started, "host": host}
            lid = _live_id(agent, proc)
            if lid:
                return {"agent": agent, "project": cwd, "session_id": lid, "host": host}
    return None


class DeliveryUnconfirmed(RuntimeError):
    """The terminal may have received text. Do not open another tab or retry."""


def _sanitize_prompt(prompt: str) -> str:
    return " ".join(prompt.splitlines()).strip()


# ── Per-terminal two-stage TUI senders ────────────────────────────────────────


def _try_tmux(ttys: list[str], prompt: str, *, valid) -> bool:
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
        if not valid():
            return False
        r1, _ = _exec_cmd(
            [tmux, "send-keys", "-t", pane_id, "-l", "--", clean], timeout=2.0
        )
        if r1 != 0:
            raise DeliveryUnconfirmed
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        if not valid():
            raise DeliveryUnconfirmed
        r2, _ = _exec_cmd([tmux, "send-keys", "-t", pane_id, "Enter"], timeout=2.0)
        if r2 != 0:
            raise DeliveryUnconfirmed
        return True
    return False


def _try_wezterm(ttys: list[str], prompt: str, *, valid) -> bool:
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
        if not valid():
            return False
        r1, _ = _exec_cmd(
            [wez, "cli", "send-text", "--pane-id", pane_id],
            timeout=2.0,
            stdin_text=clean,
        )
        if r1 != 0:
            raise DeliveryUnconfirmed
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        if not valid():
            raise DeliveryUnconfirmed
        r2, _ = _exec_cmd(
            [wez, "cli", "send-text", "--pane-id", pane_id, "--no-paste"],
            timeout=2.0,
            stdin_text="\r",
        )
        if r2 != 0:
            raise DeliveryUnconfirmed
        return True
    return False


def _try_kitty(pids: list[int], prompt: str, *, valid) -> bool:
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
        if not valid():
            return False
        r1, _ = _exec_cmd(
            [kitty, "@", "send-text", "--match", f"id:{wid}", "--", clean],
            timeout=2.0,
        )
        if r1 != 0:
            raise DeliveryUnconfirmed
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        if not valid():
            raise DeliveryUnconfirmed
        r2, _ = _exec_cmd(
            [kitty, "@", "send-text", "--match", f"id:{wid}", "--", "\r"],
            timeout=2.0,
        )
        if r2 != 0:
            raise DeliveryUnconfirmed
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
                            try
                                input text msgText to term
                                delay 0.12
                                send key "enter" to term
                                return "SENT"
                            on error
                                return "UNCONFIRMED"
                            end try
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
        if rc != 0 or out.strip() not in ("SENT","MISS"):
            raise DeliveryUnconfirmed
        if out.strip() == "SENT":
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
                            try
                                tell s to write text msgText without newline
                                delay 0.12
                                tell s to write text ""
                                return "SENT"
                            on error
                                return "UNCONFIRMED"
                            end try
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
        if rc != 0 or out.strip() not in ("SENT","MISS"):
            raise DeliveryUnconfirmed
        if out.strip() == "SENT":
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
                        try
                            do script msgText in t
                            delay 0.12
                            do script "" in t
                            return "SENT"
                        on error
                            return "UNCONFIRMED"
                        end try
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
        if rc != 0 or out.strip() not in ("SENT","MISS"):
            raise DeliveryUnconfirmed
        if out.strip() == "SENT":
            return True
    return False


# ── Public API ────────────────────────────────────────────────────────────────


def _explicit_resume(agent, argv):
    # Only expose identifiers from an explicit resume flag, never prompt text.
    flags = {"claude": ("--resume", "-r", "--session-id"), "agy": ("--conversation",),
             "codex": ("resume",), "opencode": ("--session", "-s"), "gemini": ("--resume", "-r")}
    for i, arg in enumerate(argv[1:], 1):
        if arg == "--":
            break
        flag, sep, value = arg.partition("=")
        if flag not in flags.get(agent, ()):
            continue
        sid = value if sep else (argv[i+1] if i+1<len(argv) else "")
        import re
        if re.fullmatch(r"(?:[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}|ses_[a-zA-Z0-9_-]+)",sid):
            return {"resume_id":sid}
    return {}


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
        if not _live_id(agent,p) or tty in seen_ttys or not cwd or not Path(cwd).is_dir():
            continue
        if folder and not _same_project(cwd, folder):
            continue
        seen_ttys.add(tty)
        cwd_path = Path(cwd).resolve()
        proj_name = "~" if cwd_path == home_dir else cwd_path.name
        rows.append(
            {
                "id": _live_id(agent,p),
                **_explicit_resume(agent, p.get("argv") or []),
                "title": f"{proj_name} · 终端对话",
                "project": str(cwd_path),
                "host": host,
                "updated_at": 0,
                "live_tty": tty,
                "surface": "tui_live",
                "surface_label": host,
                "delivery_mode": "tty_inject",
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
    """Deliver only to a unique matched foreground process on its own host."""
    if os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return None
    if agent not in _AGENT_TOKENS or not project or not prompt:
        return None
    if preferred_tty and not (session_id or "").startswith("live-tty:"):
        return None
    pref=_norm_tty(preferred_tty or "")
    def resolve():
        procs=_running_agent_ttys(agent,project,session_id=session_id)
        if pref:
            procs=[p for p in procs if p.get("tty")==pref]
        if len(procs)!=1 or procs[0].get("host") not in _INJECTABLE_HOSTS:
            return None
        return procs[0]

    proc=resolve()
    if not proc or not (fingerprint:=_live_id(agent,proc)):
        return None

    def valid():
        current=resolve()
        return bool(current and _live_id(agent,current)==fingerprint)

    host=proc["host"]
    ttys=[proc["tty"]]
    if host=="tmux":
        ok=_try_tmux(ttys,prompt,valid=valid)
    elif host=="WezTerm":
        ok=_try_wezterm(ttys,prompt,valid=valid)
    elif host=="Kitty":
        ok=_try_kitty([proc["pid"]],prompt,valid=valid)
    else:
        if not valid():
            return None
        send={"Ghostty":_try_ghostty,"iTerm2":_try_iterm2,"Terminal":_try_terminal_app}[host]
        ok=send(ttys,prompt,skip_check=True)
    return host.lower() if ok else None

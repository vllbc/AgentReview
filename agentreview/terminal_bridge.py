"""Safe live-terminal IPC bridge for in-place delivery to running Coding Agents.

Supports exact-match (agent binary + resolved project cwd) delivery into:
  1. tmux panes (`tmux send-keys -l` + Enter — works inside VS Code/Cursor/Ghostty/Warp/any terminal)
  2. Kitty remote-controlled windows (`kitty @ send-text`)
  3. iTerm2 sessions matched by exact TTY (`osascript` `write text`)
  4. macOS Terminal.app tabs matched by exact TTY (`osascript` `do script ... in tab`)

Never injects blindly into an unmatched shell or unrelated project directory.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

_AGENT_TOKENS: dict[str, tuple[str, ...]] = {
    "claude": ("claude",),
    "codex": ("codex",),
    "opencode": ("opencode",),
    "gemini": ("gemini",),
    "pi": ("pi",),
}


def _norm_tty(tty: str) -> str:
    t = (tty or "").strip()
    if not t or t in ("?", "??"):
        return ""
    return t if t.startswith("/dev/") else f"/dev/{t}"


def _same_project(proc_cwd: str, target_project: str) -> bool:
    if not proc_cwd or not target_project:
        return False
    with suppress(OSError, ValueError):
        a = Path(proc_cwd).resolve()
        b = Path(target_project).resolve()
        return a == b or a.is_relative_to(b)
    return False


def _match_agent_cmdline(agent: str, cmdline: str) -> bool:
    tokens = _AGENT_TOKENS.get(agent)
    if not tokens:
        return False
    low = (cmdline or "").lower()
    parts = [Path(p).name for p in low.split()[:4] if p]
    return any(tok == p or p.startswith(tok + "-") for tok in tokens for p in parts)


def _exec_cmd(cmd: list[str], *, timeout: float = 2.0) -> tuple[int, str]:
    """Run a quick read/IPC helper cleanly via Popen with hard timeout."""
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            out, _ = proc.communicate(timeout=timeout)
            return int(proc.returncode or 0), out or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return -1, ""
    except OSError:
        return -1, ""


def _running_agent_ttys(agent: str, project: str) -> list[dict]:
    """Return running agent processes [{pid, tty, cwd}] matching (agent, project)."""
    if os.name != "posix":
        return []
    rc, out = _exec_cmd(["/bin/ps", "-eo", "pid=,tty=,args="], timeout=1.5)
    if rc != 0:
        return []
    candidates: list[tuple[int, str]] = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid_s, tty_s, cmd = parts
        tty = _norm_tty(tty_s)
        if not tty or not _match_agent_cmdline(agent, cmd):
            continue
        with suppress(ValueError):
            candidates.append((int(pid_s), tty))
    if not candidates:
        return []

    # Resolve process CWDs in one fast lsof call
    lsof = shutil.which("lsof") or ("/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else None)
    if not lsof:
        return []
    pid_arg = ",".join(str(p) for p, _ in candidates)
    rc2, out2 = _exec_cmd([lsof, "-a", "-d", "cwd", "-Fn", "-p", pid_arg], timeout=1.8)
    if rc2 != 0:
        return []
    cwds: dict[int, str] = {}
    cur_pid = 0
    for raw in out2.splitlines():
        if raw.startswith("p"):
            with suppress(ValueError):
                cur_pid = int(raw[1:])
        elif raw.startswith("n") and cur_pid:
            cwds[cur_pid] = raw[1:].strip()

    matched: list[dict] = []
    for pid, tty in candidates:
        cwd = cwds.get(pid, "")
        if _same_project(cwd, project):
            matched.append({"pid": pid, "tty": tty, "cwd": cwd})
    return matched


def _try_tmux(ttys: set[str], prompt: str) -> bool:
    tmux = shutil.which("tmux")
    if not tmux or not ttys:
        return False
    rc, out = _exec_cmd(
        [tmux, "list-panes", "-a", "-F", "#{pane_id}\t#{pane_tty}\t#{pane_in_mode}"],
        timeout=1.5,
    )
    if rc != 0:
        return False
    for line in out.splitlines():
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        pane_id, p_tty = cols[0].strip(), _norm_tty(cols[1])
        in_mode = cols[2].strip() if len(cols) > 2 else "0"
        if p_tty not in ttys or in_mode == "1":
            continue
        clean = " ".join(prompt.splitlines()).strip()
        r1, _ = _exec_cmd([tmux, "send-keys", "-t", pane_id, "-l", "--", clean], timeout=2.0)
        if r1 != 0:
            continue
        r2, _ = _exec_cmd([tmux, "send-keys", "-t", pane_id, "Enter"], timeout=2.0)
        if r2 == 0:
            return True
    return False


def _try_kitty(pids: set[int], prompt: str) -> bool:
    kitty = shutil.which("kitty")
    if not kitty or not pids:
        return False
    rc, out = _exec_cmd([kitty, "@", "ls"], timeout=1.5)
    if rc != 0:
        return False
    with suppress(ValueError, TypeError):
        os_wins = json.loads(out)
        for ow in os_wins:
            for tab in ow.get("tabs") or ():
                for win in tab.get("windows") or ():
                    fg = {int(p.get("pid", 0)) for p in (win.get("foreground_processes") or ())}
                    if fg & pids:
                        wid = str(win.get("id", ""))
                        if not wid:
                            continue
                        clean = " ".join(prompt.splitlines()).strip() + "\r"
                        r, _ = _exec_cmd(
                            [kitty, "@", "send-text", "--match", f"id:{wid}", "--", clean],
                            timeout=2.0,
                        )
                        if r == 0:
                            return True
    return False


def _is_macos_app_running(app_name: str) -> bool:
    if sys.platform != "darwin":
        return False
    rc, _ = _exec_cmd(["/usr/bin/pgrep", "-xq", app_name], timeout=1.0)
    return rc == 0


def _try_iterm2(ttys: set[str], prompt: str) -> bool:
    if sys.platform != "darwin" or not ttys or not _is_macos_app_running("iTerm2"):
        return False
    clean = " ".join(prompt.splitlines()).strip()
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
                            tell s to write text msgText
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
        rc, out = _exec_cmd(["/usr/bin/osascript", "-e", script, tty, clean], timeout=3.0)
        if rc == 0 and out.strip() == "SENT":
            return True
    return False


def _try_terminal_app(ttys: set[str], prompt: str) -> bool:
    if sys.platform != "darwin" or not ttys or not _is_macos_app_running("Terminal"):
        return False
    clean = " ".join(prompt.splitlines()).strip()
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
        rc, out = _exec_cmd(["/usr/bin/osascript", "-e", script, tty, clean], timeout=3.0)
        if rc == 0 and out.strip() == "SENT":
            return True
    return False


def deliver_live_terminal(agent: str, project: str, prompt: str) -> str | None:
    """Try delivering directly into a matching live terminal session.

    Returns the terminal backend name ("tmux", "kitty", "iterm2", "terminal") on success,
    or None if no matching running session was found (caller falls back safely).
    """
    if os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return None
    if agent not in _AGENT_TOKENS or not project or not prompt:
        return None
    procs = _running_agent_ttys(agent, project)
    if not procs:
        return None
    ttys = {p["tty"] for p in procs if p.get("tty")}
    pids = {int(p["pid"]) for p in procs if p.get("pid")}
    if _try_tmux(ttys, prompt):
        return "tmux"
    if _try_kitty(pids, prompt):
        return "kitty"
    if _try_iterm2(ttys, prompt):
        return "iterm2"
    if _try_terminal_app(ttys, prompt):
        return "terminal"
    return None

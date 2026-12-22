"""Safe live-terminal IPC bridge for in-place delivery to running Coding Agent TUIs.

Uniformly supports all 6 mainstream developer terminals via official native IPC
with two-stage TUI submission (literal/bracketed text -> short settle -> discrete Enter)
so full-screen Ink / Ratatui TUIs (Claude Code, Codex, OpenCode, Gemini CLI, Pi)
reliably submit instead of leaving pasted text stuck in the input box:

  1. tmux        (`tmux send-keys -l` -> 120ms -> `tmux send-keys Enter`)
  2. Ghostty     (v1.3+ AppleScript `input text` -> 120ms -> `send key "enter"`)
  3. WezTerm     (`wezterm cli send-text` -> 120ms -> `--no-paste` CR)
  4. Kitty       (`kitty @ send-text` -> 120ms -> CR)
  5. iTerm2      (AppleScript `write text ... without newline` -> 120ms -> `write text ""`)
  6. Terminal.app(AppleScript `do script ... in tab` -> 120ms -> `do script "" in tab`)

Safety guarantees:
  - Matches BOTH exact agent binary (never false-matching `grep claude` etc.)
    AND exact resolved project directory (`cwd` via `lsof`), preferring exact cwd
    and matching `session_id` when multiple sessions are open.
  - Never injects blindly into an unrelated shell or wrong repository.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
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

TUI_SUBMIT_DELAY_SEC = 0.12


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


def _token_matches_agent(agent: str, token: str) -> bool:
    tokens = _AGENT_TOKENS.get(agent)
    if not tokens or not token:
        return False
    base = Path(token).name.lower()
    if base.endswith((".js", ".mjs", ".cjs")):
        base = base.rsplit(".", 1)[0]
    return any(base == tok or base.startswith(tok + "-") for tok in tokens)


def _match_agent_cmdline(agent: str, cmdline: str) -> bool:
    """Strictly verify the process itself is the target agent (never `grep claude` etc.)."""
    if agent not in _AGENT_TOKENS or not cmdline:
        return False
    try:
        argv = shlex.split(cmdline)
    except ValueError:
        argv = cmdline.split()
    if not argv:
        return False
    first_base = Path(argv[0]).name.lower().lstrip("-")
    if _token_matches_agent(agent, first_base):
        return True
    if first_base in _RUNTIMES:
        for arg in argv[1:6]:
            if arg.startswith("-"):
                continue
            return _token_matches_agent(agent, arg)
    return False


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


def _running_agent_ttys(
    agent: str, project: str, *, session_id: str | None = None
) -> list[dict]:
    """Return running agent processes [{pid, tty, cwd, rank}] matching (agent, project)."""
    if os.name != "posix":
        return []
    rc, out = _exec_cmd(["/bin/ps", "-eo", "pid=,tty=,args="], timeout=1.5)
    if rc != 0:
        return []
    candidates: list[tuple[int, str, str]] = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        pid_s, tty_s, cmd = parts
        tty = _norm_tty(tty_s)
        if not tty or not _match_agent_cmdline(agent, cmd):
            continue
        with suppress(ValueError):
            candidates.append((int(pid_s), tty, cmd))
    if not candidates:
        return []

    # Resolve process CWDs in one fast lsof call
    lsof = shutil.which("lsof") or (
        "/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else None
    )
    if not lsof:
        return []
    pid_arg = ",".join(str(p) for p, _, _ in candidates)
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
    for pid, tty, cmd in candidates:
        cwd = cwds.get(pid, "")
        rank = _project_match_rank(cwd, project)
        if rank > 0:
            sid_bonus = 1 if (session_id and session_id in cmd) else 0
            matched.append(
                {"pid": pid, "tty": tty, "cwd": cwd, "rank": (sid_bonus, rank)}
            )
    matched.sort(key=lambda x: x["rank"], reverse=True)
    return matched


def _sanitize_prompt(prompt: str) -> str:
    return " ".join(prompt.splitlines()).strip()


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
        # Stage 1: bracketed paste via stdin (safe for Ink/Ratatui TUI)
        r1, _ = _exec_cmd(
            [wez, "cli", "send-text", "--pane-id", pane_id],
            timeout=2.0,
            stdin_text=clean,
        )
        if r1 != 0:
            continue
        time.sleep(TUI_SUBMIT_DELAY_SEC)
        # Stage 2: discrete raw carriage return so TUI submits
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


def _try_ghostty(ttys: list[str], prompt: str) -> bool:
    """Ghostty 1.3+/1.4+ native AppleScript: exact TTY match + input text + discrete Enter."""
    if sys.platform != "darwin" or not ttys or not _is_macos_app_running("ghostty"):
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
                            delay 0.12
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


def _try_iterm2(ttys: list[str], prompt: str) -> bool:
    """iTerm2 native AppleScript: exact TTY match + write text without newline + discrete CR."""
    if sys.platform != "darwin" or not ttys or not _is_macos_app_running("iTerm2"):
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
                            delay 0.12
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


def _try_terminal_app(ttys: list[str], prompt: str) -> bool:
    """macOS Terminal.app AppleScript: exact TTY match + two-stage TUI submit."""
    if sys.platform != "darwin" or not ttys or not _is_macos_app_running("Terminal"):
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
                        delay 0.12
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


def _detect_terminal_hosts(ttys: list[str], pids: list[int]) -> dict[str, str]:
    """Best-effort map of tty -> friendly terminal host name (Ghostty/tmux/WezTerm/Kitty/iTerm2/Terminal)."""
    hosts: dict[str, str] = {}
    tty_set = set(ttys)
    if not tty_set:
        return hosts

    tmux = shutil.which("tmux")
    if tmux:
        rc, out = _exec_cmd([tmux, "list-panes", "-a", "-F", "#{pane_tty}"], timeout=1.0)
        if rc == 0:
            for ln in out.splitlines():
                t = _norm_tty(ln)
                if t in tty_set:
                    hosts[t] = "tmux"

    if len(hosts) < len(tty_set) and _is_macos_app_running("ghostty"):
        rc, out = _exec_cmd(
            [
                "/usr/bin/osascript",
                "-e",
                """tell application "Ghostty"
  set res to ""
  repeat with w in windows
    repeat with t in tabs of w
      repeat with term in terminals of t
        try
          set res to res & ((tty of term) as text) & linefeed
        end try
      end repeat
    end repeat
  end repeat
  return res
end tell""",
            ],
            timeout=1.5,
        )
        if rc == 0:
            for ln in out.splitlines():
                t = _norm_tty(ln)
                if t in tty_set and t not in hosts:
                    hosts[t] = "Ghostty"

    wez = shutil.which("wezterm")
    if len(hosts) < len(tty_set) and wez:
        rc, out = _exec_cmd([wez, "cli", "list", "--format", "json"], timeout=1.0)
        if rc == 0 and out.strip():
            with suppress(ValueError, TypeError):
                for p in json.loads(out):
                    t = _norm_tty(str(p.get("tty_name") or ""))
                    if t in tty_set and t not in hosts:
                        hosts[t] = "WezTerm"

    kitty = shutil.which("kitty")
    if len(hosts) < len(tty_set) and kitty and pids:
        rc, out = _exec_cmd([kitty, "@", "ls"], timeout=1.0)
        if rc == 0 and out.strip():
            pid_to_tty = dict(zip(pids, ttys, strict=False))
            with suppress(ValueError, TypeError):
                for ow in json.loads(out):
                    for tab in ow.get("tabs") or ():
                        for win in tab.get("windows") or ():
                            for fp in win.get("foreground_processes") or ():
                                p = int(fp.get("pid", 0))
                                if p in pid_to_tty and pid_to_tty[p] not in hosts:
                                    hosts[pid_to_tty[p]] = "Kitty"

    if len(hosts) < len(tty_set) and _is_macos_app_running("iTerm2"):
        rc, out = _exec_cmd(
            [
                "/usr/bin/osascript",
                "-e",
                """tell application "iTerm2"
  set res to ""
  repeat with w in windows
    repeat with t in tabs of w
      repeat with s in sessions of t
        try
          set res to res & (tty of s) & linefeed
        end try
      end repeat
    end repeat
  end repeat
  return res
end tell""",
            ],
            timeout=1.5,
        )
        if rc == 0:
            for ln in out.splitlines():
                t = _norm_tty(ln)
                if t in tty_set and t not in hosts:
                    hosts[t] = "iTerm2"

    if len(hosts) < len(tty_set) and _is_macos_app_running("Terminal"):
        rc, out = _exec_cmd(
            [
                "/usr/bin/osascript",
                "-e",
                """tell application "Terminal"
  set res to ""
  repeat with w in windows
    repeat with t in tabs of w
      try
        set res to res & (tty of t) & linefeed
      end try
    end repeat
  end repeat
  return res
end tell""",
            ],
            timeout=1.5,
        )
        if rc == 0:
            for ln in out.splitlines():
                t = _norm_tty(ln)
                if t in tty_set and t not in hosts:
                    hosts[t] = "Terminal"

    return hosts


def list_live_sessions(agent: str, folder: str | None = None) -> list[dict]:
    """List currently running TUI sessions for an agent (even brand-new chats with 0 messages)."""
    if os.environ.get("AGENTREVIEW_NO_LIVE_TERMINAL") == "1":
        return []
    if os.name != "posix" or agent not in _AGENT_TOKENS:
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

    lsof = shutil.which("lsof") or (
        "/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else None
    )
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

    live: list[tuple[int, str, str]] = []
    seen_ttys: set[str] = set()
    for pid, tty in candidates:
        cwd = cwds.get(pid, "")
        if not cwd or not Path(cwd).is_dir():
            continue
        if folder and not _same_project(cwd, folder):
            continue
        if tty in seen_ttys:
            continue
        seen_ttys.add(tty)
        live.append((pid, tty, cwd))
    if not live:
        return []

    hosts = _detect_terminal_hosts([t for _, t, _ in live], [p for p, _, _ in live])
    now = time.time()
    home_dir = Path.home().resolve()
    rows: list[dict] = []
    for _pid, tty, cwd in live:
        host = hosts.get(tty, "Terminal")
        tty_short = Path(tty).name
        cwd_path = Path(cwd).resolve()
        proj_name = "~" if cwd_path == home_dir else cwd_path.name
        rows.append(
            {
                "id": f"live-tty:{tty}",
                "title": f"● 运行中 · {proj_name} ({host} · {tty_short})",
                "project": str(cwd_path),
                "branch": host,
                "updated_at": now,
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
    """Try delivering directly into a matching live terminal TUI session.

    Checks all 6 mainstream developer terminals in priority order:
      tmux -> Ghostty -> WezTerm -> Kitty -> iTerm2 -> Terminal.app
    Returns the terminal backend name on success, or None to fall back safely.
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
        procs.sort(key=lambda x: (x.get("tty") == pref, x["rank"]), reverse=True)
    ttys = [p["tty"] for p in procs if p.get("tty")]
    pids = [int(p["pid"]) for p in procs if p.get("pid")]
    if _try_tmux(ttys, prompt):
        return "tmux"
    if _try_ghostty(ttys, prompt):
        return "ghostty"
    if _try_wezterm(ttys, prompt):
        return "wezterm"
    if _try_kitty(pids, prompt):
        return "kitty"
    if _try_iterm2(ttys, prompt):
        return "iterm2"
    if _try_terminal_app(ttys, prompt):
        return "terminal"
    return None

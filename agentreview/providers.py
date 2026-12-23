"""Universal agent & optional host-aggregator capability registry.

Keeps AgentReview agent-agnostic: optional host aggregators (such as T3 Code)
are treated as ordinary adapters that stay 0ms no-ops when not installed, while
macOS and Web UIs read declarative capability & routing metadata instead of
hardcoding specific agent names.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# Declarative per-agent capabilities shared by CLI, RPC catalog, and native UI.
CAPABILITIES: dict[str, dict] = {
    "claude": {
        "supports_new_chat": True,
        "supports_session_input": False,
        "supports_mcp": True,
        "supports_live_tui": True,
        "hosted_prefixes": ("claude",),
    },
    "codex": {
        "supports_new_chat": True,
        "supports_session_input": False,
        "supports_mcp": True,
        "supports_live_tui": True,
        "hosted_prefixes": ("codex",),
    },
    "opencode": {
        "supports_new_chat": True,
        "supports_session_input": False,
        "supports_mcp": True,
        "supports_live_tui": True,
        "hosted_prefixes": (),
    },
    "agy": {
        "supports_new_chat": True,
        "supports_session_input": False,
        "supports_mcp": False,
        "supports_live_tui": True,
        "needs_project_for_offline": True,
        "hosted_prefixes": ("antigravity", "agy"),
    },
    "pi": {
        "supports_new_chat": True,
        "supports_session_input": False,
        "supports_mcp": False,
        "supports_live_tui": True,
        "hosted_prefixes": (),
    },
    "gemini": {
        "supports_new_chat": True,
        "supports_session_input": True,
        "supports_mcp": True,
        "supports_live_tui": True,
        "hosted_prefixes": ("gemini",),
    },
    "cursor": {
        "supports_new_chat": False,
        "supports_session_input": False,
        "supports_mcp": True,
        "supports_live_tui": False,
        "hosted_prefixes": (),
    },
    "windsurf": {
        "supports_new_chat": False,
        "supports_session_input": False,
        "supports_mcp": True,
        "supports_live_tui": False,
        "hosted_prefixes": (),
    },
    "t3": {
        "kind": "aggregator",
        "supports_new_chat": False,
        "supports_session_input": False,
        "supports_mcp": False,
        "supports_live_tui": False,
        "hosted_prefixes": (),
    },
    "manual": {
        "kind": "manual",
        "supports_new_chat": False,
        "supports_session_input": False,
        "supports_mcp": False,
        "supports_live_tui": False,
        "hosted_prefixes": (),
    },
}


def capabilities_for(agent_id: str) -> dict:
    """Return UI-safe capability flags for any agent/host ID."""
    base = CAPABILITIES.get(agent_id or "", {})
    return {
        "supports_new_chat": bool(base.get("supports_new_chat", False)),
        "supports_session_input": bool(base.get("supports_session_input", False)),
        "supports_mcp": bool(base.get("supports_mcp", False)),
        "supports_live_tui": bool(base.get("supports_live_tui", False)),
    }


def hosted_provider_prefixes(agent_id: str) -> tuple[str, ...]:
    return tuple(CAPABILITIES.get(agent_id or "", {}).get("hosted_prefixes", ()))


def t3_available() -> bool:
    """Zero-subprocess check for whether the optional T3 Code host is present."""
    if os.getenv("AGENTREVIEW_NO_T3", "").strip() in ("1", "true", "yes"):
        return False
    if (
        os.getenv("AGENTREVIEW_T3", "").strip()
        or os.getenv("T3CODE_THREAD_ID", "").strip()
        or os.getenv("T3CODE_HOME", "").strip()
    ):
        return True
    if shutil.which("t3") or (Path.home() / ".local/bin/t3").is_file():
        return True
    for root in (Path("/Applications"), Path.home() / "Applications"):
        for app in ("T3 Code.app", "T3 Code (Beta).app"):
            if (root / app).is_dir():
                return True
    return False


def detect_host_caller() -> dict | None:
    """Detect if the current command was invoked from an optional GUI host aggregator.

    Extensible hook: adding another host aggregator (e.g. IDE/desktop wrapper)
    only adds a detector here without coupling core delivery or UI code.
    """
    if os.getenv("AGENTREVIEW_NO_T3", "").strip() not in ("1", "true", "yes"):
        env_tid = (os.getenv("T3CODE_THREAD_ID") or "").strip()
        if env_tid:
            if env_tid.startswith("{"):
                raise ValueError("无效的宿主会话 ID")
            return {"host": "t3", "target": env_tid}
    return None


def enrich_session_row(row: dict, agent_id: str) -> dict:
    """Attach universal data-driven routing & badge metadata to a session dict."""
    out = dict(row)
    src = str(out.get("source") or "")
    route = str(out.get("route_agent") or (src if src == "t3" else agent_id))
    out["route_agent"] = route

    if src == "t3" and not out.get("host_badge"):
        prov = str(out.get("provider") or "").strip()
        badge = f"T3 · {prov}" if prov else "T3"
        if out.get("settled"):
            badge += " · 已结束"
        out["host_badge"] = badge

    surface = str(out.get("surface") or "")
    is_live = bool(out.get("live_tty")) or surface in ("tui_live", "gui_http")
    cap = CAPABILITIES.get(route, {})
    if cap.get("needs_project_for_offline") and not is_live and src != "t3":
        out["needs_project_pick"] = True
    else:
        out.setdefault("needs_project_pick", False)
    return out


def unify_sessions(agent, rows):
    """Coalesce exact identities within a provider and workspace, never by title."""
    from collections import Counter

    def key(row):
        return (
            row.get("route_agent", agent),
            row.get("project"),
            row.get("resume_id") or row.get("id"),
        )

    hosted = Counter(
        (row.get("project"), row["provider_session_id"])
        for row in rows
        if row.get("source") == "t3" and row.get("provider_session_id")
    )
    live = Counter(key(row) for row in rows if row.get("live_tty"))
    history = {
        key(row): row
        for row in rows
        if not row.get("live_tty") and row.get("surface") != "gui_http"
    }
    result = []
    seen = set()
    for row in rows:
        identity = key(row)
        route, project, sid = identity
        if (
            route == agent
            and agent != "t3"
            and project
            and hosted[project, sid] == 1
            and not row.get("live_tty")
        ):
            continue
        # Preserve independent running windows if their association is ambiguous.
        if row.get("live_tty") and (live[identity] > 1 or identity not in history):
            identity = (*identity, row["id"])
        if identity in seen:
            continue
        seen.add(identity)
        previous = history.get(identity)
        if previous and row.get("live_tty"):
            row = {
                **row,
                "title": previous["title"],
                "branch": previous.get("branch", ""),
                "history_id": previous["id"],
            }
        result.append(row)
    return result

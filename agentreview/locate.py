"""Fast local Pixel-to-Source code locator (<25ms, zero heavy dependencies)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

_IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".output",
    "target",
    ".cache",
    "coverage",
    ".pytest_cache",
    "Pods",
    ".build",
}

_UI_EXTS = {
    ".tsx",
    ".jsx",
    ".ts",
    ".js",
    ".vue",
    ".svelte",
    ".astro",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".less",
    ".swift",
    ".m",
    ".mm",
    ".inc",
    ".h",
    ".py",
    ".dart",
    ".kt",
    ".xml",
    ".qml",
}

_UTILITY_CLASS_RE = re.compile(
    r"^(?:"
    r"(?:hover|focus|active|dark|sm|md|lg|xl|2xl):"
    r"|(?:flex|grid|block|inline|hidden|relative|absolute|fixed|sticky)"
    r"|(?:w|h|min-w|max-w|min-h|max-h|p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|gap|space-[xy]|inset|top|bottom|left|right)-"
    r"|(?:text|bg|border|rounded|shadow|opacity|z|font|leading|tracking|items|justify|self|content|overflow|cursor|transition|duration|ease|ring|outline|fill|stroke|scale|translate|rotate)-?"
    r")"
)

_GENERIC_STRINGS = {
    "ok",
    "yes",
    "no",
    "cancel",
    "close",
    "save",
    "edit",
    "delete",
    "submit",
    "next",
    "back",
    "done",
    "确定",
    "取消",
    "关闭",
    "保存",
    "删除",
    "返回",
    "下一步",
}


def _extract_signals(
    *,
    url: str | None = None,
    element: dict | None = None,
    ocr_text: str | None = None,
    document: str | None = None,
) -> tuple[list[tuple[str, float, str]], list[str]]:
    """Extract (needle, weight, label) search tokens and URL path segments."""
    signals: list[tuple[str, float, str]] = []
    seen_needles: set[str] = set()

    def add(needle: str | None, weight: float, label: str):
        if not needle or not isinstance(needle, str):
            return
        clean = " ".join(needle.split()).strip()
        if len(clean) < 3 or len(clean) > 64:
            return
        low = clean.lower()
        if low in _GENERIC_STRINGS or low in seen_needles:
            return
        seen_needles.add(low)
        signals.append((clean, weight, label))

    if isinstance(element, dict):
        dom_id = element.get("dom_id")
        if isinstance(dom_id, str) and dom_id.strip():
            add(dom_id.strip(), 6.0, f"id #{dom_id.strip()}")
        for cls in element.get("dom_classes") or []:
            if isinstance(cls, str):
                c = cls.strip()
                if len(c) >= 4 and not _UTILITY_CLASS_RE.match(c):
                    add(c, 3.8, f"class .{c}")
        add(element.get("title"), 4.6, "element title")
        add(element.get("text"), 4.4, "element text")
        for anc in element.get("ancestor_path") or []:
            if isinstance(anc, str):
                # Extract #id or .semantic-class or CamelCase component token
                for m in re.findall(r"#([A-Za-z0-9_-]{3,40})", anc):
                    add(m, 4.2, f"ancestor #{m}")
                for m in re.findall(r"\b([A-Z][a-zA-Z0-9]{4,36})\b", anc):
                    if m not in ("Button", "Group", "Window", "StaticText", "ScrollArea"):
                        add(m, 2.2, f"ancestor {m}")

    if isinstance(ocr_text, str) and ocr_text.strip():
        lines = [ln.strip() for ln in ocr_text.splitlines() if 3 <= len(ln.strip()) <= 56]
        # Prefer distinctive medium-length UI phrases (avoid timestamps/numbers)
        lines.sort(key=lambda s: (len(s) < 6, abs(len(s) - 18)))
        for ln in lines[:4]:
            if re.fullmatch(r"[\d\s:./%-]+", ln):
                continue
            add(ln, 3.6, f'OCR "{ln[:28]}"')

    route_tokens: list[str] = []
    if isinstance(url, str) and url.strip():
        with suppress(ValueError):
            path = urlsplit(url.strip()).path
            for seg in path.strip("/").split("/"):
                seg = seg.strip().lower()
                if len(seg) >= 3 and not seg.isdigit() and len(seg) <= 32:
                    route_tokens.append(seg)

    # Cap to top 6 strongest needles so search stays <20ms
    signals.sort(key=lambda x: x[1], reverse=True)
    return signals[:6], route_tokens[:4]


def _rg_search_multi(
    root: Path, needles: list[str], max_hits_per_needle: int = 24
) -> dict[str, list[tuple[str, int]]]:
    """Single ripgrep directory walk matching all literal needles at once (4x-6x faster)."""
    rg = shutil.which("rg")
    out: dict[str, list[tuple[str, int]]] = {n: [] for n in needles}
    if not rg or not needles:
        return out
    cmd = [
        rg,
        "--json",
        "-F",
        "-n",
        "--max-filesize",
        "512K",
        "--max-count",
        "5",
        "--no-messages",
    ]
    for ign in ("node_modules", ".git", "dist", "build", ".venv", ".next", "target"):
        cmd.extend(["-g", f"!{ign}/**"])
    cmd.extend(["-g", "!*.lock", "-g", "!package-lock.json", "-g", "!*.min.*"])
    for n in needles:
        cmd.extend(["-e", n])
    cmd.append(str(root))
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=1.5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return out
    for raw in res.stdout.splitlines():
        with suppress(ValueError, KeyError, TypeError):
            ev = json.loads(raw)
            if ev.get("type") != "match":
                continue
            data = ev["data"]
            p = data["path"]["text"]
            ln = int(data["line_number"])
            for sm in data.get("submatches") or ():
                matched = sm.get("match", {}).get("text")
                if matched in out and len(out[matched]) < max_hits_per_needle:
                    out[matched].append((p, ln))
    return out


def _py_search_literal(root: Path, needle: str, max_hits: int = 20) -> list[tuple[str, int]]:
    hits: list[tuple[str, int]] = []
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORE_DIRS and not d.startswith(".")]
        for fname in filenames:
            p = Path(dirpath) / fname
            if p.suffix.lower() not in _UI_EXTS:
                continue
            scanned += 1
            if scanned > 800:
                return hits
            with suppress(OSError):
                if p.stat().st_size > 262_144:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                pos = text.find(needle)
                if pos != -1:
                    line_no = text.count("\n", 0, pos) + 1
                    hits.append((str(p), line_no))
                    if len(hits) >= max_hits:
                        return hits
    return hits


def _read_snippet(path: Path, line: int, radius: int = 3) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return ""
    if not lines:
        return ""
    start = max(1, line - radius)
    end = min(len(lines), line + radius)
    out = []
    for idx in range(start, end + 1):
        marker = ">" if idx == line else " "
        out.append(f"{marker}{idx:4d} | {lines[idx - 1][:140]}")
    return "\n".join(out)


def locate_source(
    project_dir: str | Path | None,
    *,
    url: str | None = None,
    element: dict | None = None,
    ocr_text: str | None = None,
    document: str | None = None,
    limit: int = 3,
) -> list[dict]:
    """Locate the most likely local source file:line candidates for a visual capture."""
    if not project_dir:
        return []
    root = Path(project_dir).expanduser()
    if not root.is_dir():
        return []
    root = root.resolve()

    candidates: dict[tuple[str, int], dict] = {}
    has_rg = shutil.which("rg") is not None

    # Direct local document inside project
    if isinstance(document, str) and document.strip():
        with suppress(OSError, ValueError):
            dp = Path(document).expanduser().resolve()
            if dp.is_file() and dp.is_relative_to(root):
                rel = str(dp.relative_to(root))
                candidates[(str(dp), 1)] = {
                    "abs_path": str(dp),
                    "path": rel,
                    "line": 1,
                    "score": 10.0,
                    "reasons": ["active document"],
                }

    signals, route_tokens = _extract_signals(
        url=url, element=element, ocr_text=ocr_text, document=document
    )

    file_scores: dict[str, dict] = {}
    rg_hits = (
        _rg_search_multi(root, [n for n, _, _ in signals])
        if (has_rg and signals)
        else {}
    )
    for needle, weight, label in signals:
        hits = (
            rg_hits.get(needle, [])
            if has_rg
            else _py_search_literal(root, needle)
        )
        # Penalize needles that appear in too many files (low specificity)
        specificity = 1.0 if len(hits) <= 2 else (0.75 if len(hits) <= 6 else 0.45)
        for abs_p, line_no in hits:
            with suppress(ValueError):
                rel = str(Path(abs_p).resolve().relative_to(root))
                entry = file_scores.get(abs_p)
                if not entry:
                    entry = {
                        "abs_path": str(Path(abs_p).resolve()),
                        "path": rel,
                        "line": line_no,
                        "best_signal": weight * specificity,
                        "score": 0.0,
                        "reasons": [],
                    }
                    file_scores[abs_p] = entry
                add_score = weight * specificity
                entry["score"] += add_score
                if add_score > entry["best_signal"]:
                    entry["best_signal"] = add_score
                    entry["line"] = line_no
                if label not in entry["reasons"]:
                    entry["reasons"].append(label)

    # Apply route affinity & UI file extension boosts
    for entry in file_scores.values():
        rel_low = entry["path"].lower()
        ext = Path(entry["path"]).suffix.lower()
        if ext in _UI_EXTS:
            entry["score"] += 1.2
        if any(seg in rel_low for seg in ("test", "spec", "__tests__", ".stories.")):
            entry["score"] *= 0.45
        for tok in route_tokens:
            if tok in rel_low:
                entry["score"] += 2.4
                r_lbl = f"route /{tok}"
                if r_lbl not in entry["reasons"]:
                    entry["reasons"].append(r_lbl)
        candidates[(entry["abs_path"], entry["line"])] = entry

    ranked = sorted(candidates.values(), key=lambda x: x["score"], reverse=True)
    results: list[dict] = []
    for item in ranked[: max(1, limit)]:
        # Calibrate raw score into intuitive 0.50..0.98 confidence
        raw = float(item["score"])
        if raw < 2.2:
            continue
        conf = round(min(0.98, 0.42 + 0.56 * (1.0 - 1.0 / (1.0 + raw / 4.5))), 2)
        snippet = _read_snippet(Path(item["abs_path"]), int(item["line"]), radius=3)
        results.append(
            {
                "path": item["path"],
                "abs_path": item["abs_path"],
                "line": int(item["line"]),
                "confidence": conf,
                "reasons": item["reasons"][:3],
                "snippet": snippet,
            }
        )
    return results

"""Bounded static markup hints. No browser, external resources, or script execution."""

import re
from html.parser import HTMLParser
from typing import ClassVar

_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\s*(?:!important)?\s*(?:;|$)",
    re.IGNORECASE,
)


def hidden(attrs):
    return (
        "hidden" in attrs
        or (attrs.get("aria-hidden") or "").lower() == "true"
        or attrs.get("display") == "none"
        or attrs.get("visibility") in ("hidden", "collapse")
        or bool(_HIDDEN_STYLE.search(attrs.get("style") or ""))
    )


class _StaticHTML(HTMLParser):
    """Collect the closest semantic block; never infer its on-screen coordinates."""

    _skip: ClassVar[set[str]] = {
        "script",
        "style",
        "template",
        "head",
        "noscript",
        "iframe",
        "object",
        "svg",
        "textarea",
    }
    _void: ClassVar[set[str]] = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
    _blocks: ClassVar[set[str]] = {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "button",
        "li",
        "th",
        "td",
        "label",
        "figcaption",
        "caption",
        "summary",
        "dt",
        "dd",
        "pre",
        "blockquote",
        "legend",
        "a",
    }

    def __init__(self):
        super().__init__()
        self.stack = []
        self.elements = []

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        if tag in self._void:
            if tag == "br":
                self.handle_data(" ")
            return
        if len(self.stack) >= 128:
            raise ValueError("Markup nested too deeply")
        skip = (
            (bool(self.stack) and self.stack[-1][1])
            or tag in self._skip
            or hidden(info)
        )
        self.stack.append((tag, bool(skip), (info.get("id") or "")[:120], []))

    def handle_data(self, data):
        if not self.stack or self.stack[-1][1] or len(self.elements) >= 5000:
            return
        for tag, _, elem_id, parts in reversed(self.stack):
            if (
                tag in self._blocks
                or elem_id
                or tag in ("div", "article", "section", "body")
            ):
                if len(parts) < 128:
                    parts.append(data[:500])
                return

    def handle_endtag(self, tag):
        if not any(entry[0] == tag for entry in self.stack):
            return
        while self.stack:
            current, skip, elem_id, parts = self.stack.pop()
            text = " ".join("".join(parts).split())[:400]
            if not skip and text and len(self.elements) < 5000:
                el = {
                    "kind": "html_element",
                    "tag": current,
                    "text": text,
                    "paginated": False,
                }
                if elem_id:
                    el["id"] = elem_id
                    if re.fullmatch(r"[a-zA-Z_][\w-]*", elem_id):
                        el["selector"] = "#" + elem_id
                self.elements.append(el)
            if current == tag:
                break


def extract_html(data):
    if len(data) > 8 * 1024 * 1024:
        return {}
    parser = _StaticHTML()
    try:
        parser.feed(data.decode("utf-8-sig", errors="replace"))
        parser.close()
        if parser.stack:
            parser.handle_endtag(parser.stack[0][0])
    except (ValueError, AssertionError):
        return {}
    return {1: parser.elements} if parser.elements else {}


def path_points(path, number_re):
    """Trace absolute/relative polygonal paths. Never interpret curve flags as coordinates."""
    if len(path) > 64000:
        return []
    tokens = re.findall(r"[A-Za-z]|" + number_re.pattern, path)
    x = y = start_x = start_y = 0.0
    points = []
    op = ""
    i = 0
    while i < len(tokens):
        if tokens[i].isalpha():
            op = tokens[i]
            i += 1
        command = op.upper()
        if command == "Z":
            x, y = start_x, start_y
            op = ""
            continue
        if command not in ("M", "L", "H", "V"):
            return []
        try:
            if command != "V":
                x = float(tokens[i]) + (x if op.islower() else 0)
                i += 1
            if command != "H":
                y = float(tokens[i]) + (y if op.islower() else 0)
                i += 1
        except (IndexError, ValueError):
            return []
        if command == "M":
            start_x, start_y = x, y
            op = "l" if op.islower() else "L"
        points.append((x, y))
    return points

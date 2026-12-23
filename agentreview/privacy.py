"""Sanitize desktop evidence before indexing, persisting or exporting it."""

import io
import math
import re

from PIL import Image, ImageDraw

from .messages import redact_secrets


def clean(value):
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value


def automatic(value):
    """Drop credentials and URL parameters embedded in automatic window/AX/OCR data."""
    if isinstance(value,str):
        return redact_secrets(re.sub(r"https?://[^\s<>\x27\x22]+",lambda m:safe_url(m[0]) or "[URL]",value,flags=re.IGNORECASE))
    if isinstance(value,dict):
        return {k:automatic(v) for k,v in value.items()}
    if isinstance(value,list):
        return [automatic(v) for v in value]
    return value


def prepare(entry):
    # Never run a regex over encoded media or mutate filesystem/routing identifiers.
    safe = dict(entry)
    for key in (
        "application",
        "window",
        "document",
        "url",
        "element",
        "ocr_text",
        "source_candidates",
        "text",
        "cursor_hex",
    ):
        if key in safe:
            safe[key] = (automatic if key not in ("text","url","source_candidates","document") else clean)(safe[key])
    if safe.get("masks") or safe.get("minimal"):
        for key in (
            "window",
            "document",
            "url",
            "element",
            "ocr_text",
            "cursor_hex",
            "raw_png",
            "source_project",
            "project",
        ):
            safe.pop(key, None)
        safe["source_candidates"] = []
    return safe


def regions(masks):
    if masks is None:
        return []
    if not isinstance(masks,(list,tuple)) or len(masks)>128:
        raise ValueError("遮挡区域无效或过多，请重新框选")
    result=[]
    for rect in masks:
        if (not isinstance(rect,(tuple,list)) or len(rect)!=4 or
                any(type(n) not in (int,float) for n in rect)):
            raise ValueError("遮挡区域无效，请重新框选")
        x,y,right,bottom=rect
        if not (0 <= x < right <= 1 and 0 <= y < bottom <= 1):
            raise ValueError("遮挡区域无效，请重新框选")
        result.append((x,y,right,bottom))
    return result


def mask_image(data, masks):
    """Use normalized top-left coordinates. Cover edges before any resampling."""
    masks=regions(masks)
    if not masks:
        return data
    with Image.open(io.BytesIO(data)) as src:
        image = src.convert("RGB")
    draw = ImageDraw.Draw(image)
    for rect in masks:
        x, y, right, bottom = rect
        draw.rectangle(
            (
                math.floor(x * image.width) - 2,
                math.floor(y * image.height) - 2,
                math.ceil(right * image.width) + 2,
                math.ceil(bottom * image.height) + 2,
            ),
            fill="#18191d",
        )
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()

# Handle route parameters as well as query strings. This deliberately does
# not modify a user's URL for navigation, only the copy attached to feedback.
def safe_route(path):
    from urllib.parse import unquote
    segments=path.split("/")
    sensitive_next=False
    for i,value in enumerate(segments):
        decoded=unquote(value)
        if decoded and (sensitive_next or "@" in decoded or re.fullmatch(
                r"(?i)(?:[0-9a-f]{24,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[A-Za-z0-9_-]{32,})",decoded)):
            segments[i]="[REDACTED]"
        sensitive_next=decoded.lower() in {"token","reset-password","verify-email","reset","invite","magic-link","access_token","auth-token","password-reset"}
    return redact_secrets("/".join(segments))


def safe_url(raw):
    from urllib.parse import urlsplit, urlunsplit
    if not isinstance(raw,str) or not raw.strip():
        return None
    try:
        u=urlsplit(raw.strip())
        port=u.port
    except ValueError:
        return None
    if u.scheme not in ("http","https") or not u.hostname:
        return None
    host=f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return urlunsplit((u.scheme,f"{host}:{port}" if port else host,safe_route(u.path),"",""))[:500]


def diagnostic(value):
    """Minimize optional browser logs before they enter history, even in memory."""
    text=" ".join(str(value or "").split())
    text=re.sub(r"https?://[^\s<>\x27\x22]+",lambda m:safe_url(m[0]) or "[URL]",text,flags=re.IGNORECASE)
    text=re.sub(r"(?<!\w)(/[^\s?#]*)[?#]\S+",r"\1",text)
    return redact_secrets(text)[:220]


# Paths belong to the local CLI and native inspector. The paired web app uses
# scoped media URLs, including for new uploads and mutations returning a review.
_LOCAL_ONLY = frozenset({
    "project","source_project","abs_path","source_candidates","snippet",
    "path","editable_path","file_path","keyframe_paths","crop_path","raw_before_path",
    "previous_report","previous_comparison","before_path","after_path","diff_path","annotation_path","auto_report",
    "verification","window_id","window_rect","screen_rect","relative_box","document",
    "request_id","submission_digest","preparing_until","rejecting_until","receipt","ticket",
    "baseline_safe","masks","owned_recording","video_path","prepared_digest",
    "file_policy","local_source","snapshot_digest","source_path","snapshot_path","deliverable_path","request_receipts","desktop_capture",
})


def browser_view(value,*,prefix="",field=""):
    if isinstance(value,list):
        return [browser_view(v,prefix=prefix,field=field) for v in value]
    if isinstance(value,dict):
        return {key:browser_view(child,prefix=prefix,field=key) for key,child in value.items() if key not in _LOCAL_ONLY}
    if (prefix and field in ("crop","current_crop","original_page","url","keyframes") and
        isinstance(value,str) and value.startswith("/api/reviews/")):
        return prefix+value[4:]
    return value

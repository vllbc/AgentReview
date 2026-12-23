"""Revocable browser sessions, independent even in tabs sharing one cookie jar.

The channel selects a tab, it is not an access token. A matching HttpOnly
cookie is also required. Neither value authorizes the desktop management API.
"""
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import agents

LIFETIME=8*60*60
MAX_TABS=40


def now():
    return time.monotonic()


@dataclass(frozen=True)
class _Tab:
    home: Path
    secret: str
    scope: str
    expires: float
    opened: float
    browser: str


_lock=threading.Lock()
_tabs: dict[str,_Tab]={}


def _expire():
    current=now()
    for selector in [key for key,t in _tabs.items() if t.expires<=current]:
        del _tabs[selector]


def _label(ua):
    for marker,name in (("Firefox/","Firefox"),("Edg/","Edge"),("Chrome/","Chrome"),("Safari/","Safari")):
        if marker in ua:
            return name
    return "Browser"


def create(scope,user_agent):
    home=agents.home()
    selector,secret=secrets.token_hex(16),secrets.token_hex(32)
    with _lock:
        _expire()
        current=[k for k,t in _tabs.items() if t.home==home]
        if len(current)>=MAX_TABS:
            _tabs.pop(current[0])
        _tabs[selector]=_Tab(home,secret,scope,now()+LIFETIME,time.time(),_label(user_agent))
    return selector,secret


def scope(selector,cookie):
    if not selector or not cookie:
        return None
    with _lock:
        entry=_tabs.get(selector)
        if (entry and entry.home==agents.home() and entry.expires>now()
                and secrets.compare_digest(cookie.encode(),entry.secret.encode())):
            return entry.scope
    return None


def listing():
    home=agents.home()
    with _lock:
        _expire()
        return {"sessions":[{"id":key,"scope":t.scope,"opened":t.opened,
                    "expires":t.opened+LIFETIME,"browser":t.browser}
                 for key,t in reversed(_tabs.items()) if t.home==home]}


def revoke(selector=None,*,all_tabs=False,ids=None):
    if all_tabs and (ids is not None or selector) or (ids is not None and selector):
        raise ValueError("一次只能选择一种断开方式")
    selected=ids if ids is not None else [selector]
    if not all_tabs and (not isinstance(selected,list) or not 1<=len(selected)<=MAX_TABS or
            any(not isinstance(item,str) or not re.fullmatch(r"[a-f0-9]{32}",item) for item in selected)):
        raise ValueError("请选择要断开的浏览器连接")
    home=agents.home()
    with _lock:
        _expire()
        keys=[k for k,t in _tabs.items() if t.home==home and (all_tabs or k in selected)]
        for key in keys:
            del _tabs[key]
    return {"revoked":len(keys)}

"""Pair two windows in a single browser cookie jar. No live browser or remote service."""
import json

import pytest
from fastapi.testclient import TestClient
from test_safety import shot

from agentreview import access, client, desktop, server


@pytest.fixture(autouse=True)
def private_home(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTREVIEW_HOME",str(tmp_path))
    monkeypatch.delenv("T3CODE_THREAD_ID",raising=False)


def connect(tab,review=None):
    result=tab.post("/api/pair",json={"code":access.issue_pairing(review)})
    assert result.status_code==204
    selector=result.headers["x-agentreview-channel"]
    assert len(selector)==32
    prefix="/api/view/"+selector
    cookie=result.headers["set-cookie"].lower()
    assert f"path={prefix}" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    return prefix


def test_windows_keep_scope_and_logout_independently():
    left,right=[desktop.send(shot(text=name),None)["id"] for name in ("left","right")]
    with TestClient(server.app,headers={"X-Review":"1"}) as tab:
        a,b=connect(tab,left),connect(tab,right)
        assert a!=b and tab.get("/api/reviews").status_code==403
        assert tab.get(a+"/session").json()["review_id"]==left
        assert tab.get(b+"/session").json()["review_id"]==right
        assert tab.get(b+"/reviews/"+left).status_code==403
        assert tab.get(a+"/reviews/"+right).status_code==403
        crop=tab.get(a+"/reviews/"+left+"/feedback").json()["comments"][0]["crop"]
        assert crop.startswith(a+"/reviews/") and tab.get(crop).status_code==200
        assert tab.get(crop.replace(a,b)).status_code==403
        assert tab.get(a+"/agent").status_code==403
        assert tab.post(a+"/logout").status_code==204
        assert tab.get(crop).status_code==403
        assert tab.get(b+"/reviews/"+right).status_code==200


def test_session_manager_only_exposes_session_metadata_and_can_revoke():
    rid=desktop.send(shot(text="private comment"),None)["id"]
    with TestClient(server.app,headers={"X-Review":"1","User-Agent":"Chrome/150.0 secret-device"}) as tab:
        a,b=connect(tab),connect(tab,rid)
        assert tab.post(a+"/client/rpc",json={"client":"browser_sessions"}).status_code==403
        sessions=client.request({"client":"browser_sessions"})["sessions"]
        assert len(sessions)==2
        listing=json.dumps(sessions)
        for cookie in tab.cookies.jar:
            assert cookie.value not in listing
        assert "secret-device" not in listing and "private comment" not in listing
        assert {item["scope"] for item in sessions}=={"*",rid}
        item=next(s for s in sessions if s["scope"]==rid)
        assert client.request({"client":"revoke_browser","id":item["id"]})["revoked"]==1
        assert tab.get(b+"/session").status_code==403
        assert tab.get(a+"/session").status_code==200
        with pytest.raises(ValueError):
            client.request({"client":"revoke_browser","id":""})
        assert client.request({"client":"revoke_browser","all":True})["revoked"]==1
        assert tab.get(a+"/session").status_code==403
        assert client.request({"client":"browser_sessions"})["sessions"]==[]


def test_revoke_only_the_connections_visible_at_confirmation():
    with TestClient(server.app,headers={"X-Review":"1"}) as tab:
        first,second=connect(tab),connect(tab)
        ids=[row["id"] for row in client.request({"client":"browser_sessions"})["sessions"]]
        fresh=connect(tab)
        for invalid in ([], "all", [None], ["wrong id"], ids*45):
            with pytest.raises(ValueError):
                client.request({"client":"revoke_browser","ids":invalid})
        assert len(client.request({"client":"browser_sessions"})["sessions"])==3
        command={"client":"revoke_browser","ids":ids}
        assert client.request(command)["revoked"]==2
        assert client.request(command)["revoked"]==0
        assert tab.get(first+"/session").status_code==tab.get(second+"/session").status_code==403
        assert tab.get(fresh+"/session").status_code==200


def test_expired_and_revoked_tabs_do_not_regain_access_with_an_old_cookie(monkeypatch):
    from agentreview import browser_sessions
    with TestClient(server.app,headers={"X-Review":"1"}) as tab:
        path=connect(tab)
        cookie=next(iter(tab.cookies.jar))
        assert cookie.path==path
        assert tab.get(path+"/session",headers={"origin":"http://127.0.0.1:3001"}).status_code==403
        assert tab.get(path+"/session",headers={"sec-fetch-site":"cross-site"}).status_code==403
        assert tab.get(path+"/session").status_code==200
        epoch=browser_sessions.now()
        monkeypatch.setattr(browser_sessions,"now",lambda:epoch+28801)
        assert tab.get(path+"/session").status_code==403
        assert not client.request({"client":"browser_sessions"})["sessions"]

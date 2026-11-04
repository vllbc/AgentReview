import base64
import io
import json

import pytest
from PIL import Image
from test_review import client, img  # noqa: F401

from agentreview import desktop, live, t3


@pytest.mark.parametrize("mode", ["local", "sent", "blocked", "uncertain"])
def test_desktop(client, monkeypatch, mode):  # noqa: F811
    calls = []

    def mock(*args, **kwargs):
        if args[1] == "show":
            return json.dumps(
                {
                    "thread": {
                        "threadId": "owner",
                        "pendingRequestCount": int(mode == "blocked"),
                    }
                }
            )
        calls.append(args)
        if mode == "uncertain":
            raise OSError
        return "{}"

    monkeypatch.setattr(t3, "command", mock)
    with pytest.raises(ValueError):
        desktop.send({"text": " "}, None)
    result = desktop.send(
        {
            "text": "private note",
            "application": "Preview",
            "document": "/tmp/private.pdf",
            "screen_rect": [-80, 30, 40, 50],
            "png": base64.b64encode(img()[1]).decode(),
        },
        None if mode == "local" else "owner",
    )
    assert result["delivery"] == mode
    assert len(calls) == int(mode in ("sent", "uncertain"))
    if calls:
        assert calls[0][2:4] == ("owner", result["message"])
    assert "private" not in result["message"]
    assert client.get("/api/reviews").json() == []
    rid = result["id"]
    url = "/api/reviews/" + rid
    data = client.get(url + "/feedback").json()
    assert data["desktop"] and not data["web"]
    c = data["comments"][0]
    assert c["text"] == "private note" and c["status"] == "submitted"
    assert c["matched_elements"][0]["document"] == "/tmp/private.pdf"
    assert Image.open(io.BytesIO(client.get(c["crop"]).content)).size == (400, 300)
    with pytest.raises(ValueError):
        live.complete(rid, data["batch"])
    with pytest.raises(ValueError):
        live.complete(rid, "old", "desktop")
    live.complete(rid, data["batch"], "desktop")
    assert client.get(url + "/feedback").json()["comments"][0]["status"] == "review"

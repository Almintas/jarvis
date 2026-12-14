from __future__ import annotations

import asyncio

import pytest

from jarvis.hud import StateHub

from .test_jarvis import TOKEN, client  # noqa: F401  (fixture)

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_hud_page_is_public(client):
    r = client.get("/hud")
    assert r.status_code == 200
    assert "<canvas" in r.text


@pytest.mark.parametrize("method,path", [("get", "/events"), ("get", "/state"), ("post", "/state"), ("post", "/hud")])
def test_hud_api_needs_token(client, method, path):
    r = getattr(client, method)(path, **({"json": {"state": "idle"}} if method == "post" else {}))
    assert r.status_code == 401


def test_state_can_be_set_and_read(client):
    r = client.post("/state", json={"state": "listening"}, headers=AUTH)
    assert r.status_code == 200
    assert client.get("/state", headers=AUTH).json() == {"state": "listening", "text": ""}


def test_unknown_state_rejected(client):
    assert client.post("/state", json={"state": "dancing"}, headers=AUTH).status_code == 422


def test_command_reply_is_shown_as_speaking(client):
    client.post("/command", json={"text": "noriu pažaisti savo žaidimą"}, headers=AUTH)
    assert client.get("/state", headers=AUTH).json() == {"state": "speaking", "text": "Paleista."}


def test_hub_streams_current_state_then_changes():
    async def run():
        hub = StateHub()
        hub.publish("thinking")
        queue = hub.subscribe()
        gen = hub.stream(queue)
        first = await gen.__anext__()
        # publish() iš kitos gijos, kaip sinchroniniame FastAPI handleryje
        await asyncio.to_thread(hub.publish, "speaking", "Labas")
        second = await gen.__anext__()
        await gen.aclose()
        return first, second, hub._subs

    first, second, subs = asyncio.run(run())
    assert first == 'data: {"state": "thinking", "text": ""}\n\n'
    assert second == 'data: {"state": "speaking", "text": "Labas"}\n\n'
    assert subs == set()


def test_show_text_tool_sends_panel_to_open_huds():
    from jarvis.hud import show_text_tool
    from jarvis.tools.base import ToolError

    hub = StateHub()
    t = show_text_tool(hub)
    with pytest.raises(ToolError):  # HUD neatidarytas
        t.run({"title": "Vertimas", "text": "Labas"})

    async def scenario():
        queue = hub.subscribe()
        assert (await queue.get())["state"] == "idle"
        assert "HUD" in t.run({"title": "Vertimas", "text": "Pirmas sakinys.\n\nAntras."})
        return await queue.get()

    event = asyncio.run(scenario())
    assert event == {"panel": {"title": "Vertimas", "text": "Pirmas sakinys.\n\nAntras."}}
    assert hub.current["state"] == "idle"  # būsena nepakito


def test_show_text_tool_is_available_to_claude(client):
    assert "show_text_on_hud" in client.app.state.toolbox.names


def test_hud_page_has_text_panel(client):
    html = client.get("/hud").text
    assert 'id="panel"' in html and "showPanel(ev.panel)" in html

"""The page's single live WebSocket: auth, assistant events, server-side polls."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from deepdeck_learner import app as app_module
from deepdeck_learner.app import create_app
from deepdeck_learner.live_socket import loopback_origin, pollable


def _connect(client: TestClient, token: str, origin: str = "http://127.0.0.1:8765") -> Any:
    socket = client.websocket_connect("/api/v1/live", headers={"origin": origin})
    session = socket.__enter__()
    session.send_json({"op": "auth", "token": token})
    assert session.receive_json() == {"op": "ready"}
    return socket, session


def test_live_socket_requires_the_local_token_and_a_local_origin(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        with client.websocket_connect("/api/v1/live") as socket:
            socket.send_json({"op": "auth", "token": "wrong"})
            with pytest.raises(WebSocketDisconnect) as closed:
                socket.receive_json()
            assert closed.value.code == 4401
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect(
                "/api/v1/live", headers={"origin": "https://evil.test"}
            ) as socket,
        ):
            socket.receive_json()
        assert refused.value.code == 4403
    assert loopback_origin("http://localhost:4173") and not loopback_origin(
        "http://127.0.0.1.evil.test"
    )


def test_assistant_turn_streams_over_the_socket(tmp_path, monkeypatch):
    async def chat(_root, payload, *_args, on_event):
        on_event({"type": "delta", "text": "Bonjour"})
        return {"message": "Bonjour", "toolEvents": [], "agents": []}

    monkeypatch.setattr(app_module, "agent_chat", chat)
    with TestClient(create_app(tmp_path)) as client:
        token = client.get("/api/v1/session").json()["token"]
        socket, session = _connect(client, token)
        try:
            session.send_json(
                {"op": "subscribe", "id": "a1", "channel": "assistant", "payload": {"messages": []}}
            )
            events = []
            while True:
                message = session.receive_json()
                assert message["id"] == "a1"
                if message.get("end"):
                    break
                events.append(message["event"]["type"])
            assert events == ["status", "delta", "done"]
        finally:
            socket.__exit__(None, None, None)


def test_unsubscribe_cancels_a_running_assistant_turn(tmp_path, monkeypatch):
    cancelled: list[bool] = []

    async def chat(*_args, on_event):
        on_event({"type": "delta", "text": "partial"})
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    monkeypatch.setattr(app_module, "agent_chat", chat)
    with TestClient(create_app(tmp_path)) as client:
        token = client.get("/api/v1/session").json()["token"]
        socket, session = _connect(client, token)
        try:
            session.send_json(
                {"op": "subscribe", "id": "a2", "channel": "assistant", "payload": {}}
            )
            assert session.receive_json()["event"]["type"] == "status"
            assert session.receive_json()["event"]["type"] == "delta"
            session.send_json({"op": "unsubscribe", "id": "a2"})
            session.send_json({"op": "ping"})
            assert session.receive_json() == {"op": "pong"}
        finally:
            socket.__exit__(None, None, None)
    assert cancelled == [True]


def test_poll_pushes_a_local_route_only_when_it_changes(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        token = client.get("/api/v1/session").json()["token"]
        socket, session = _connect(client, token)
        try:
            session.send_json(
                {
                    "op": "subscribe",
                    "id": "p1",
                    "channel": "poll",
                    "path": "/api/v1/health",
                    "intervalMs": 1000,
                }
            )
            assert session.receive_json() == {"id": "p1", "status": 200, "data": {"status": "ok"}}
            session.send_json(
                {"op": "subscribe", "id": "p2", "channel": "poll", "path": "/api/v1/live"}
            )
            assert session.receive_json() == {"id": "p2", "error": "Unsupported live subscription."}
            # The unchanged health answer is not resent; the next message is the pong.
            session.send_json({"op": "ping"})
            assert session.receive_json() == {"op": "pong"}
        finally:
            socket.__exit__(None, None, None)
    assert pollable("/api/v1/jobs?view=player")
    assert not pollable("/assets/index.js") and not pollable("/api/v1/../secrets")

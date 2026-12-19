"""One WebSocket per page for every live update.

Chrome keeps at most six HTTP/1.1 connections per host. Long-lived HTTP
requests (SSE, long polls) held those slots and starved ordinary requests and
card images. WebSockets do not use that pool, so all live updates travel over
this single socket, multiplexed by subscription id:

- ``assistant``: the assistant turn's events (status, delta, tool, done/error);
- ``poll``: a local GET route re-read on the server every ``intervalMs`` and
  pushed only when its answer changes (jobs, competition progress, ...).

Client messages: ``auth`` (first, with the local session token), ``subscribe``,
``unsubscribe`` and ``ping``. Server messages: ``ready``, ``{id, event}``,
``{id, data, status}``, ``{id, error}``, ``{id, end}`` and ``pong``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
from collections.abc import Callable, Coroutine
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

AssistantRunner = Callable[
    [dict[str, Any], Callable[[dict[str, Any]], None]], Coroutine[Any, Any, None]
]

LIVE_PATH = "/api/v1/live"
MAX_SUBSCRIPTIONS = 16
MIN_POLL_MS = 250
"""A table being prepared is read every 250 ms (`TableLaunch`): reading a job is a memory lookup."""
MAX_POLL_MS = 60_000
AUTH_TIMEOUT_SECONDS = 5.0
POLL_REQUEST_TIMEOUT_SECONDS = 30.0
_LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}


def loopback_origin(origin: str | None) -> bool:
    """WebSockets bypass CORS: only accept pages served from this computer."""
    if not origin:
        return True  # non-browser local clients send no Origin
    try:
        host = urlsplit(origin).hostname or ""
    except ValueError:
        return False
    return host in _LOOPBACK or host.endswith(".localhost")


def pollable(path: Any) -> bool:
    if not isinstance(path, str) or len(path) > 512 or not path.startswith("/api/v1/"):
        return False
    route = path.split("?", 1)[0]
    return route != LIVE_PATH and ".." not in route and "\\" not in route and "#" not in path


def register_live_socket(app: FastAPI, *, token: str, assistant: AssistantRunner) -> None:
    @app.websocket(LIVE_PATH)
    async def live(socket: WebSocket) -> None:
        if not loopback_origin(socket.headers.get("origin")):
            await socket.close(code=4403)
            return
        await socket.accept()
        try:
            hello = await asyncio.wait_for(socket.receive_json(), AUTH_TIMEOUT_SECONDS)
        except (TimeoutError, asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            await _close(socket, 4401)
            return
        supplied = hello.get("token") if isinstance(hello, dict) else None
        if not (
            isinstance(hello, dict)
            and hello.get("op") == "auth"
            and isinstance(supplied, str)
            and secrets.compare_digest(supplied, token)
        ):
            await _close(socket, 4401)
            return
        await _Session(app, socket, token, assistant).run()


async def _close(socket: WebSocket, code: int) -> None:
    with contextlib.suppress(RuntimeError):
        await socket.close(code=code)


class _Session:
    def __init__(self, app: FastAPI, socket: WebSocket, token: str, assistant: AssistantRunner):
        self.app, self.socket, self.token, self.assistant = app, socket, token, assistant
        self.tasks: dict[str, asyncio.Task[None]] = {}
        self.send_lock = asyncio.Lock()
        self.client: httpx.AsyncClient | None = None

    async def send(self, message: dict[str, Any]) -> None:
        async with self.send_lock:
            await self.socket.send_text(json.dumps(message, ensure_ascii=False, default=str))

    async def run(self) -> None:
        await self.send({"op": "ready"})
        try:
            while True:
                try:
                    message = await self.socket.receive_json()
                except ValueError:
                    await self.send({"error": "Messages must be JSON."})
                    continue
                if isinstance(message, dict):
                    await self.handle(message)
        except WebSocketDisconnect:
            pass
        finally:
            # Leaving the page ends every subscription; nothing keeps running for it.
            for task in self.tasks.values():
                task.cancel()
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
            if self.client is not None:
                await self.client.aclose()

    async def handle(self, message: dict[str, Any]) -> None:
        op, sub = message.get("op"), message.get("id")
        if op == "ping":
            await self.send({"op": "pong"})
            return
        if not isinstance(sub, str) or not 0 < len(sub) <= 64:
            await self.send({"error": "A subscription id is required."})
            return
        if op == "unsubscribe":
            task = self.tasks.pop(sub, None)
            if task is not None:
                task.cancel()
            return
        if op != "subscribe":
            await self.send({"id": sub, "error": "Unknown operation."})
            return
        if sub in self.tasks:
            await self.send({"id": sub, "error": "This subscription id is already in use."})
            return
        if len(self.tasks) >= MAX_SUBSCRIPTIONS:
            await self.send({"id": sub, "error": "Too many live subscriptions on this page."})
            return
        channel = message.get("channel")
        if channel == "assistant" and isinstance(message.get("payload"), dict):
            work = self.assistant_turn(sub, message["payload"])
        elif channel == "poll" and pollable(message.get("path")):
            interval = message.get("intervalMs")
            interval = interval if isinstance(interval, int) else 2_000
            work = self.poll(sub, message["path"], min(max(interval, MIN_POLL_MS), MAX_POLL_MS))
        else:
            await self.send({"id": sub, "error": "Unsupported live subscription."})
            return
        task = asyncio.create_task(work)
        self.tasks[sub] = task
        task.add_done_callback(self._forget(sub))

    def _forget(self, sub: str) -> Callable[[asyncio.Task[None]], None]:
        def forget(task: asyncio.Task[None]) -> None:
            if self.tasks.get(sub) is task:
                del self.tasks[sub]

        return forget

    async def assistant_turn(self, sub: str, payload: dict[str, Any]) -> None:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def emit(event: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, event)

        runner = asyncio.create_task(self.assistant(payload, emit))
        try:
            await self.send(
                {"id": sub, "event": {"type": "status", "message": "Connecting to your assistant…"}}
            )
            while True:
                event = await queue.get()
                await self.send({"id": sub, "event": event})
                if event.get("type") in {"done", "error"}:
                    break
            await self.send({"id": sub, "end": True})
        finally:
            if not runner.done():
                runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def poll(self, sub: str, path: str, interval_ms: int) -> None:
        if self.client is None:
            # In-process requests: same routes, auth and diagnostics, no extra socket.
            self.client = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://127.0.0.1",
                timeout=POLL_REQUEST_TIMEOUT_SECONDS,
                headers={"X-DeepDeck-Token": self.token},
            )
        last: tuple[int, bytes] | None = None
        while True:
            try:
                response = await self.client.get(path)
                current = (response.status_code, response.content)
                if current != last:
                    last = current
                    try:
                        data = response.json()
                    except ValueError:
                        data = None
                    await self.send({"id": sub, "status": response.status_code, "data": data})
            except httpx.HTTPError:
                await self.send({"id": sub, "status": 503, "data": None})
                last = None
            await asyncio.sleep(interval_ms / 1000)

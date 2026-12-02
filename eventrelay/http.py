from __future__ import annotations

import json
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

from eventrelay.log import record
from eventrelay.policy import BODY_LIMIT


class RequestBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id

        async def respond(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
                record("request", request_id=request_id, status=message["status"])
            await send(message)

        body = bytearray()
        while True:
            chunk = await receive()
            if chunk["type"] == "http.disconnect":
                return
            if len(body) + len(chunk.get("body", b"")) > BODY_LIMIT:
                await respond(
                    {
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [(b"content-type", b"application/json")],
                    }
                )
                await respond(
                    {
                        "type": "http.response.body",
                        "body": json.dumps({"error": "body_too_large"}).encode(),
                    }
                )
                return
            body.extend(chunk.get("body", b""))
            if not chunk.get("more_body", False):
                break
        sent = False

        async def buffered() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, buffered, respond)

"""Single-process, local demonstration ASGI receiver."""

import asyncio
import os
import time
from typing import TYPE_CHECKING, Any
from uuid import UUID

from eventrelay.policy import BODY_LIMIT, SCENARIOS, endpoint_key, verified

if TYPE_CHECKING:
    from starlette.types import Receive, Scope, Send
else:
    Receive = Scope = Send = Any


class Receiver:
    def __init__(self, master: bytes, delay: float = 3) -> None:
        self.master = master
        self.delay = delay
        self.calls: dict[UUID, int] = {}
        self.seen: set[UUID] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def respond(status: int, body: bytes = b"", retry: bool = False) -> None:
            headers = [(b"retry-after", b"1")] if retry else []
            await send({"type": "http.response.start", "status": status, "headers": headers})
            await send({"type": "http.response.body", "body": body})

        if scope["type"] != "http":
            raise RuntimeError("Receiver requires HTTP and --lifespan off")
        path = scope["path"].removeprefix("/")
        if path == "health" and scope["method"] == "GET":
            await respond(200)
            return
        if scope["method"] != "POST" or path not in SCENARIOS:
            await respond(404)
            return
        body = bytearray()
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            if len(body) + len(msg["body"]) > BODY_LIMIT * 6:
                await respond(413)
                return
            body.extend(msg["body"])
            if not msg.get("more_body"):
                break
        headers = dict(scope["headers"])
        try:
            event = UUID(headers[b"webhook-id"].decode())
            endpoint = UUID(headers[b"webhook-endpoint"].decode())
            valid = verified(
                endpoint_key(self.master, endpoint),
                event,
                headers[b"webhook-timestamp"].decode(),
                bytes(body),
                headers[b"webhook-signature"].decode(),
                int(time.time()),
            )
        except (KeyError, ValueError):
            valid = False
        if not valid:
            await respond(401)
            return
        self.calls[event] = self.calls.get(event, 0) + 1
        if path == "permanent" or (path == "repaired" and self.calls[event] == 1):
            await respond(410)
        elif path == "unavailable" or (path == "temporary" and self.calls[event] <= 2):
            await respond(503, retry=True)
        else:
            duplicate = event in self.seen
            self.seen.add(event)
            if path == "slow":
                await asyncio.sleep(self.delay)
            await respond(200, b"duplicate" if duplicate else b"accepted")


def create() -> Receiver:
    return Receiver(bytes.fromhex(os.environ["SIGNING_MASTER"]))

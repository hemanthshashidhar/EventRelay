import unittest
from typing import Any

import httpx

from eventrelay.http import RequestBoundary
from eventrelay.policy import BODY_LIMIT


class BodyLimit(unittest.IsolatedAsyncioTestCase):
    async def test_streamed_limit_and_request_id(self) -> None:
        calls: list[bytes] = []

        async def echo(scope: Any, receive: Any, send: Any) -> None:
            calls.append((await receive())["body"])
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def chunks():
            yield bytes(BODY_LIMIT)
            yield b"!"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=RequestBoundary(echo)), base_url="http://test"
        ) as client:
            rejected = await client.post("/", content=chunks())
            accepted = await client.post("/", content=bytes(BODY_LIMIT))
        self.assertEqual(rejected.status_code, 413)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(calls, [bytes(BODY_LIMIT)])
        self.assertNotEqual(rejected.headers["x-request-id"], accepted.headers["x-request-id"])

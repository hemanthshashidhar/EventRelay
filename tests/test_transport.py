import unittest
from uuid import uuid4

import httpx

from eventrelay.config import Settings
from eventrelay.policy import SCENARIOS
from eventrelay.receiver import Receiver
from eventrelay.transport import transmit


class SignedDelivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.receiver = Receiver(bytes(32), delay=0)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.receiver))
        self.cfg = Settings(
            "",
            bytes(32),
            frozenset("http://receiver:8001/" + p for p in SCENARIOS),
            True,
            1,
            3,
            4,
            2,
            1,
        )
        self.endpoint = uuid4()
        self.event = uuid4()

    async def asyncTearDown(self) -> None:
        await self.client.aclose()

    async def send_event(self, path: str) -> tuple[str, int | None]:
        result = await transmit(
            self.client,
            self.cfg,
            self.event,
            self.endpoint,
            "http://receiver:8001/" + path,
            b'{"x":1}',
        )
        return result.outcome, result.status

    async def test_temporary_failure_then_success(self) -> None:
        self.assertEqual(await self.send_event("temporary"), ("transient", 503))
        self.assertEqual(await self.send_event("temporary"), ("transient", 503))
        self.assertEqual(await self.send_event("temporary"), ("success", 200))
        self.assertEqual(self.receiver.seen, {self.event})

    async def test_permanent_and_policy_denial(self) -> None:
        self.assertEqual(await self.send_event("permanent"), ("permanent", 410))
        self.assertEqual(await self.send_event("unknown"), ("permanent", None))
        self.assertEqual(self.receiver.calls[self.event], 1)

    async def test_repeated_signed_request(self) -> None:
        await self.send_event("success")
        import time

        from eventrelay.policy import endpoint_key, signature

        stamp = str(int(time.time()))
        headers = {
            "webhook-endpoint": str(self.endpoint),
            "webhook-id": str(self.event),
            "webhook-timestamp": stamp,
            "webhook-signature": signature(
                endpoint_key(bytes(32), self.endpoint), self.event, stamp, b'{"x":1}'
            ),
        }
        url = "http://receiver:8001/success"
        response = await self.client.post(url, headers=headers, content=b'{"x":1}')
        self.assertEqual(response.content, b"duplicate")
        self.assertEqual(
            (await self.client.post(url, headers=headers, content=b"changed")).status_code, 401
        )
        self.assertEqual(self.receiver.calls[self.event], 2)

    async def test_redirect_blocked(self) -> None:
        async def redirect(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "receiver")
            return httpx.Response(302, headers={"Location": "http://elsewhere/"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as client:
            result = await transmit(
                client, self.cfg, self.event, self.endpoint, "http://receiver:8001/success", b"{}"
            )
        self.assertEqual(result.outcome, "permanent")

    async def test_bounded_wall_timeout_after_side_effect(self) -> None:
        self.receiver.delay = 5
        self.assertEqual(await self.send_event("slow"), ("transient", None))
        self.assertIn(self.event, self.receiver.seen)

    async def test_repaired_destination(self) -> None:
        self.assertEqual(await self.send_event("repaired"), ("permanent", 410))
        self.assertEqual(await self.send_event("repaired"), ("success", 200))
        self.assertEqual(self.receiver.seen, {self.event})

    async def test_connection_error(self) -> None:
        async def unavailable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("unavailable", request=request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
            result = await transmit(
                client, self.cfg, self.event, self.endpoint, "http://receiver:8001/success", b"{}"
            )
        self.assertEqual((result.outcome, result.status), ("transient", None))

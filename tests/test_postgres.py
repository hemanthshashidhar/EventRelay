"""Every test owns a freshly migrated schema in TEST_DATABASE_URL."""

import asyncio
import os
import secrets
import subprocess
import unittest
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from eventrelay.api import app
from eventrelay.config import settings
from eventrelay.db import engine
from eventrelay.policy import verifier
from eventrelay.queue import claim, finish
from eventrelay.receiver import Receiver
from eventrelay.transport import transmit

pytestmark = pytest.mark.postgres


class DatabaseContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        base = os.environ["TEST_DATABASE_URL"]
        schema = "test_" + uuid4().hex
        admin = create_engine(base)
        with admin.begin() as db:
            db.execute(text(f"CREATE SCHEMA {schema}"))

        def cleanup() -> None:
            with admin.begin() as db:
                db.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            admin.dispose()

        self.addCleanup(cleanup)
        from unittest.mock import patch

        url = make_url(base).update_query_dict({"options": f"-csearch_path={schema}"})
        patched = patch.dict(
            os.environ,
            {
                "DATABASE_URL": url.render_as_string(hide_password=False),
                "SIGNING_MASTER": secrets.token_hex(32),
                "DESTINATIONS": "http://receiver:8001/success",
                "DEMO_MODE": "1",
                "MAX_ATTEMPTS": "2",
            },
        )
        patched.start()
        self.addCleanup(patched.stop)
        await asyncio.to_thread(subprocess.run, ["alembic", "upgrade", "head"], check=True)
        settings.cache_clear()
        engine.cache_clear()
        self.addAsyncCleanup(engine().dispose)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://api"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.keys = [secrets.token_hex(32) for _ in range(2)]
        async with engine().begin() as db:
            for key in self.keys:
                tenant = uuid4()
                await db.execute(text("INSERT INTO tenants(id) VALUES(:id)"), {"id": tenant})
                await db.execute(
                    text("INSERT INTO credentials(verifier,tenant_id) VALUES(:v,:t)"),
                    {"v": verifier(key), "t": tenant},
                )
        self.auth = {"Authorization": "Bearer " + self.keys[0]}
        self.other = {"Authorization": "Bearer " + self.keys[1]}
        register = await self.client.post(
            "/endpoints", headers=self.auth, json={"url": "http://receiver:8001/success"}
        )
        self.assertEqual(register.status_code, 201)
        self.ep = register.json()["id"]
        self.payload = {"endpoint_id": self.ep, "type": "build.done", "data": {"a": 1, "b": 2}}

    async def submit(self, key: str = "key") -> httpx.Response:
        return await self.client.post(
            "/events", headers={**self.auth, "Idempotency-Key": key}, json=self.payload
        )

    async def new_event(self) -> str:
        response = await self.submit(uuid4().hex)
        self.assertEqual(response.status_code, 202)
        return str(response.json()["id"])

    async def test_validation_and_isolation(self) -> None:
        self.assertEqual((await self.client.get("/endpoints")).status_code, 401)
        self.assertEqual(
            (
                await self.client.get("/endpoints", headers={"Authorization": "Bearer " + "x" * 64})
            ).status_code,
            401,
        )
        for change in ({"extra": True}, {"data": []}, {"type": ""}, {"endpoint_id": "bad"}):
            response = await self.client.post(
                "/events", headers=self.auth, json={**self.payload, **change}
            )
            self.assertEqual(response.status_code, 422)
        oversized = await self.client.post("/events", headers=self.auth, content=b"x" * 65537)
        self.assertEqual(oversized.status_code, 413)
        event = await self.new_event()
        for path in (f"/endpoints/{self.ep}", f"/events/{event}", f"/events/{event}/attempts"):
            self.assertEqual((await self.client.get(path, headers=self.other)).status_code, 404)
        self.assertEqual((await self.client.get("/endpoints", headers=self.other)).json(), [])
        self.assertEqual(
            (await self.client.post(f"/events/{event}/replay", headers=self.other)).status_code, 404
        )
        self.assertEqual(
            (await self.client.post("/events", headers=self.other, json=self.payload)).status_code,
            404,
        )

    async def test_colliding_submissions(self) -> None:
        results = await asyncio.gather(*(self.submit() for _ in range(12)))
        self.assertEqual(sorted(r.status_code for r in results), [200] * 11 + [202])
        self.assertEqual(len({r.json()["id"] for r in results}), 1)
        self.payload["data"] = {"b": 2, "a": 1}
        self.assertEqual((await self.submit()).status_code, 200)
        self.payload["data"] = {"a": 2}
        self.assertEqual((await self.submit()).status_code, 409)
        async with engine().connect() as db:
            self.assertEqual((await db.execute(text("SELECT count(*) FROM jobs"))).scalar_one(), 1)
            self.assertEqual(
                (await db.execute(text("SELECT count(*) FROM events"))).scalar_one(), 1
            )

    async def test_job_failure_rolls_back_event(self) -> None:
        async with engine().begin() as db:
            await db.execute(text("ALTER TABLE jobs ADD CHECK(budget=99)"))
        self.assertEqual((await self.submit()).status_code, 503)
        async with engine().connect() as db:
            self.assertEqual(
                (await db.execute(text("SELECT count(*) FROM events"))).scalar_one(), 0
            )

    async def test_claims_skip_locked_rows(self) -> None:
        first, second = await self.new_event(), await self.new_event()
        async with engine().begin() as db:
            await db.execute(
                text("SELECT * FROM jobs WHERE event_id=:id FOR UPDATE"), {"id": first}
            )
            active = await asyncio.wait_for(claim(), 2)
            assert active is not None
            self.assertEqual(str(active.event), second)
        others = await asyncio.gather(*(claim() for _ in range(6)))
        self.assertEqual([str(j.event) for j in others if j], [first])

    async def test_recovery_and_fencing(self) -> None:
        event = await self.new_event()
        old = await claim()
        assert old is not None
        async with engine().begin() as db:
            await db.execute(text("UPDATE jobs SET lease_until=now()-interval '1 second'"))
        self.assertIsNone(await finish(old, "success", 200, 0))
        new = await claim()
        assert new is not None
        self.assertNotEqual(new.token, old.token)
        self.assertIsNone(await finish(old, "permanent", 410, 0))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=Receiver(settings().master))
        ) as client:
            result = await transmit(client, settings(), new.event, new.endpoint, new.url, new.body)
        self.assertEqual(await finish(new, result.outcome, result.status, 0), "delivered")
        history = (await self.client.get(f"/events/{event}/attempts", headers=self.auth)).json()
        self.assertEqual([a["outcome"] for a in history], ["abandoned", "success"])
        metrics = (await self.client.get("/metrics")).text
        self.assertIn("eventrelay_deliveries_successful_total 1", metrics)
        self.assertIn('eventrelay_http_responses_total{class="2xx"} 1', metrics)
        self.assertEqual(
            (await self.client.get(f"/events/{event}", headers=self.auth)).json()["payload"][
                "data"
            ],
            self.payload["data"],
        )

    async def test_exhaustion_and_replay(self) -> None:
        event = await self.new_event()
        first = await claim()
        assert first is not None
        self.assertEqual(await finish(first, "transient", 503, 30), "pending")
        self.assertIsNone(await claim())
        async with engine().begin() as db:
            await db.execute(text("UPDATE jobs SET due_at=now()"))
        last = await claim()
        assert last is not None
        self.assertEqual(await finish(last, "transient", 503, 0), "dead")
        self.assertIsNone(await claim())
        path = f"/events/{event}/replay"
        results = await asyncio.gather(
            *(self.client.post(path, headers=self.auth) for _ in range(2))
        )
        self.assertEqual(sorted(r.status_code for r in results), [202, 409])
        replayed = await claim()
        assert replayed is not None
        self.assertEqual(replayed.event, last.event)
        self.assertEqual(replayed.number, 1)
        self.assertEqual(await finish(replayed, "permanent", 410, 0), "dead")
        history = (await self.client.get(f"/events/{event}/attempts", headers=self.auth)).json()
        self.assertEqual(
            [(a["generation"], a["number"]) for a in history], [(0, 1), (0, 2), (1, 1)]
        )

    async def test_last_abandoned_claim_goes_dead(self) -> None:
        event = await self.new_event()
        for _ in range(2):
            self.assertIsNotNone(await claim())
            async with engine().begin() as db:
                await db.execute(text("UPDATE jobs SET lease_until=now()-interval '1 second'"))
        self.assertIsNone(await claim())
        response = await self.client.get(f"/events/{event}", headers=self.auth)
        self.assertEqual(response.json()["state"], "dead")

    async def test_same_key_in_different_tenants(self) -> None:
        first = await self.submit()
        self.assertEqual(first.status_code, 202)
        registered = await self.client.post(
            "/endpoints", headers=self.other, json={"url": "http://receiver:8001/success"}
        )
        self.assertEqual(registered.status_code, 201)
        second = await self.client.post(
            "/events",
            json={**self.payload, "endpoint_id": registered.json()["id"]},
            headers={**self.other, "Idempotency-Key": "key"},
        )
        self.assertEqual(second.status_code, 202)
        self.assertNotEqual(first.json()["id"], second.json()["id"])

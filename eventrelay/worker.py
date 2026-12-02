import asyncio
import signal
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import httpx
from sqlalchemy.exc import SQLAlchemyError

from eventrelay.config import settings
from eventrelay.db import engine
from eventrelay.log import record
from eventrelay.policy import retry_delay
from eventrelay.queue import claim, finish
from eventrelay.transport import transmit


async def slot(client: httpx.AsyncClient, stopping: asyncio.Event) -> None:
    last_heartbeat = float("-inf")
    while not stopping.is_set():
        try:
            job = await claim()
            if monotonic() - last_heartbeat >= 2:
                Path("/tmp/eventrelay-worker.heartbeat").touch()
                last_heartbeat = monotonic()
            if job:
                result = await transmit(
                    client, settings(), job.event, job.endpoint, job.url, job.body
                )
                delay = 0.0
                if result.outcome == "transient":
                    delay = retry_delay(job.number, result.retry_after, datetime.now(UTC))
                state = await finish(job, result.outcome, result.status, delay)
                record(
                    "completion",
                    event=job.event,
                    number=job.number,
                    state=state or "stale",
                    status=result.status,
                )
                continue
        except SQLAlchemyError as exc:
            record("database_error", kind=type(exc).__name__)
        try:
            await asyncio.wait_for(stopping.wait(), 0.25)
        except TimeoutError:
            pass


async def main() -> None:
    stopping = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
    try:
        async with httpx.AsyncClient(trust_env=False) as client, asyncio.TaskGroup() as tasks:
            for _ in range(settings().concurrency):
                tasks.create_task(slot(client, stopping))
    finally:
        await engine().dispose()


if __name__ == "__main__":
    asyncio.run(main())

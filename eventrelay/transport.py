import asyncio
import time
from dataclasses import dataclass
from uuid import UUID

import httpx

from eventrelay.config import Settings
from eventrelay.policy import approved, classify, endpoint_key, signature


@dataclass(frozen=True)
class Result:
    outcome: str
    status: int | None = None
    retry_after: str = ""


async def transmit(
    client: httpx.AsyncClient, cfg: Settings, event: UUID, endpoint: UUID, url: str, body: bytes
) -> Result:
    if not approved(url, cfg.allowlist, cfg.demo):
        return Result("permanent")
    stamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "Cookie": "",
        "Webhook-Id": str(event),
        "Webhook-Endpoint": str(endpoint),
        "Webhook-Timestamp": stamp,
        "Webhook-Signature": signature(endpoint_key(cfg.master, endpoint), event, stamp, body),
    }
    try:
        async with asyncio.timeout(cfg.timeout):
            async with client.stream(
                "POST",
                url,
                content=body,
                headers=headers,
                follow_redirects=False,
                timeout=httpx.Timeout(cfg.timeout, connect=cfg.connect),
            ) as response:
                return Result(
                    classify(response.status_code),
                    response.status_code,
                    response.headers.get("retry-after", ""),
                )
    except (httpx.TransportError, TimeoutError):
        return Result("transient")

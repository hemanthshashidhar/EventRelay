from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from eventrelay.config import settings


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


async def submit(
    db: AsyncConnection, tenant: UUID, endpoint: UUID, key: str | None, body: bytes
) -> tuple[UUID, bool]:
    result = await db.execute(
        text("SELECT id FROM endpoints WHERE tenant_id=:t AND id=:ep"),
        {"t": tenant, "ep": endpoint},
    )
    if result.scalar_one_or_none() is None:
        raise Missing
    event = uuid4()
    result = await db.execute(
        text("""INSERT INTO events(id,tenant_id,endpoint_id,idem_key,body)
                VALUES(:id,:t,:ep,:k,:b) ON CONFLICT(tenant_id,idem_key) DO NOTHING RETURNING id"""),
        {"id": event, "t": tenant, "ep": endpoint, "k": key, "b": body},
    )
    if result.scalar_one_or_none() is not None:
        await db.execute(
            text("INSERT INTO jobs(event_id,budget) VALUES(:id,:budget)"),
            {"id": event, "budget": settings().attempts},
        )
        return event, True
    row = (
        await db.execute(
            text("SELECT id,endpoint_id,body FROM events WHERE tenant_id=:t AND idem_key=:k"),
            {"t": tenant, "k": key},
        )
    ).one()
    if row.endpoint_id != endpoint or bytes(row.body) != body:
        raise Conflict
    return row.id, False


async def detail(db: AsyncConnection, tenant: UUID, event: UUID) -> dict[str, Any]:
    row = (
        (
            await db.execute(
                text("""SELECT e.id,e.endpoint_id,e.created_at,e.body,j.state,j.number,j.budget,
                    j.generation,j.due_at,j.lease_until FROM events e JOIN jobs j ON j.event_id=e.id
                    WHERE e.id=:id AND e.tenant_id=:t"""),
                {"id": event, "t": tenant},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise Missing
    return dict(row)

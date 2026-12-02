from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from eventrelay.config import settings
from eventrelay.db import engine


@dataclass(frozen=True)
class Claim:
    event: UUID
    endpoint: UUID
    url: str
    body: bytes
    token: UUID
    number: int


async def claim() -> Claim | None:
    async with engine().begin() as db:
        row = (
            (
                await db.execute(
                    text("""SELECT j.*,e.body,e.endpoint_id,p.url FROM jobs j
                        JOIN events e ON e.id=j.event_id JOIN endpoints p ON p.id=e.endpoint_id
                        WHERE (j.state='pending' AND j.due_at<=statement_timestamp())
                        OR (j.state='leased' AND j.lease_until<=statement_timestamp())
                        ORDER BY coalesce(j.lease_until,j.due_at),j.event_id LIMIT 1
                        FOR UPDATE OF j SKIP LOCKED""")
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        args: dict[str, Any] = {
            "event_id": row["event_id"],
            "generation": row["generation"],
            "number": row["number"],
        }
        if row["state"] == "leased":
            await db.execute(
                text("""UPDATE attempts SET outcome='abandoned',ended_at=clock_timestamp()
                        WHERE event_id=:event_id AND generation=:generation AND number=:number"""),
                args,
            )
            if row["number"] >= row["budget"]:
                await db.execute(
                    text(
                        "UPDATE jobs SET state='dead',token=NULL,lease_until=NULL WHERE event_id=:event_id"
                    ),
                    args,
                )
                return None
        args.update(token=uuid4(), number=row["number"] + 1, lease=settings().lease)
        await db.execute(
            text("""UPDATE jobs SET state='leased',token=:token,number=:number,
                    lease_until=clock_timestamp()+make_interval(secs => :lease)
                    WHERE event_id=:event_id"""),
            args,
        )
        await db.execute(
            text(
                "INSERT INTO attempts(event_id,generation,number) VALUES(:event_id,:generation,:number)"
            ),
            args,
        )
        return Claim(
            row["event_id"],
            row["endpoint_id"],
            row["url"],
            bytes(row["body"]),
            args["token"],
            args["number"],
        )


async def finish(job: Claim, outcome: str, status: int | None, delay: float) -> str | None:
    async with engine().begin() as db:
        row = (
            await db.execute(
                text("""UPDATE jobs SET state=CASE WHEN :outcome='success' THEN 'delivered'
                        WHEN :outcome='permanent' OR number>=budget THEN 'dead' ELSE 'pending' END,
                        due_at=clock_timestamp()+make_interval(secs => :delay),token=NULL,
                        lease_until=NULL WHERE event_id=:id AND state='leased' AND token=:token
                        AND lease_until>clock_timestamp() RETURNING state,generation,number"""),
                {"outcome": outcome, "id": job.event, "token": job.token, "delay": delay},
            )
        ).one_or_none()
        if row is None:
            return None
        await db.execute(
            text("""UPDATE attempts SET outcome=:outcome,status=:status,ended_at=clock_timestamp()
                    WHERE event_id=:id AND generation=:gen AND number=:num"""),
            {
                "outcome": outcome,
                "status": status,
                "id": job.event,
                "gen": row.generation,
                "num": row.number,
            },
        )
        return str(row.state)

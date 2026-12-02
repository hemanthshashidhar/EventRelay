from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


# Derived from durable history so API scrapes include all worker processes.
async def render(db: AsyncConnection) -> str:
    lines: list[str] = []
    for name, query in {
        "events_accepted_total": "SELECT count(*) FROM events",
        "delivery_attempts_total": "SELECT count(*) FROM attempts",
        "deliveries_successful_total": "SELECT count(*) FROM attempts WHERE outcome='success'",
        "deliveries_failed_total": """SELECT count(*) FROM attempts a JOIN jobs j USING(event_id)
          WHERE a.outcome='permanent' OR (a.number=j.budget AND a.outcome IN ('abandoned','transient'))""",
        "retries_total": "SELECT count(*) FROM attempts WHERE number>1",
        "delivery_latency_seconds_sum": """SELECT coalesce(sum(extract(epoch FROM a.ended_at-e.created_at)),0)
          FROM attempts a JOIN events e ON e.id=a.event_id WHERE a.outcome='success'""",
        "delivery_latency_seconds_count": "SELECT count(*) FROM attempts WHERE outcome='success'",
    }.items():
        value = (await db.execute(text(query))).scalar_one()
        lines.append(f"eventrelay_{name} {value}")
    for state, count in await db.execute(text("SELECT state,count(*) FROM jobs GROUP BY state")):
        lines.append(f'eventrelay_jobs{{state="{state}"}} {count}')
    for code, count in await db.execute(
        text("""SELECT coalesce((status/100)::text || 'xx','none'),count(*) FROM attempts
                WHERE outcome<>'inflight' GROUP BY 1""")
    ):
        lines.append(f'eventrelay_http_responses_total{{class="{code}"}} {count}')
    return "\n".join(lines) + "\n"

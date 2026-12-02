import asyncio
import os
import secrets
from uuid import uuid4

from sqlalchemy import text

from eventrelay.db import engine
from eventrelay.policy import verifier


async def main() -> None:
    key = os.getenv("BOOTSTRAP_KEY") or secrets.token_urlsafe(32)
    if len(key) < 40:
        raise ValueError("Use a cryptographically generated key of at least 40 characters")
    digest = verifier(key)
    async with engine().begin() as db:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:v,0))"), {"v": digest}
        )
        if not (
            await db.execute(text("SELECT 1 FROM credentials WHERE verifier=:v"), {"v": digest})
        ).first():
            tenant = uuid4()
            await db.execute(text("INSERT INTO tenants(id) VALUES(:id)"), {"id": tenant})
            await db.execute(
                text("INSERT INTO credentials VALUES(:v,:id,DEFAULT)"), {"id": tenant, "v": digest}
            )
    await engine().dispose()
    if "BOOTSTRAP_KEY" not in os.environ:
        print(key)


if __name__ == "__main__":
    asyncio.run(main())

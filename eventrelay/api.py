import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from eventrelay import store
from eventrelay.config import settings
from eventrelay.db import engine
from eventrelay.http import RequestBoundary
from eventrelay.log import record
from eventrelay.metrics import render
from eventrelay.policy import approved, encode, endpoint_key, verifier


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await engine().dispose()


app = FastAPI(title="EventRelay", version="0.1.0", lifespan=lifespan)
app.add_middleware(RequestBoundary)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"error": "invalid_request"}, status_code=422)


@app.exception_handler(store.Missing)
async def missing(request: Request, exc: store.Missing) -> JSONResponse:
    return JSONResponse({"error": "not_found"}, status_code=404)


@app.exception_handler(store.Conflict)
async def conflict(request: Request, exc: store.Conflict) -> JSONResponse:
    return JSONResponse({"error": "conflict"}, status_code=409)


@app.exception_handler(SQLAlchemyError)
async def unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    record("database_error", request_id=request.state.request_id, kind=type(exc).__name__)
    return JSONResponse({"error": "database_unavailable"}, status_code=503)


async def authenticate(authorization: Annotated[str | None, Header()] = None) -> UUID:
    scheme, _, key = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and 40 <= len(key) <= 256:
        async with engine().connect() as db:
            result = await db.execute(
                text("SELECT tenant_id FROM credentials WHERE verifier=:v"),
                {"v": verifier(key)},
            )
            tenant = result.scalar_one_or_none()
            if isinstance(tenant, UUID):
                return tenant
    raise HTTPException(401, "invalid_credentials", headers={"WWW-Authenticate": "Bearer"})


Tenant = Annotated[UUID, Depends(authenticate)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1000000)]


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048, strict=True)


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    endpoint_id: UUID
    type: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")
    data: dict[str, JsonValue]


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "alive"}


@app.get("/ready")
async def ready() -> dict[str, str]:
    async with engine().connect() as db:
        await db.execute(text("SELECT event_id FROM jobs LIMIT 0"))
    return {"status": "ready"}


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> PlainTextResponse:
    async with engine().connect() as db:
        return PlainTextResponse(await render(db), media_type="text/plain; version=0.0.4")


@app.post("/endpoints", status_code=201)
async def register(data: Destination, tenant: Tenant, response: Response) -> dict[str, Any]:
    cfg = settings()
    if not approved(data.url, cfg.allowlist, cfg.demo):
        raise HTTPException(422, "destination_denied")
    endpoint = uuid4()
    async with engine().begin() as db:
        await db.execute(
            text("INSERT INTO endpoints(id,tenant_id,url) VALUES(:id,:t,:url)"),
            {"id": endpoint, "t": tenant, "url": data.url},
        )
    response.headers["Cache-Control"] = "no-store"
    return {
        "id": endpoint,
        "url": data.url,
        "signing_key_hex": endpoint_key(cfg.master, endpoint).hex(),
    }


@app.get("/endpoints")
async def endpoints(tenant: Tenant, limit: Limit = 25, offset: Offset = 0) -> list[dict[str, Any]]:
    async with engine().connect() as db:
        rows = await db.execute(
            text(
                "SELECT id,url,created_at FROM endpoints WHERE tenant_id=:t "
                "ORDER BY id LIMIT :l OFFSET :o"
            ),
            {"t": tenant, "l": limit, "o": offset},
        )
        return [dict(row) for row in rows.mappings()]


@app.get("/endpoints/{endpoint}")
async def destination(endpoint: UUID, tenant: Tenant) -> dict[str, Any]:
    async with engine().connect() as db:
        result = await db.execute(
            text("SELECT id,url,created_at FROM endpoints WHERE tenant_id=:t AND id=:id"),
            {"t": tenant, "id": endpoint},
        )
        row = result.mappings().one_or_none()
        if row is None:
            raise store.Missing
        return dict(row)


@app.post("/events", status_code=202)
async def ingest(
    data: Event,
    tenant: Tenant,
    response: Response,
    request: Request,
    idempotency_key: Annotated[str | None, Header(pattern=r"^[A-Za-z0-9._~-]{1,128}$")] = None,
) -> dict[str, UUID]:
    try:
        body = encode({"type": data.type, "data": data.data})
    except ValueError:
        raise HTTPException(422, "invalid_event") from None
    async with engine().begin() as db:
        event, created = await store.submit(db, tenant, data.endpoint_id, idempotency_key, body)
    response.status_code = 202 if created else 200
    response.headers["Location"] = f"/events/{event}"
    record("ingest", request_id=request.state.request_id, event=event, created=created)
    return {"id": event}


@app.get("/events/{event}")
async def inspect(event: UUID, tenant: Tenant) -> dict[str, Any]:
    async with engine().connect() as db:
        row = await store.detail(db, tenant, event)
    row["payload"] = json.loads(row.pop("body"))
    return row


@app.get("/events/{event}/attempts")
async def attempts(
    event: UUID, tenant: Tenant, limit: Limit = 25, offset: Offset = 0
) -> list[dict[str, Any]]:
    async with engine().connect() as db:
        await store.detail(db, tenant, event)
        rows = await db.execute(
            text("""SELECT generation,number,started_at,ended_at,outcome,status FROM attempts
                    WHERE event_id=:id ORDER BY generation,number LIMIT :l OFFSET :o"""),
            {"id": event, "l": limit, "o": offset},
        )
        return [dict(row) for row in rows.mappings()]


@app.post("/events/{event}/replay", status_code=202)
async def replay(event: UUID, tenant: Tenant) -> dict[str, UUID]:
    async with engine().begin() as db:
        await store.detail(db, tenant, event)
        result = await db.execute(
            text("""UPDATE jobs SET generation=generation+1,number=0,state='pending',
                    due_at=clock_timestamp() WHERE event_id=:id AND state='dead'
                    RETURNING event_id"""),
            {"id": event},
        )
        if result.scalar_one_or_none() is None:
            raise store.Conflict
    return {"id": event}

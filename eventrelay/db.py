from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from eventrelay.config import settings


@lru_cache
def engine() -> AsyncEngine:
    return create_async_engine(
        settings().database,
        pool_pre_ping=True,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
    )

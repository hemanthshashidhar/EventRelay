import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    database: str
    master: bytes
    allowlist: frozenset[str]
    demo: bool
    concurrency: int
    attempts: int
    lease: int
    timeout: int
    connect: int


@lru_cache
def settings() -> Settings:
    master = bytes.fromhex(os.environ["SIGNING_MASTER"])
    if len(master) != 32:
        raise ValueError("SIGNING_MASTER requires 32 hex-encoded bytes")
    cfg = Settings(
        os.environ["DATABASE_URL"],
        master,
        frozenset(filter(None, os.getenv("DESTINATIONS", "").split(","))),
        os.getenv("DEMO_MODE") == "1",
        int(os.getenv("CONCURRENCY", "4")),
        int(os.getenv("MAX_ATTEMPTS", "5")),
        int(os.getenv("LEASE_SECONDS", "20")),
        int(os.getenv("REQUEST_TIMEOUT", "8")),
        int(os.getenv("CONNECT_TIMEOUT", "3")),
    )
    if not (1 <= cfg.concurrency <= 64 and 1 <= cfg.attempts <= 100):
        raise ValueError("Invalid concurrency or attempt budget")
    if not 0 < cfg.connect <= cfg.timeout < cfg.lease:
        raise ValueError("Require 0 < connect <= request timeout < lease")
    return cfg

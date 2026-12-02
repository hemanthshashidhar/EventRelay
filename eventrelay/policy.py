import hashlib
import hmac
import ipaddress
import json
import random
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from uuid import UUID

SCENARIOS = ("success", "temporary", "permanent", "slow", "unavailable", "repaired")
BODY_LIMIT = 65536


def approved(url: str, allowed: frozenset[str], demo: bool) -> bool:
    if url not in allowed or not re.fullmatch(r"[A-Za-z0-9:/._~-]+", url):
        return False
    if demo and url in {f"http://receiver:8001/{name}" for name in SCENARIOS}:
        return True
    try:
        parts = urlsplit(url)
        ip = ipaddress.IPv4Address(parts.hostname or "")
        return (
            parts.scheme == "https"
            and ip.is_global
            and not ip.is_multicast
            and parts.port in (None, 443)
        )
    except ValueError:
        return False


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def endpoint_key(master: bytes, endpoint: UUID) -> bytes:
    return hmac.digest(master, b"endpoint-v1:" + endpoint.bytes, "sha256")


def verifier(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def signature(key: bytes, event: UUID, timestamp: str, body: bytes) -> str:
    return hmac.new(key, f"{event}.{timestamp}.".encode() + body, "sha256").hexdigest()


def verified(key: bytes, event: UUID, timestamp: str, body: bytes, mac: str, now: int) -> bool:
    return bool(
        re.fullmatch(r"[0-9]{1,12}", timestamp)
        and abs(now - int(timestamp)) <= 300
        and re.fullmatch(r"[0-9a-f]{64}", mac)
        and hmac.compare_digest(signature(key, event, timestamp, body), mac)
    )


def classify(status: int) -> str:
    if 200 <= status < 300:
        return "success"
    if status in (408, 429) or 500 <= status <= 599:
        return "transient"
    return "permanent"


def retry_delay(attempt: int, header: str, now: datetime, fraction: float | None = None) -> float:
    cap = min(60, 2 ** min(6, attempt))
    jitter = cap * (1 + (random.random() if fraction is None else fraction)) / 2
    hint = 0.0
    if re.fullmatch(r"[0-9]+", header):
        hint = float(int((header.lstrip("0") or "0")[:9]))
    elif header:
        try:
            date = parsedate_to_datetime(header)
            if date.tzinfo is not None:
                hint = (date.astimezone(UTC) - now).total_seconds()
        except (ValueError, OverflowError, TypeError):
            hint = 0.0
    return max(jitter, min(hint, 120))

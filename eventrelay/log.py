import json
from datetime import UTC, datetime


def record(action: str, **fields: object) -> None:
    print(
        json.dumps(
            {"time": datetime.now(UTC).isoformat(), "action": action, **fields}, default=str
        ),
        flush=True,
    )

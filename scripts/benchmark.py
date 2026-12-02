"""Measure the local Compose stack. No third-party client dependencies."""

import argparse
import json
import math
import os
import platform
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

from demo import Client, config, recover


def percentiles(values: list[float]) -> dict[str, float]:
    values.sort()
    return {f"p{p}": values[math.ceil(len(values) * p / 100) - 1] for p in (50, 95)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=int, default=100)
    parser.add_argument("--clients", type=int, default=8)
    parser.add_argument(
        "--recover", action="store_true", help="also interrupt the local worker after the load run"
    )
    args = parser.parse_args()
    if min(args.events, args.clients) < 1:
        parser.error("events and clients must be positive")
    client = Client()
    endpoint = client.endpoint("success")

    def send(_: int) -> tuple[str, float]:
        started = time.perf_counter()
        code, event = client.submit(endpoint, uuid4().hex)
        assert code == 202
        return event, time.perf_counter() - started

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.clients) as pool:
        accepted = list(pool.map(send, range(args.events)))
        ingestion = time.perf_counter() - start
        events = list(pool.map(lambda pair: client.wait(pair[0]), accepted))
        histories = list(pool.map(lambda pair: client.history(pair[0]), accepted))
    successes = sum(e["state"] == "delivered" for e in events)
    ends = [datetime.fromisoformat(h[-1]["ended_at"]) for h in histories]
    starts = [datetime.fromisoformat(e["created_at"]) for e in events]
    duration = (max(ends) - min(starts)).total_seconds()
    latencies = [
        (end - started).total_seconds()
        for end, started, e in zip(ends, starts, events)
        if e["state"] == "delivered"
    ]
    cfg = config()
    report = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "host": platform.platform(),
        "cpu": platform.processor() or platform.machine(),
        "logical_cpus": os.cpu_count(),
        "memory_bytes": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"),
        "compose_images": subprocess.check_output(
            ["docker", "compose", "images", "--format", "json"], text=True
        ).strip(),
        "configuration": {
            k: cfg.get(k)
            for k in (
                "CONCURRENCY",
                "MAX_ATTEMPTS",
                "LEASE_SECONDS",
                "REQUEST_TIMEOUT",
                "CONNECT_TIMEOUT",
            )
        },
        "workload": "one destination, success, one build.done event and fresh key per request",
        "events": args.events,
        "client_concurrency": args.clients,
        "acceptance_window_seconds": ingestion,
        "accepted_per_second": len(events) / ingestion,
        "api_seconds": percentiles([a[1] for a in accepted]),
        "delivery_window_seconds": duration,
        "successful_deliveries_per_second": successes / duration,
        "end_to_end_seconds": percentiles(latencies) if latencies else None,
        "success_rate": successes / len(events),
        "failure_rate": 1 - successes / len(events),
        "elapsed_seconds_including_observation": time.perf_counter() - start,
        "worker_recovery": recover(client) if args.recover else None,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

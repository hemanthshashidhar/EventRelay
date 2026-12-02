"""Run against the local Compose project. Requires only Python's standard library."""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

BASE = "http://127.0.0.1:8000"


def config() -> dict[str, str]:
    values: dict[str, str] = {}
    if Path(".env").exists():
        values.update(
            line.split("=", 1)
            for line in Path(".env").read_text().splitlines()
            if "=" in line and not line.startswith("#")
        )
    values.update(os.environ)
    return values


class Client:
    def __init__(self) -> None:
        self.key = config()["BOOTSTRAP_KEY"]

    def call(self, method: str, path: str, body: object = None, key: str = "") -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        req = urllib.request.Request(
            BASE + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)

    def endpoint(self, scenario: str) -> str:
        return str(
            self.call("POST", "/endpoints", {"url": f"http://receiver:8001/{scenario}"})[1]["id"]
        )

    def submit(self, endpoint: str, key: str) -> tuple[int, str]:
        status, reply = self.call(
            "POST",
            "/events",
            {"endpoint_id": endpoint, "type": "build.done", "data": {"sample": True}},
            key,
        )
        return status, str(reply["id"])

    def wait(
        self, event: str, states: tuple[str, ...] = ("delivered", "dead"), timeout: float = 180
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _, detail = self.call("GET", f"/events/{event}")
            if detail["state"] in states:
                return dict(detail)
            time.sleep(0.15)
        raise TimeoutError(f"{event} did not reach {states}")

    def history(self, event: str) -> list[dict[str, Any]]:
        return list(self.call("GET", f"/events/{event}/attempts")[1])


def recover(client: Client) -> dict[str, Any]:
    _, event = client.submit(client.endpoint("slow"), uuid4().hex)
    client.wait(event, ("leased",))
    start = time.monotonic()
    subprocess.run(
        ["docker", "compose", "kill", "-s", "SIGKILL", "worker"], check=True, stdout=sys.stderr
    )
    subprocess.run(["docker", "compose", "start", "worker"], check=True, stdout=sys.stderr)
    state = client.wait(event)["state"]
    outcomes = [a["outcome"] for a in client.history(event)]
    assert state == "delivered" and outcomes == ["abandoned", "success"], outcomes
    return {
        "event": event,
        "from_kill_to_observed_delivery_seconds": time.monotonic() - start,
        "outcomes": outcomes,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--recover", action="store_true", help="kill and restart the local Compose worker"
    )
    args = parser.parse_args()
    client = Client()
    if args.recover:
        print(json.dumps(recover(client), indent=2))
        return
    for scenario in ("success", "temporary", "permanent", "unavailable", "repaired"):
        endpoint, key = client.endpoint(scenario), uuid4().hex
        accepted, event = client.submit(endpoint, key)
        assert accepted == 202 and client.submit(endpoint, key) == (200, event)
        state = client.wait(event)["state"]
        history = [a["outcome"] for a in client.history(event)]
        print(scenario, event, state, history, flush=True)
        if scenario == "success":
            assert state == "delivered" and history == ["success"]
        elif scenario == "temporary":
            assert state == "delivered" and history == ["transient", "transient", "success"]
        elif scenario in ("permanent", "repaired"):
            assert state == "dead" and history == ["permanent"]
            assert client.call("POST", f"/events/{event}/replay")[0] == 202
            replayed = client.wait(event)
            expected = "delivered" if scenario == "repaired" else "dead"
            assert replayed["state"] == expected and replayed["generation"] == 1
            assert len(client.history(event)) == 2
            print("replay", event, replayed["state"], flush=True)
        else:
            assert state == "dead" and history == ["transient"] * int(
                config().get("MAX_ATTEMPTS", "4")
            )


if __name__ == "__main__":
    main()

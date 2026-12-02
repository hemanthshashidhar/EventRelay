# EventRelay

EventRelay accepts application events and delivers signed webhooks through independently runnable Python workers. A client can disconnect immediately after acceptance. PostgreSQL retains the payload, delivery schedule and attempt history across API and worker restarts.

**Verification status** — Twelve local tests passed for the signed HTTP transport, demo receiver, body limit and retry policy. Ruff lint and formatting and mypy also passed with locally available versions. The PostgreSQL queue, full API, container build and Compose walkthrough await execution in an environment with the pinned dependencies and PostgreSQL. Benchmark results are unmeasured. See [verification](docs/PROGRESS.md).

```mermaid
flowchart LR
    Client -->|Bearer key and optional idempotency key| API[FastAPI]
    API -->|Commit event and job together| DB[(PostgreSQL)]
    DB -->|Claim due job and commit lease| Worker
    Worker -->|Signed HTTP POST| Receiver
    Receiver -->|HTTP status| Worker
    Worker -->|Fenced completion and attempt history| DB
    Operator -->|Inspect, replay, scrape metrics| API
```

## Run the local demonstration

Requirements are Docker Engine with the Compose v2 plugin supporting `--wait` and `run --build`, Make, Python 3.12+ and access to the public container and Python package registries. Run commands from this directory. First startup generates local secrets, builds the image, migrates the database and provisions a tenant. The API binds to loopback port 8000.

```sh
make up
make demo
make recovery
curl -fsS http://127.0.0.1:8000/metrics
make verify
make down
```

Use the default configuration for the scripted demonstration. Recovery interrupts the worker service in this Compose project. Run it on an idle local stack. PostgreSQL data and credentials persist between starts. Retain the generated private `.env` with the volume. The receiver keeps its demonstration counters in memory.

## API walkthrough

The API accepts bearer credentials. Registration returns the endpoint signing key once. The example extracts only the endpoint ID so the key stays out of terminal output.

```sh
set -a
. ./.env
set +a
api=http://127.0.0.1:8000
endpoint=$(curl -fsS -H "Authorization: Bearer $BOOTSTRAP_KEY" -H 'Content-Type: application/json' \
  -d '{"url":"http://receiver:8001/success"}' "$api/endpoints" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
key=$(python3 -c 'import uuid; print(uuid.uuid4())')
event=$(curl -fsS -H "Authorization: Bearer $BOOTSTRAP_KEY" -H "Idempotency-Key: $key" \
  -H 'Content-Type: application/json' -d "{\"endpoint_id\":\"$endpoint\",\"type\":\"build.done\",\"data\":{\"build\":42}}" \
  "$api/events" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsS -H "Authorization: Bearer $BOOTSTRAP_KEY" "$api/events/$event"
curl -fsS -H "Authorization: Bearer $BOOTSTRAP_KEY" "$api/events/$event/attempts"
```

| Method and route | Result |
| --- | --- |
| POST /endpoints | 201 and signing material for one allowlisted destination |
| GET /endpoints, GET /endpoints/{id} | Tenant-scoped list or detail |
| POST /events | 202 after commit, 200 for an equivalent repeat, 409 for conflicting reuse |
| GET /events/{id} | Payload, state, due time, lease expiry, generation and attempt budget |
| GET /events/{id}/attempts | Ordered history including abandoned attempts |
| POST /events/{id}/replay | 202 for a dead job, 409 for an ineligible state |
| GET /health, /ready | Process liveness and database schema availability |
| GET /metrics | Aggregate Prometheus text exposition |
| GET /docs | Interactive OpenAPI reference |

Lists accept `limit` (1–100, default 25) and `offset` (0–1,000,000). Errors have an `error` field. Missing or invalid credentials yield 401, inaccessible objects 404, oversized requests 413 and invalid input 422. Application responses carry a server-generated `X-Request-Id`. Clients can retry an ambiguous submission with the same key.

## Storage and guarantees

The six tables are `tenants`, `credentials`, `endpoints`, `events`, `jobs` and `attempts`. Each event targets one endpoint. An optional key is unique per tenant. Equivalence includes endpoint, event type and recursively sorted JSON data. Array order and distinctions such as 1 versus 1.0 matter. Keys live as long as their events. A foreign key prevents a tenant's event from referring to another tenant's endpoint.

At-least-once processing assumes durable PostgreSQL commits, available workers, eventual connectivity and a sufficient attempt budget. A 202 commits work, while a 2xx from the destination records delivery. A worker may die after the receiver applies a side effect and before recording success. Reclaim can then send the same stable `Webhook-Id`. A real receiver should commit that ID and its side effect together. Repeated crashes before sending can exhaust the budget with zero receiver observations. Delivery order across events is unspecified.

Workers use short transactions, `FOR UPDATE SKIP LOCKED`, database-clock leases and unique claim tokens. They apply bounded concurrency and sign the bytes stored at ingestion. Connection failures, timeouts, 408, 429 and 5xx retry with jitter. Other non-2xx responses immediately dead-letter. Replay retains history and starts a fresh attempt budget. See [architecture](docs/ARCHITECTURE.md) and [design decisions](docs/DECISIONS.md).

## Security and operations

The default application policy denies every destination. Compose explicitly enables a named receiver and exact demo URLs. Outside demo mode, destinations must match an exact configured HTTPS URL at a globally routable IPv4 literal on port 443. The certificate must validate for that IP. HTTPX disables environment proxy discovery and redirects. API credentials are random, stored as SHA-256 verifiers. Endpoint signing keys derive from a secret master. Signed timestamps allow a five-minute tolerance. Worker logs correlate with API logs by event ID. Payloads, keys, URLs and response bodies are excluded from application log fields. Restrict metrics and diagnostic endpoints to the operating network. See the [threat model](docs/THREAT_MODEL.md).

## Development and verification

Python 3.12, FastAPI, Pydantic, SQLAlchemy Core with async psycopg, Alembic, HTTPX and PostgreSQL 17 power the service. Runtime and development dependency files carry exact pins for Linux/Python 3.12. The Docker targets separate runtime and test tooling. GitHub Actions installs dependencies, runs Ruff, mypy, Pytest with coverage, starts the stack and exercises the demo and recovery scripts. Remote CI has not run.

```sh
make setup                # generate .env if absent
make migrate              # apply schema revisions
make verify               # containerized quality and PostgreSQL checks
# Or use an existing disposable PostgreSQL database on the host:
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
export TEST_DATABASE_URL='postgresql+psycopg://localhost/eventrelay_test'
make check test
```

The host test user needs permission to create schemas. Each database test migrates a fresh random schema and drops only that schema. See [interview walkthrough](docs/DEMO.md) and [engineering questions](docs/INTERVIEW_GUIDE.md).

## Benchmarks

With the default stack running, execute the following on an idle machine.

```sh
python3 scripts/benchmark.py --events 100 --clients 8 --recover > benchmark-result.json
```

The harness submits fresh keys against a success destination, records client-side acceptance duration and computes successful end-to-end latency from database creation and completion timestamps. The report includes nearest-rank P50/P95, ingestion throughput, successful delivery throughput, terminal outcome rates, host and Compose image information, worker configuration and observation duration. Delivery throughput spans the earliest accepted event timestamp to the latest terminal attempt. The optional recovery observation times a worker kill, restart, lease expiry and confirmed delivery. Client or status-query failures abort the run. Queue polling adds load, and the client shares the host with all services. Compare repeated runs with identical settings. No throughput or capacity claim has been measured here.

## Boundaries and future work

The single database simplifies atomic acceptance and operator recovery. Polling, metrics aggregation across retained history and offset pagination will cost more as the dataset grows. The demo has no production ingress, tenant quotas, secret rotation, history retention, persistent receiver deduplication or cross-region failover. First validate the stack and measure query plans under load. Next add retention, role-separated credentials, key rotation and tenant fairness. A dashboard or Redis can follow a demonstrated need.

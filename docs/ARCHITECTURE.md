# Runtime and persistence

The API and worker share one deployable Python package and one PostgreSQL schema. Each process has its own SQLAlchemy connection pool. One worker starts CONCURRENCY asynchronous slots. A slot claims exactly one job, commits, sends via a shared HTTPX connection pool and finalizes before claiming another. This prevents prefetched jobs from expiring while waiting for a free slot. SIGTERM stops new polling and allows in-flight requests to finish within a wall-clock timeout. A heartbeat records recent successful queue access for the Compose health probe.

## Transactions

1. The provisioner generates a high-entropy bearer credential or accepts the operator's generated bootstrap key. An advisory transaction lock serializes provisioning for the same verifier. Tenant and credential commit together.
2. Authentication resolves the verifier to a tenant. Every public resource lookup uses that tenant or a previously checked event. Endpoint creation returns the derived signing key exactly at registration.
3. Submission serializes the envelope to compact UTF-8-compatible JSON bytes. The API uses PostgreSQL's default READ COMMITTED isolation. INSERT ON CONFLICT arbitrates competing keys. The winner inserts one job before commit. A losing transaction issues a new SELECT with a fresh statement snapshot and compares the committed endpoint and body. No pre-insert existence check can race the unique constraint.
4. Claim locks one due or expired job, skipping jobs already locked. Reclamation marks the earlier attempt abandoned. Claim increments the attempt number, installs a random token and deadline, and inserts an inflight attempt. The worker receives the immutable body after the transaction exits.
5. Finalization checks event, token, leased state and database-clock expiry in one UPDATE. An empty RETURNING result means the worker lost ownership. The attempt update and job transition commit together. A stale HTTP request may still reach the receiver.
6. Replay updates only a dead job. It increments generation and resets number to zero in the same row. Old attempts remain queryable. A concurrent replay that sees the job pending receives 409.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> leased: due and claimed
    leased --> pending: transient failure with budget
    leased --> leased: expired and reclaimed with budget
    leased --> delivered: 2xx
    leased --> dead: permanent failure or exhausted budget
    dead --> pending: replay
```

## Tables and indexes

| Table | Identity and relationships | Access pattern |
| --- | --- | --- |
| tenants | UUID | Tenant ownership |
| credentials | SHA-256 verifier, tenant FK | Indexed bearer lookup |
| endpoints | UUID, unique (tenant_id, id) | Tenant listing and ownership FK |
| events | UUID, (tenant_id, endpoint_id) FK and unique (tenant_id, idem_key) | Durable envelope, idempotent lookup |
| jobs | Event PK/FK, state, token, lease, due time, budget and generation | Partial indexes on pending due time and leased expiry |
| attempts | (event_id, generation, number) PK, job FK | Ordered immutable identity and final outcome |

Timestamps use PostgreSQL timestamptz. Due and expiry decisions use database time. Signed timestamps use worker wall time and require clock synchronization with the receiver. Attempt history distinguishes an unobserved completion from a known HTTP response. A crash can occur before transmission, during transmission or after the receiver commits. A reclaimed attempt gets the same abandoned outcome in all three cases.

## Retry and observability

For attempt n, equal jitter samples uniformly between half and all of min(60, 2^n) seconds. A valid Retry-After integer or HTTP date raises the delay to at most 120 seconds from that hint. The row becomes eligible at its new due time. A permanently denied destination or a non-transient rejection terminates immediately. Retries consume one claim per attempt, including abandoned claims.

Metrics aggregate the durable tables at scrape time. Queue depths are grouped by the four states. HTTP status classes and attempt outcomes have bounded cardinality. Delivery latency sum/count cover successful events from original creation, including time before replay. Failed deliveries count terminal generations. Retries count actual claims after the first in each generation. Empty groups may have no sample. Scrapes can span concurrently committed changes. JSON logs connect API request IDs with stable event IDs and worker completion outcomes.

# Engineering interview guide

**What can the caller infer after 202?** Both the event bytes and one job committed. A lost response is ambiguous to the client. Repeating the same idempotency key settles the ambiguity. The unique constraint also protects concurrent submissions handled by different API processes.

**Why query after ON CONFLICT?** A precheck cannot reserve a missing key. The insert waits for a competing transaction as needed. Under READ COMMITTED the following statement sees the winner and compares canonical bytes and endpoint. Failure to insert the job rolls back the winning event too.

**How does a worker avoid waiting behind another worker's HTTP request?** A short SELECT FOR UPDATE OF jobs SKIP LOCKED transaction reserves one eligible row, records an inflight attempt and commits. HTTP executes after commit. Every slot holds at most one active delivery. An indexed due/expiry predicate filters eligible rows. Ordering across both predicates may still require a sort. Measure plans under backlog.

**Can an old worker record success after a replacement starts?** Completion requires the live token and unexpired lease. PostgreSQL evaluates the conditional write with the row lock and rechecks after conflicting updates. A stale worker updates zero rows. Its earlier external side effect remains possible.

**What happens when PostgreSQL goes away after a receiver returns 200?** The worker cannot durably complete the job. Its slot logs the database error. After recovery, the lease expires and another claim may resend. The receiver should insert the stable event ID into a unique inbox and perform its effect in the same transaction. If the effect is elsewhere, that receiver faces its own atomicity problem.

**Can at-least-once delivery fail to produce a successful receipt?** Yes. A bounded retry budget, permanent HTTP rejection, unavailable database, lost storage or sustained worker crashes can prevent success. A dead job preserves the evidence and can be replayed. One successful HTTP request also says nothing about downstream completion.

**What prevents retry storms?** Jitter spreads due times, Retry-After observes bounded receiver guidance, and each worker has a fixed number of slots. Scaling worker count increases aggregate concurrency. Per-tenant and per-destination global limits would address noisy neighbors.

**Why include timestamp and event ID in the MAC?** They bind freshness and identity to the exact bytes. A receiver verifies first, checks its durable deduplication record and acknowledges after committing. A five-minute tolerance accommodates moderate clock skew. Deriving keys per endpoint limits a receiver credential's scope.

**What would you measure first?** Compare acceptance latency with database-to-receiver-ack latency, attempt outcomes, abandoned claims, eligible backlog age, database lock waits and query plans. The current harness reports acceptance and terminal delivery timing and a controlled recovery observation. A single-host run cannot establish multi-host capacity.

**What changes for fan-out or high volume?** Introduce a delivery identity per event and endpoint and index that pair. Partition history and measure whether polling or retention dominates. If adding a broker, retain atomic database publication via an outbox; design for publisher duplicates and consumer recovery.

# Engineering decisions

| Choice | Reason | Cost or alternative |
| --- | --- | --- |
| PostgreSQL queue and one job per event | Acceptance and scheduling share a commit, with ordinary SQL available for inspection and repair. | Polling consumes connections and CPU. A separate broker would need a transactional outbox and publisher recovery. |
| SQLAlchemy Core with explicit SQL | Reviewers can inspect lock scope, partial indexes, row counts and conditional writes directly. | PostgreSQL-specific integration tests are essential. |
| Lease plus per-claim UUID | A deadline makes abandoned work eligible. The token identifies the current owner at completion. | External HTTP cannot participate in fencing. Receivers must deduplicate. |
| Charge budget at claim time | Even repeatedly crashing jobs eventually become visible in the dead-letter state. | The receiver may never see a job if every worker dies before sending. |
| Store exact body bytes | Replays, signature verification and duplicate comparisons operate on reproducible input. | SQL-side payload searches would require parsing or a separate JSONB projection. |
| One target per submitted event | Status, ordering within an attempt series and replay have unambiguous meaning. | Fan-out would require a job per event/endpoint pair and a revised uniqueness constraint. |
| Finite allowlist and HTTPS IP literals | Eliminates DNS-resolution races for remote targets and limits operator-approved paths. | Most SaaS receivers require DNS. Supporting them needs DNS pinning plus egress enforcement and TLS hostname validation. |
| Durable counts on scrape | Multiple worker processes and restarts feed one view without another service. | Retained history makes scans expensive. Measure before introducing rollups or exporters. |

A fixed attempt ceiling bounds work per generation. A manual replay represents an operator decision to spend another budget. A receiver returning 202 has acknowledged HTTP delivery. EventRelay has no visibility into its downstream business processing.

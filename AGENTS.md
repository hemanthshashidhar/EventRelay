# Working on EventRelay

Use Python 3.12-compatible type hints, narrow modules, bound SQL parameters and UTC-aware timestamps. Run make check test with a disposable TEST_DATABASE_URL, or make verify. Review docs/PROGRESS.md for the verification baseline.

- Commit the event and its job before acknowledging ingestion. Keep the tenant/key uniqueness constraint and composite endpoint ownership reference.
- Preserve exact body bytes and the stable event ID across retries and replay.
- Never send HTTP while holding a database transaction. Record claim and attempt together. Fence completion by current token and database-clock expiry.
- Charge the attempt budget on claim. Preserve all generations of attempt history.
- Enforce the same allowlist at registration and delivery. Never log secrets, raw URLs, payloads or response bodies.
- Keep tests involving locks and transactions on PostgreSQL. Use separate schemas to isolate runs.
- Keep local configuration and benchmark output untracked. Report commands and evidence actually obtained.

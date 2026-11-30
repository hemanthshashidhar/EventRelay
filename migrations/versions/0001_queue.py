from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade() -> None:
    for table in ("attempts", "jobs", "events", "endpoints", "credentials", "tenants"):
        op.execute(f"DROP TABLE {table}")


SCHEMA = """
CREATE TABLE tenants (id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE credentials (
 verifier char(64) PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE endpoints (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, url text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(tenant_id,id)
);
CREATE TABLE events (
 id uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants, endpoint_id uuid NOT NULL,
 idem_key varchar(128), body bytea NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,idem_key), FOREIGN KEY(tenant_id,endpoint_id) REFERENCES endpoints(tenant_id,id)
);
CREATE TABLE jobs (
 event_id uuid PRIMARY KEY REFERENCES events, state text NOT NULL DEFAULT 'pending'
 CHECK(state IN ('pending','leased','delivered','dead')),
 due_at timestamptz NOT NULL DEFAULT now(), lease_until timestamptz, token uuid,
 generation integer NOT NULL DEFAULT 0 CHECK(generation>=0),
 number integer NOT NULL DEFAULT 0 CHECK(number>=0),
 budget integer NOT NULL CHECK(budget BETWEEN 1 AND 100), CHECK(number<=budget),
 CHECK((state='leased')=(token IS NOT NULL)), CHECK((state='leased')=(lease_until IS NOT NULL))
);
CREATE INDEX pending_jobs ON jobs(due_at,event_id) WHERE state='pending';
CREATE INDEX expired_jobs ON jobs(lease_until,event_id) WHERE state='leased';
CREATE TABLE attempts (
 event_id uuid NOT NULL REFERENCES jobs, generation integer NOT NULL, number integer NOT NULL,
 started_at timestamptz NOT NULL DEFAULT clock_timestamp(), ended_at timestamptz,
 outcome text NOT NULL DEFAULT 'inflight' CHECK(outcome IN
 ('inflight','abandoned','success','transient','permanent')), status integer,
 PRIMARY KEY(event_id,generation,number), CHECK((outcome='inflight')=(ended_at IS NULL))
)
"""

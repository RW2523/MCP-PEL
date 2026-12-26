"""SQLAlchemy Core descriptions of tables the gateway changes with composed statements.

Used instead of formatting SQL strings: Core builds the statement, values are always bound.
They mirror the Alembic migrations, which remain the source of truth for the schema.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

metadata = MetaData(schema="pel")

jobs = Table(
    "jobs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("tenant_id", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("agent_id", Text),
    Column("client_id", Text, nullable=False),
    Column("grant_id", Text),
    Column("capability", Text, nullable=False),
    Column("side_effect", Text, nullable=False),
    Column("request_digest", String(64), nullable=False),
    Column("request", JSONB, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("state", Text, nullable=False),
    Column("attempts", Integer, nullable=False),
    Column("max_attempts", Integer, nullable=False),
    Column("deferrals", Integer, nullable=False, server_default="0"),
    Column("lease_owner", Text),
    Column("lease_expires_at", DateTime(timezone=True)),
    Column("not_before", DateTime(timezone=True), nullable=False),
    Column("deadline", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("result", JSONB),
    Column("error_code", Text),
    Column("purged_at", DateTime(timezone=True)),
    Column("pool", Text, nullable=False),
    Column("priority", SmallInteger, nullable=False),
    Column("checkpoint", JSONB),
    Column("cache_key", String(64)),
    Column("reused_from", Text),
)

job_events = Table(
    "job_events",
    metadata,
    Column("seq", BigInteger, primary_key=True),
    Column("job_id", Text, nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("from_state", Text),
    Column("to_state", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("delivered_at", DateTime(timezone=True)),
)

artifacts = Table(
    "artifacts",
    metadata,
    Column("id", Text, primary_key=True),
    Column("tenant_id", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("agent_id", Text),
    Column("job_id", Text),
    Column("media_type", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("storage_name", String(48), nullable=False),
    Column("label", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
    Column("quarantined_at", DateTime(timezone=True)),
)

reservations = Table(
    "reservations",
    metadata,
    Column("id", Text, primary_key=True),
    Column("holder_kind", Text, nullable=False),
    Column("holder_id", Text, nullable=False),
    Column("memory_mib", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("released_at", DateTime(timezone=True)),
    Column("released_reason", Text),
)

app_instances = Table(
    "app_instances",
    metadata,
    Column("app_id", Text, primary_key=True),
    Column("state", Text, nullable=False),
    Column("controller_id", Text, nullable=False),
    Column("reservation_id", Text),
    Column("failures", Integer, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    schema="pel",
)

app_events = Table(
    "app_events",
    metadata,
    Column("seq", BigInteger, primary_key=True, autoincrement=True),
    Column("app_id", Text, nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("from_state", Text),
    Column("to_state", Text, nullable=False),
    Column("controller_id", Text, nullable=False),
    Column("reason", Text, nullable=False),
    schema="pel",
)

operator_commands = Table(
    "operator_commands",
    metadata,
    Column("id", Text, primary_key=True),
    Column("action", Text, nullable=False),
    Column("target", Text, nullable=False),
    Column("tenant_id", Text, nullable=False),
    Column("requested_by", Text, nullable=False),
    Column("requested_at", DateTime(timezone=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("outcome", Text),
    Column("counts", JSONB),
    Column("finished_at", DateTime(timezone=True)),
    schema="pel",
)

documents = Table(
    "documents",
    metadata,
    Column("id", Text, primary_key=True),
    Column("tenant_id", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("agent_id", Text),
    Column("artifact_id", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("shared_roles", ARRAY(Text), nullable=False),
    Column("chunk_count", Integer, nullable=False),
    Column("embedding_model", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
    schema="pel",
)

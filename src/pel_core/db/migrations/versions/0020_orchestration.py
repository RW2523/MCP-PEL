"""E6 (ADR-0028): job workers the operator can see and steer.

- ``pel.worker_status``: each gateway worker's state and counts, published by the gateway
  (``pel_app``) and read by the console (``pel_console``). No person, prompt or result in it.
- ``pel.worker_controls``: the operator's standing settings, so they survive a restart: how many
  of a pool's workers claim jobs (``kind = 'pool'``), and which workers are drained
  (``kind = 'worker'``). Written only by the gateway, when it carries out a request.
- ``pel.operator_commands`` gains three requests the gateway carries out: ``scale_workers``
  (target: a pool, ``amount``: how many of its workers claim jobs), ``drain_worker`` and
  ``restart_worker`` (target: a worker). The console may insert ``amount``; it still cannot
  change a request's outcome.
"""

from __future__ import annotations

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.worker_status (
    name          text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9-]{0,63}$'),
    gateway_id    text NOT NULL,
    pool          text,
    state         text NOT NULL CHECK (state IN ('idle', 'busy', 'draining', 'stopped')),
    jobs_done     bigint NOT NULL DEFAULT 0 CHECK (jobs_done >= 0),
    jobs_failed   bigint NOT NULL DEFAULT 0 CHECK (jobs_failed >= 0),
    restarts      integer NOT NULL DEFAULT 0 CHECK (restarts >= 0),
    busy_seconds  double precision NOT NULL DEFAULT 0 CHECK (busy_seconds >= 0),
    started_at    timestamptz NOT NULL,
    last_seen     timestamptz NOT NULL
);
REVOKE ALL ON pel.worker_status FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON pel.worker_status TO pel_app;
GRANT SELECT ON pel.worker_status TO pel_console;

CREATE TABLE pel.worker_controls (
    kind        text NOT NULL CHECK (kind IN ('pool', 'worker')),
    name        text NOT NULL CHECK (name ~ '^[a-z][a-z0-9-]{0,63}$'),
    active      integer CHECK (active BETWEEN 0 AND 64),
    drained     boolean,
    updated_at  timestamptz NOT NULL,
    PRIMARY KEY (kind, name),
    CHECK ((kind = 'pool') = (active IS NOT NULL)),
    CHECK ((kind = 'worker') = (drained IS NOT NULL))
);
REVOKE ALL ON pel.worker_controls FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON pel.worker_controls TO pel_app;
GRANT SELECT ON pel.worker_controls TO pel_console;

ALTER TABLE pel.operator_commands
    DROP CONSTRAINT operator_commands_action_check,
    DROP CONSTRAINT operator_commands_check,
    ADD COLUMN amount integer CHECK (amount BETWEEN 0 AND 64),
    ADD CONSTRAINT operator_commands_action_check CHECK (action IN (
        'unload_app', 'storage_cleanup', 'scale_workers', 'drain_worker', 'restart_worker')),
    ADD CONSTRAINT operator_commands_target_needed
        CHECK ((action = 'storage_cleanup') = (target = '')),
    ADD CONSTRAINT operator_commands_amount_needed
        CHECK ((action = 'scale_workers') = (amount IS NOT NULL));
GRANT INSERT (amount) ON pel.operator_commands TO pel_console;
-- Monitoring (final stabilization): job latency from state changes; ids, states and times only.
GRANT SELECT (job_id, from_state, to_state, at) ON pel.job_events TO pel_console;
"""

DOWNGRADE = r"""
REVOKE SELECT (job_id, from_state, to_state, at) ON pel.job_events FROM pel_console;
DELETE FROM pel.operator_commands
    WHERE action IN ('scale_workers', 'drain_worker', 'restart_worker');
REVOKE INSERT (amount) ON pel.operator_commands FROM pel_console;
ALTER TABLE pel.operator_commands
    DROP CONSTRAINT operator_commands_amount_needed,
    DROP CONSTRAINT operator_commands_target_needed,
    DROP CONSTRAINT operator_commands_action_check,
    DROP COLUMN amount,
    ADD CONSTRAINT operator_commands_action_check
        CHECK (action IN ('unload_app', 'storage_cleanup')),
    ADD CONSTRAINT operator_commands_check CHECK ((action = 'unload_app') = (target <> ''));
DROP TABLE pel.worker_controls;
DROP TABLE pel.worker_status;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

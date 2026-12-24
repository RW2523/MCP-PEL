"""Emergency stop (F1, ADR-0033): one machine-wide flag that only the owner lifts.

``pel.emergency_state`` has exactly one row. While ``active`` is true the job claim and the
scheduler refuse to start anything (they read it in the same query), and the gateway refuses
every tool but a few read-only ones. The gateway (``pel_app``) may set it, when it carries out an
``emergency_stop`` operator command; a trigger lets only ``pel_migrator`` (the owner's ``pelctl``)
set it back to inactive. The console requests a stop as an operator command and can read the flag.
"""

from __future__ import annotations

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.emergency_state (
    id          boolean PRIMARY KEY DEFAULT true CHECK (id),
    active      boolean NOT NULL DEFAULT false,
    since       timestamptz,
    set_by      text CHECK (set_by ~ '^(pelctl|console|gateway):[^[:cntrl:]]{1,64}$'),
    lifted_at   timestamptz,
    lifted_by   text CHECK (lifted_by ~ '^pelctl:[^[:cntrl:]]{1,64}$'),
    CHECK (NOT active OR (since IS NOT NULL AND set_by IS NOT NULL))
);
INSERT INTO pel.emergency_state (id, active) VALUES (true, false);

CREATE FUNCTION pel.only_owner_lifts_emergency() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.active AND NOT NEW.active AND current_user <> 'pel_migrator' THEN
        RAISE EXCEPTION 'only the owner lifts an emergency stop'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.lifted_at IS DISTINCT FROM OLD.lifted_at
        OR NEW.lifted_by IS DISTINCT FROM OLD.lifted_by)
       AND current_user <> 'pel_migrator' THEN
        RAISE EXCEPTION 'only the owner lifts an emergency stop'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION pel.only_owner_lifts_emergency() FROM PUBLIC;
CREATE TRIGGER emergency_state_owner_lifts BEFORE UPDATE ON pel.emergency_state
    FOR EACH ROW EXECUTE FUNCTION pel.only_owner_lifts_emergency();

REVOKE ALL ON pel.emergency_state FROM PUBLIC;
GRANT SELECT ON pel.emergency_state TO pel_app, pel_console;
GRANT UPDATE (active, since, set_by) ON pel.emergency_state TO pel_app;

ALTER TABLE pel.operator_commands
    DROP CONSTRAINT operator_commands_action_check,
    DROP CONSTRAINT operator_commands_target_needed,
    ADD CONSTRAINT operator_commands_action_check CHECK (action IN (
        'unload_app', 'storage_cleanup', 'scale_workers', 'drain_worker', 'restart_worker',
        'emergency_stop')),
    ADD CONSTRAINT operator_commands_target_needed
        CHECK ((action IN ('storage_cleanup', 'emergency_stop')) = (target = ''));
"""

DOWNGRADE = r"""
DELETE FROM pel.operator_commands WHERE action = 'emergency_stop';
ALTER TABLE pel.operator_commands
    DROP CONSTRAINT operator_commands_target_needed,
    DROP CONSTRAINT operator_commands_action_check,
    ADD CONSTRAINT operator_commands_action_check CHECK (action IN (
        'unload_app', 'storage_cleanup', 'scale_workers', 'drain_worker', 'restart_worker')),
    ADD CONSTRAINT operator_commands_target_needed
        CHECK ((action = 'storage_cleanup') = (target = ''));
DROP TRIGGER emergency_state_owner_lifts ON pel.emergency_state;
DROP FUNCTION pel.only_owner_lifts_emergency();
DROP TABLE pel.emergency_state;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

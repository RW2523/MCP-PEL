"""A revocation is final for every role but the owner's (remediation S4).

The console may revoke grants and devices (0013 grants ``pel_console`` UPDATE on ``revoked_at``),
but that column privilege also let it set ``revoked_at`` back to NULL, which re-issues what the
owner alone may issue (CLAUDE.md: grants come from ``pelctl issue-grant`` only). This trigger
refuses any change to a revocation once it is set unless the session runs as ``pel_migrator``,
the owner's ``pelctl`` role. Revoking (NULL to a time) is unchanged for the console.
"""

from __future__ import annotations

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE FUNCTION pel.keep_revocations() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL
       AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
       AND current_user <> 'pel_migrator' THEN
        RAISE EXCEPTION 'a revocation is final' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION pel.keep_revocations() FROM PUBLIC;

CREATE TRIGGER grants_keep_revocations BEFORE UPDATE OF revoked_at ON pel.grants
    FOR EACH ROW EXECUTE FUNCTION pel.keep_revocations();
CREATE TRIGGER clients_keep_revocations BEFORE UPDATE OF revoked_at ON pel.clients
    FOR EACH ROW EXECUTE FUNCTION pel.keep_revocations();
"""

DOWNGRADE = r"""
DROP TRIGGER clients_keep_revocations ON pel.clients;
DROP TRIGGER grants_keep_revocations ON pel.grants;
DROP FUNCTION pel.keep_revocations();
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)

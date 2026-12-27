"""AP1 (ADR-0045): application clients and the scopes the owner allows each one.

An application is a client of kind ``application``: a person signs in through it, and it may use
only the tool groups listed for it here, as ``<group>:read`` or ``<group>:write``. Only the schema
owner (``pel_migrator``, through ``pelctl``) writes these rows; the gateway and the console read
them. A client with no row here may use nothing.

Revision ID: 0035
Revises: 0034
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE pel.clients DROP CONSTRAINT clients_kind_check;
ALTER TABLE pel.clients ADD CONSTRAINT clients_kind_check
    CHECK (kind IN ('device', 'agent', 'application'));

CREATE TABLE pel.application_scopes (
    client_id  text NOT NULL REFERENCES pel.clients (client_id),
    scope      text NOT NULL CHECK (scope ~ '^[a-z][a-z0-9_]{0,47}:(read|write)$'),
    PRIMARY KEY (client_id, scope)
);

REVOKE ALL ON pel.application_scopes FROM PUBLIC;
GRANT SELECT ON pel.application_scopes TO pel_app;
GRANT SELECT ON pel.application_scopes TO pel_console;
"""
    )


def downgrade() -> None:
    op.execute(
        """
DO $$
BEGIN
  IF EXISTS (SELECT FROM pel.clients WHERE kind = 'application') THEN
    RAISE EXCEPTION 'application clients are registered: remove them with pelctl first';
  END IF;
END $$;
DROP TABLE pel.application_scopes;
ALTER TABLE pel.clients DROP CONSTRAINT clients_kind_check;
ALTER TABLE pel.clients ADD CONSTRAINT clients_kind_check CHECK (kind IN ('device', 'agent'));
"""
    )

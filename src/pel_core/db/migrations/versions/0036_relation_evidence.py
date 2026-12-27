"""ADR-0046: every relation of a knowledge graph keeps the sentence that states it.

``evidence`` is that sentence; ``denied`` marks a relation the text denies, which is never shown as
a fact and only used to point out a contradiction. Relations of graphs built before this migration
have no evidence: they are not used any more until the graph is built again. ``dropped`` counts
what the model proposed and the text did not support.

Revision ID: 0036
Revises: 0035
"""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE pel.kg_relations
    ADD COLUMN evidence text CHECK (char_length(evidence) BETWEEN 1 AND 300),
    ADD COLUMN denied boolean NOT NULL DEFAULT false;
ALTER TABLE pel.kg_graphs ADD COLUMN dropped integer CHECK (dropped >= 0);
"""
    )


def downgrade() -> None:
    op.execute(
        """
DELETE FROM pel.kg_relations WHERE denied;
ALTER TABLE pel.kg_graphs DROP COLUMN dropped;
ALTER TABLE pel.kg_relations DROP COLUMN denied, DROP COLUMN evidence;
"""
    )

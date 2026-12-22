"""Review fixes (contract v1.1): node revocation, replica verify/retry bookkeeping,
durable node-blob delete queue.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("nodes", sa.Column("revoked_at", TS))
    # Before v1.1, DELETE /api/nodes/{id} deregistered; it now revokes. Keep old ones out.
    op.execute("UPDATE nodes SET revoked_at = deregistered_at WHERE deregistered_at IS NOT NULL")

    op.add_column("replicas", sa.Column("verify_priority", sa.Boolean, nullable=False,
                                        server_default=sa.false()))
    op.add_column("replicas", sa.Column("verify_attempted_at", TS))
    op.add_column("replicas", sa.Column("delete_before_put", sa.Boolean, nullable=False,
                                        server_default=sa.false()))
    op.add_column("replicas", sa.Column("fail_headroom_bytes", sa.BigInteger))
    op.create_index("ix_replicas_node_status", "replicas", ["node_id", "status"])
    op.create_index("ix_replicas_verify_priority", "replicas", ["node_id"],
                    postgresql_where=sa.text("verify_priority"))
    # Failed rows were terminal before; make them eligible for one retry.
    op.execute("UPDATE replicas SET next_attempt_at = now() WHERE status = 'failed'")

    op.create_table(
        "pending_blob_deletes",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("node_id", UUID, sa.ForeignKey("nodes.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text),
        sa.Column("next_attempt_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("node_id", "sha256", name="uq_pending_blob_deletes_node_sha"),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_pending_blob_deletes_sha256"),
    )


def downgrade() -> None:
    op.drop_table("pending_blob_deletes")
    op.drop_index("ix_replicas_verify_priority", table_name="replicas")
    op.drop_index("ix_replicas_node_status", table_name="replicas")
    op.drop_column("replicas", "fail_headroom_bytes")
    op.drop_column("replicas", "delete_before_put")
    op.drop_column("replicas", "verify_attempted_at")
    op.drop_column("replicas", "verify_priority")
    op.drop_column("nodes", "revoked_at")

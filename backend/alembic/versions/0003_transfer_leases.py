"""Verification review fixes (contract v1.2): transfer leases instead of long row locks,
verify back-off, permanent replica failures; drop delete_before_put (the node agent repairs a
damaged copy on re-PUT, contract 5.6).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("replicas", sa.Column("claim_token", UUID))
    op.add_column("replicas", sa.Column("claimed_until", TS))
    op.add_column("replicas", sa.Column("verify_failures", sa.Integer, nullable=False,
                                        server_default="0"))
    op.add_column("replicas", sa.Column("verify_next_at", TS))
    op.add_column("replicas", sa.Column("fail_permanent", sa.Boolean, nullable=False,
                                        server_default=sa.false()))
    op.drop_column("replicas", "delete_before_put")


def downgrade() -> None:
    op.add_column("replicas", sa.Column("delete_before_put", sa.Boolean, nullable=False,
                                        server_default=sa.false()))
    op.drop_column("replicas", "fail_permanent")
    op.drop_column("replicas", "verify_next_at")
    op.drop_column("replicas", "verify_failures")
    op.drop_column("replicas", "claimed_until")
    op.drop_column("replicas", "claim_token")

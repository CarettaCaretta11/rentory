"""add provider counters

Revision ID: f6f2ce87d1dd
Revises: 188d3e684c30
Create Date: 2026-12-03 21:45:39.899727
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6f2ce87d1dd"
down_revision: str | None = "188d3e684c30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "provider_counters",
        sa.Column("provider_id", sa.Integer(), nullable=False),
        sa.Column("place_name", sa.String(length=100), nullable=False),
        sa.Column("location_guidance", sa.String(length=200), nullable=False),
        sa.Column("updated_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(trim(location_guidance)) > 0",
            name=op.f("ck_provider_counters_guidance_not_blank"),
        ),
        sa.CheckConstraint(
            "length(trim(place_name)) > 0",
            name=op.f("ck_provider_counters_place_name_not_blank"),
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["organizations.id"],
            name=op.f("fk_provider_counters_provider_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_id"],
            ["users.id"],
            name=op.f("fk_provider_counters_updated_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("provider_id", name=op.f("pk_provider_counters")),
    )


def downgrade() -> None:
    op.drop_table("provider_counters")

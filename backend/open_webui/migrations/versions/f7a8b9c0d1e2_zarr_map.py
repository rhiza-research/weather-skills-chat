"""Add organization.can_use_zarr_map.

can_use_zarr_map lets an organization's members open a chat's Zarr stores on a
map in the artifact panel.

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-12-17 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = "f7a8b9c0d1e2"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "organization",
        sa.Column(
            "can_use_zarr_map",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade():
    op.drop_column("organization", "can_use_zarr_map")

"""add clinic timezone

Revision ID: c9558a20b425
Revises: 65b1b031a4c7
Create Date: 2026-12-05 00:07:55.711853

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9558a20b425'
down_revision: Union[str, Sequence[str], None] = '65b1b031a4c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'clinics',
        sa.Column(
            'timezone',
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'Asia/Kolkata'"),
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('clinics', 'timezone')

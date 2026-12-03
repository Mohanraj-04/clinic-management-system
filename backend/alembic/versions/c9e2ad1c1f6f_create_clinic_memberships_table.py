"""create clinic_memberships table

Revision ID: c9e2ad1c1f6f
Revises: 2642eb2ce60a
Create Date: 2026-12-03 14:10:28.756970

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9e2ad1c1f6f'
down_revision: Union[str, Sequence[str], None] = '2642eb2ce60a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'clinic_memberships',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('role', sa.String(length=32), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'doctor', 'receptionist')",
            name='ck_clinic_memberships_role',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_clinic_memberships_clinic_id',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['user_id'],
            ['users.id'],
            name='fk_clinic_memberships_user_id',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'user_id',
            'clinic_id',
            name='uq_clinic_memberships_user_clinic',
        ),
    )
    op.create_index(
        op.f('ix_clinic_memberships_clinic_id'),
        'clinic_memberships',
        ['clinic_id'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_clinic_memberships_clinic_id'), table_name='clinic_memberships')
    op.drop_table('clinic_memberships')

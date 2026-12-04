"""create doctors table

Revision ID: 859ad6124661
Revises: 582609b0c9fe
Create Date: 2026-12-03 20:16:46.670521

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '859ad6124661'
down_revision: Union[str, Sequence[str], None] = '582609b0c9fe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'doctors',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('clinic_membership_id', sa.Integer(), nullable=False),
        sa.Column('specialty', sa.String(length=150), nullable=True),
        sa.Column(
            'consultation_duration_minutes',
            sa.Integer(),
            server_default=sa.text("30"),
            nullable=False,
        ),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.CheckConstraint(
            'consultation_duration_minutes >= 5 AND consultation_duration_minutes <= 480',
            name='ck_doctors_duration_range',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_doctors_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_membership_id'],
            ['clinic_memberships.id'],
            name='fk_doctors_clinic_membership_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'clinic_membership_id',
            name='uq_doctors_clinic_membership_id',
        ),
    )
    op.create_index(
        'ix_doctors_clinic_id_is_active',
        'doctors',
        ['clinic_id', 'is_active'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_doctors_clinic_id_is_active', table_name='doctors')
    op.drop_table('doctors')

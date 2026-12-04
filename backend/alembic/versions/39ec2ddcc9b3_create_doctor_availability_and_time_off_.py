"""create doctor availability and time_off tables

Revision ID: 39ec2ddcc9b3
Revises: 859ad6124661
Create Date: 2026-12-03 20:18:53.321349

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '39ec2ddcc9b3'
down_revision: Union[str, Sequence[str], None] = '859ad6124661'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'doctor_availabilities',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('day_of_week', sa.Integer(), nullable=False),
        sa.Column('start_time', sa.Time(), nullable=False),
        sa.Column('end_time', sa.Time(), nullable=False),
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
            'day_of_week >= 0 AND day_of_week <= 6',
            name='ck_doctor_availabilities_day_range',
        ),
        sa.CheckConstraint(
            'start_time < end_time',
            name='ck_doctor_availabilities_time_order',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_doctor_availabilities_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['doctor_id'],
            ['doctors.id'],
            name='fk_doctor_availabilities_doctor_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_doctor_availabilities_doctor_day_active',
        'doctor_availabilities',
        ['doctor_id', 'day_of_week', 'is_active'],
        unique=False,
    )

    op.create_table(
        'doctor_time_off',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=True),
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
            'start_date <= end_date',
            name='ck_doctor_time_off_date_order',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_doctor_time_off_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['doctor_id'],
            ['doctors.id'],
            name='fk_doctor_time_off_doctor_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_doctor_time_off_doctor_dates_active',
        'doctor_time_off',
        ['doctor_id', 'is_active', 'start_date', 'end_date'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_doctor_time_off_doctor_dates_active', table_name='doctor_time_off')
    op.drop_table('doctor_time_off')
    op.drop_index(
        'ix_doctor_availabilities_doctor_day_active',
        table_name='doctor_availabilities',
    )
    op.drop_table('doctor_availabilities')

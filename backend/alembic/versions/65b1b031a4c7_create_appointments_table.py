"""create appointments table

Revision ID: 65b1b031a4c7
Revises: 39ec2ddcc9b3
Create Date: 2026-12-03 20:21:03.025417

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '65b1b031a4c7'
down_revision: Union[str, Sequence[str], None] = '39ec2ddcc9b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'appointments',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('reason', sa.String(length=500), nullable=True),
        sa.Column('created_by_user_id', sa.Integer(), nullable=False),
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
            'starts_at < ends_at',
            name='ck_appointments_time_order',
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'confirmed', 'checked_in', 'completed', 'cancelled', 'no_show')",
            name='ck_appointments_status',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_appointments_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['created_by_user_id'],
            ['users.id'],
            name='fk_appointments_created_by_user_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['doctor_id'],
            ['doctors.id'],
            name='fk_appointments_doctor_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['patient_id'],
            ['patients.id'],
            name='fk_appointments_patient_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_appointments_clinic_starts_at',
        'appointments',
        ['clinic_id', 'starts_at'],
        unique=False,
    )
    op.create_index(
        'ix_appointments_doctor_status_times',
        'appointments',
        ['doctor_id', 'status', 'starts_at', 'ends_at'],
        unique=False,
    )
    op.create_index(
        'ix_appointments_patient_id',
        'appointments',
        ['patient_id'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_appointments_patient_id', table_name='appointments')
    op.drop_index('ix_appointments_doctor_status_times', table_name='appointments')
    op.drop_index('ix_appointments_clinic_starts_at', table_name='appointments')
    op.drop_table('appointments')

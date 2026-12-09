"""add opd queue tokens fees and payments

Revision ID: e8b12c4d9f10
Revises: d4e7f91a2b08
Create Date: 2026-12-08 02:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e8b12c4d9f10'
down_revision: Union[str, Sequence[str], None] = 'd4e7f91a2b08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add OPD token counters, appointment tokens/fees/payments, and migrate statuses."""
    op.create_table(
        'appointment_token_counters',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('doctor_id', sa.Integer(), nullable=False),
        sa.Column('service_date', sa.Date(), nullable=False),
        sa.Column(
            'last_token_number',
            sa.Integer(),
            nullable=False,
            server_default=sa.text('0'),
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.CheckConstraint(
            'last_token_number >= 0',
            name='ck_appointment_token_counters_non_negative',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_appointment_token_counters_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['doctor_id'],
            ['doctors.id'],
            name='fk_appointment_token_counters_doctor_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'clinic_id',
            'doctor_id',
            'service_date',
            name='uq_appointment_token_counters_scope',
        ),
    )

    with op.batch_alter_table('appointments') as batch_op:
        batch_op.drop_constraint('ck_appointments_status', type_='check')

    op.execute(
        sa.text(
            "UPDATE appointments SET status = 'booked' WHERE status IN ('scheduled', 'confirmed')"
        )
    )

    with op.batch_alter_table('appointments') as batch_op:
        batch_op.add_column(sa.Column('token_number', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('service_date', sa.Date(), nullable=True))
        batch_op.add_column(
            sa.Column(
                'source',
                sa.String(length=20),
                nullable=False,
                server_default=sa.text("'dashboard'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                'fee_amount',
                sa.Numeric(precision=10, scale=2),
                nullable=False,
                server_default=sa.text("'0.00'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                'payment_status',
                sa.String(length=12),
                nullable=False,
                server_default=sa.text("'unpaid'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                'payment_mode',
                sa.String(length=12),
                nullable=False,
                server_default=sa.text("'none'"),
            )
        )
        batch_op.add_column(
            sa.Column('payment_collected_at', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column('payment_collected_by_user_id', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('created_by_api_key_id', sa.Integer(), nullable=True)
        )
        batch_op.alter_column(
            'created_by_user_id',
            existing_type=sa.Integer(),
            nullable=True,
        )
        batch_op.alter_column(
            'status',
            existing_type=sa.String(length=32),
            nullable=False,
            server_default=sa.text("'booked'"),
        )
        batch_op.create_foreign_key(
            'fk_appointments_payment_collected_by_user_id',
            'users',
            ['payment_collected_by_user_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_foreign_key(
            'fk_appointments_created_by_api_key_id',
            'api_keys',
            ['created_by_api_key_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_check_constraint(
            'ck_appointments_status',
            "status IN ('booked', 'checked_in', 'in_consultation', 'completed', 'cancelled', 'no_show')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_source',
            "source IN ('dashboard', 'walk_in', 'whatsapp')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_fee_non_negative',
            'fee_amount >= 0',
        )
        batch_op.create_check_constraint(
            'ck_appointments_payment_status',
            "payment_status IN ('unpaid', 'paid')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_payment_mode',
            "payment_mode IN ('upi', 'cash', 'card', 'none')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_payment_consistency',
            "(payment_status = 'unpaid' AND payment_mode = 'none') "
            "OR (payment_status = 'paid' AND payment_mode IN ('upi', 'cash', 'card'))",
        )
        batch_op.create_unique_constraint(
            'uq_appointments_doctor_date_token',
            ['clinic_id', 'doctor_id', 'service_date', 'token_number'],
        )
        batch_op.create_index(
            'ix_appointments_clinic_service_date',
            ['clinic_id', 'service_date', 'token_number'],
            unique=False,
        )


def downgrade() -> None:
    """Revert OPD queue columns, status migration, and token counter table."""
    with op.batch_alter_table('appointments') as batch_op:
        batch_op.drop_index('ix_appointments_clinic_service_date')
        batch_op.drop_constraint('uq_appointments_doctor_date_token', type_='unique')
        batch_op.drop_constraint('ck_appointments_payment_consistency', type_='check')
        batch_op.drop_constraint('ck_appointments_payment_mode', type_='check')
        batch_op.drop_constraint('ck_appointments_payment_status', type_='check')
        batch_op.drop_constraint('ck_appointments_fee_non_negative', type_='check')
        batch_op.drop_constraint('ck_appointments_source', type_='check')
        batch_op.drop_constraint('ck_appointments_status', type_='check')
        batch_op.drop_constraint('fk_appointments_created_by_api_key_id', type_='foreignkey')
        batch_op.drop_constraint('fk_appointments_payment_collected_by_user_id', type_='foreignkey')

    op.execute(
        sa.text(
            "UPDATE appointments SET status = 'scheduled' WHERE status = 'booked'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE appointments SET status = 'checked_in' WHERE status = 'in_consultation'"
        )
    )

    with op.batch_alter_table('appointments') as batch_op:
        batch_op.alter_column(
            'status',
            existing_type=sa.String(length=32),
            nullable=False,
            server_default=None,
        )
        batch_op.drop_column('created_by_api_key_id')
        batch_op.drop_column('payment_collected_by_user_id')
        batch_op.drop_column('payment_collected_at')
        batch_op.drop_column('payment_mode')
        batch_op.drop_column('payment_status')
        batch_op.drop_column('fee_amount')
        batch_op.drop_column('source')
        batch_op.drop_column('service_date')
        batch_op.drop_column('token_number')
        batch_op.create_check_constraint(
            'ck_appointments_status',
            "status IN ('scheduled', 'confirmed', 'checked_in', 'completed', 'cancelled', 'no_show')",
        )

    op.drop_table('appointment_token_counters')

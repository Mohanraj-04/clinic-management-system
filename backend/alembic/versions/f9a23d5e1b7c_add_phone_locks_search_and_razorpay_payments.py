"""add phone locks, normalized search, and razorpay test mode payments

Revision ID: f9a23d5e1b7c
Revises: e8b12c4d9f10
Create Date: 2026-12-08 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f9a23d5e1b7c'
down_revision: Union[str, Sequence[str], None] = 'e8b12c4d9f10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add clinic default_country_code, patient phone indexes/locks/provenance, and Razorpay payment tables."""
    op.add_column(
        'clinics',
        sa.Column('default_country_code', sa.String(length=2), nullable=True),
    )

    op.create_table(
        'patient_phone_locks',
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('phone_key', sa.String(length=28), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_patient_phone_locks_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('clinic_id', 'phone_key'),
    )

    with op.batch_alter_table('patients') as batch_op:
        batch_op.add_column(sa.Column('phone_e164', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('phone_digits', sa.String(length=20), nullable=True))
        batch_op.add_column(
            sa.Column('shared_phone_authorized_by_user_id', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('shared_phone_authorized_by_api_key_id', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('shared_phone_authorized_at', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_foreign_key(
            'fk_patients_shared_phone_user_id',
            'users',
            ['shared_phone_authorized_by_user_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_foreign_key(
            'fk_patients_shared_phone_api_key_id',
            'api_keys',
            ['shared_phone_authorized_by_api_key_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_index(
            'ix_patients_clinic_active_phone_e164',
            ['clinic_id', 'is_active', 'phone_e164'],
            unique=False,
        )
        batch_op.create_index(
            'ix_patients_clinic_active_phone_digits',
            ['clinic_id', 'is_active', 'phone_digits'],
            unique=False,
        )

    with op.batch_alter_table('appointments') as batch_op:
        batch_op.drop_constraint('ck_appointments_payment_consistency', type_='check')
        batch_op.drop_constraint('ck_appointments_payment_mode', type_='check')
        batch_op.create_check_constraint(
            'ck_appointments_payment_mode',
            "payment_mode IN ('upi', 'cash', 'card', 'razorpay', 'none')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_payment_consistency',
            "(payment_status = 'unpaid' AND payment_mode = 'none') "
            "OR (payment_status = 'paid' AND payment_mode IN ('upi', 'cash', 'card', 'razorpay'))",
        )

    op.create_table(
        'payment_orders',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('appointment_id', sa.Integer(), nullable=False),
        sa.Column(
            'provider',
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'razorpay'"),
        ),
        sa.Column('provider_order_id', sa.String(length=100), nullable=False),
        sa.Column('provider_payment_id', sa.String(length=100), nullable=True),
        sa.Column('amount_paise', sa.Integer(), nullable=False),
        sa.Column(
            'currency',
            sa.String(length=10),
            nullable=False,
            server_default=sa.text("'INR'"),
        ),
        sa.Column('receipt', sa.String(length=64), nullable=False),
        sa.Column(
            'status',
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'created'"),
        ),
        sa.Column('failure_reason', sa.String(length=255), nullable=True),
        sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint('amount_paise > 0', name='ck_payment_orders_amount_positive'),
        sa.CheckConstraint("status IN ('created', 'paid', 'failed')", name='ck_payment_orders_status'),
        sa.ForeignKeyConstraint(
            ['appointment_id'],
            ['appointments.id'],
            name='fk_payment_orders_appointment_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_payment_orders_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['created_by_user_id'],
            ['users.id'],
            name='fk_payment_orders_created_by_user_id',
            ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('provider_order_id'),
        sa.UniqueConstraint('provider_payment_id'),
    )
    op.create_index(
        'ix_payment_orders_appointment_id',
        'payment_orders',
        ['appointment_id'],
        unique=False,
    )
    op.create_index(
        'ix_payment_orders_clinic_id_status',
        'payment_orders',
        ['clinic_id', 'status'],
        unique=False,
    )

    op.create_table(
        'payment_webhook_events',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=True),
        sa.Column(
            'provider',
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'razorpay'"),
        ),
        sa.Column('event_id', sa.String(length=128), nullable=False),
        sa.Column('event_type', sa.String(length=64), nullable=False),
        sa.Column('provider_order_id', sa.String(length=100), nullable=True),
        sa.Column('provider_payment_id', sa.String(length=100), nullable=True),
        sa.Column('payload_sha256', sa.String(length=64), nullable=False),
        sa.Column(
            'processed_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_payment_webhook_events_clinic_id',
            ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id'),
    )


def downgrade() -> None:
    """Revert Razorpay payment tables, patient phone extensions, and clinic default_country_code."""
    op.drop_table('payment_webhook_events')
    op.drop_index('ix_payment_orders_clinic_id_status', table_name='payment_orders')
    op.drop_index('ix_payment_orders_appointment_id', table_name='payment_orders')
    op.drop_table('payment_orders')

    op.execute(
        sa.text(
            "UPDATE appointments SET payment_mode = 'upi' "
            "WHERE payment_status = 'paid' AND payment_mode = 'razorpay'"
        )
    )
    with op.batch_alter_table('appointments') as batch_op:
        batch_op.drop_constraint('ck_appointments_payment_consistency', type_='check')
        batch_op.drop_constraint('ck_appointments_payment_mode', type_='check')
        batch_op.create_check_constraint(
            'ck_appointments_payment_mode',
            "payment_mode IN ('upi', 'cash', 'card', 'none')",
        )
        batch_op.create_check_constraint(
            'ck_appointments_payment_consistency',
            "(payment_status = 'unpaid' AND payment_mode = 'none') "
            "OR (payment_status = 'paid' AND payment_mode IN ('upi', 'cash', 'card'))",
        )

    with op.batch_alter_table('patients') as batch_op:
        batch_op.drop_index('ix_patients_clinic_active_phone_digits')
        batch_op.drop_index('ix_patients_clinic_active_phone_e164')
        batch_op.drop_constraint('fk_patients_shared_phone_api_key_id', type_='foreignkey')
        batch_op.drop_constraint('fk_patients_shared_phone_user_id', type_='foreignkey')
        batch_op.drop_column('shared_phone_authorized_at')
        batch_op.drop_column('shared_phone_authorized_by_api_key_id')
        batch_op.drop_column('shared_phone_authorized_by_user_id')
        batch_op.drop_column('phone_digits')
        batch_op.drop_column('phone_e164')

    op.drop_table('patient_phone_locks')
    op.drop_column('clinics', 'default_country_code')

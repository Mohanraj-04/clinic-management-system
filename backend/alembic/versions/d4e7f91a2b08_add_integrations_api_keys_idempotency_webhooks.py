"""add integrations api keys idempotency webhooks

Revision ID: d4e7f91a2b08
Revises: c9558a20b425
Create Date: 2026-12-08 02:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4e7f91a2b08'
down_revision: Union[str, Sequence[str], None] = 'c9558a20b425'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema with clinic webhook config, api_keys, and idempotency_keys."""
    op.add_column('clinics', sa.Column('webhook_url', sa.String(length=500), nullable=True))
    op.add_column('clinics', sa.Column('webhook_secret_encrypted', sa.Text(), nullable=True))
    op.add_column(
        'clinics',
        sa.Column(
            'webhook_enabled',
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column('clinics', sa.Column('webhook_last_status_code', sa.Integer(), nullable=True))
    op.add_column('clinics', sa.Column('webhook_last_error', sa.String(length=500), nullable=True))
    op.add_column('clinics', sa.Column('webhook_last_attempted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('clinics', sa.Column('webhook_last_succeeded_at', sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        'api_keys',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('key_prefix', sa.String(length=24), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('scopes', sa.String(length=500), nullable=False),
        sa.Column(
            'is_active',
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_api_keys_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['created_by_user_id'],
            ['users.id'],
            name='fk_api_keys_created_by_user_id',
            ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('key_hash', name='uq_api_keys_key_hash'),
    )
    op.create_index(
        'ix_api_keys_clinic_id_is_active',
        'api_keys',
        ['clinic_id', 'is_active'],
        unique=False,
    )

    op.create_table(
        'idempotency_keys',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('idempotency_key', sa.String(length=128), nullable=False),
        sa.Column('request_hash', sa.String(length=64), nullable=False),
        sa.Column('response_status', sa.Integer(), nullable=False),
        sa.Column('response_body', sa.Text(), nullable=False),
        sa.Column('appointment_id', sa.Integer(), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('CURRENT_TIMESTAMP'),
            nullable=False,
        ),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['appointment_id'],
            ['appointments.id'],
            name='fk_idempotency_keys_appointment_id',
            ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['clinic_id'],
            ['clinics.id'],
            name='fk_idempotency_keys_clinic_id',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('clinic_id', 'idempotency_key', name='uq_idempotency_keys_clinic_key'),
    )
    op.create_index(
        'ix_idempotency_keys_expires_at',
        'idempotency_keys',
        ['expires_at'],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade integration tables and clinic webhook columns."""
    op.drop_index('ix_idempotency_keys_expires_at', table_name='idempotency_keys')
    op.drop_table('idempotency_keys')
    op.drop_index('ix_api_keys_clinic_id_is_active', table_name='api_keys')
    op.drop_table('api_keys')

    op.drop_column('clinics', 'webhook_last_succeeded_at')
    op.drop_column('clinics', 'webhook_last_attempted_at')
    op.drop_column('clinics', 'webhook_last_error')
    op.drop_column('clinics', 'webhook_last_status_code')
    op.drop_column('clinics', 'webhook_enabled')
    op.drop_column('clinics', 'webhook_secret_encrypted')
    op.drop_column('clinics', 'webhook_url')

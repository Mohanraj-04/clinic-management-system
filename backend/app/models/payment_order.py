from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PaymentOrderStatus(StrEnum):
    """Lifecycle states for a Razorpay TEST MODE payment order."""

    CREATED = "created"
    PAID = "paid"
    FAILED = "failed"


class PaymentOrder(Base):
    """Associates a clinic appointment with a Razorpay TEST MODE order (no card data stored)."""

    __tablename__ = "payment_orders"
    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="ck_payment_orders_amount_positive"),
        CheckConstraint(
            "status IN ('created', 'paid', 'failed')",
            name="ck_payment_orders_status",
        ),
        Index("ix_payment_orders_appointment_id", "appointment_id"),
        Index("ix_payment_orders_clinic_id_status", "clinic_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_payment_orders_clinic_id", ondelete="RESTRICT"),
        nullable=False,
    )
    appointment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("appointments.id", name="fk_payment_orders_appointment_id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="razorpay",
        server_default=text("'razorpay'"),
    )
    provider_order_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    provider_payment_id: Mapped[str | None] = mapped_column(
        String(100), nullable=True, unique=True
    )
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    receipt: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=PaymentOrderStatus.CREATED.value,
        server_default=text("'created'"),
    )
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", name="fk_payment_orders_created_by_user_id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class PaymentWebhookEvent(Base):
    """Idempotency ledger deduplicating verified payment gateway webhook deliveries."""

    __tablename__ = "payment_webhook_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_payment_webhook_events_clinic_id", ondelete="SET NULL"),
        nullable=True,
    )
    provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="razorpay",
        server_default=text("'razorpay'"),
    )
    event_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_order_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

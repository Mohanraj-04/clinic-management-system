from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IdempotencyKey(Base):
    """Stores canonical idempotent integration responses scoped per clinic."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint(
            "clinic_id",
            "idempotency_key",
            name="uq_idempotency_keys_clinic_key",
        ),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "clinics.id", name="fk_idempotency_keys_clinic_id", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[str] = mapped_column(Text, nullable=False)
    appointment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "appointments.id",
            name="fk_idempotency_keys_appointment_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    def __repr__(self) -> str:
        return (
            f"<IdempotencyKey(id={self.id!r}, clinic_id={self.clinic_id!r}, "
            f"appointment_id={self.appointment_id!r})>"
        )

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic


class Patient(Base):
    """Represents a clinic-scoped patient record.

    `shared_phone_authorized_*` columns record latest shared-phone authorization
    provenance on creation/re-assignment (not a complete append-only audit history).
    """

    __tablename__ = "patients"
    __table_args__ = (
        Index("ix_patients_clinic_id_is_active", "clinic_id", "is_active"),
        Index("ix_patients_clinic_active_phone_e164", "clinic_id", "is_active", "phone_e164"),
        Index("ix_patients_clinic_active_phone_digits", "clinic_id", "is_active", "phone_digits"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_patients_clinic_id", ondelete="RESTRICT"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True)
    phone_digits: Mapped[str | None] = mapped_column(String(20), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    shared_phone_authorized_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", name="fk_patients_shared_phone_user_id", ondelete="SET NULL"),
        nullable=True,
    )
    shared_phone_authorized_by_api_key_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("api_keys.id", name="fk_patients_shared_phone_api_key_id", ondelete="SET NULL"),
        nullable=True,
    )
    shared_phone_authorized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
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

    clinic: Mapped["Clinic"] = relationship()

    def __repr__(self) -> str:
        return (
            f"<Patient(id={self.id!r}, clinic_id={self.clinic_id!r}, "
            f"is_active={self.is_active!r})>"
        )

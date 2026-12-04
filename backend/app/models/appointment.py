from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.patient import Patient
    from app.models.user import User


class AppointmentStatus(StrEnum):
    """Lifecycle states for a scheduled clinic appointment."""

    SCHEDULED = "scheduled"
    CONFIRMED = "confirmed"
    CHECKED_IN = "checked_in"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


BLOCKING_APPOINTMENT_STATUSES: tuple[str, ...] = (
    AppointmentStatus.SCHEDULED.value,
    AppointmentStatus.CONFIRMED.value,
    AppointmentStatus.CHECKED_IN.value,
    AppointmentStatus.COMPLETED.value,
)


class Appointment(Base):
    """Represents a clinic-scoped appointment between a patient and a doctor."""

    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(
            "starts_at < ends_at",
            name="ck_appointments_time_order",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'confirmed', 'checked_in', 'completed', 'cancelled', 'no_show')",
            name="ck_appointments_status",
        ),
        Index(
            "ix_appointments_doctor_status_times",
            "doctor_id",
            "status",
            "starts_at",
            "ends_at",
        ),
        Index(
            "ix_appointments_clinic_starts_at",
            "clinic_id",
            "starts_at",
        ),
        Index("ix_appointments_patient_id", "patient_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_appointments_clinic_id", ondelete="RESTRICT"),
        nullable=False,
    )
    patient_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "patients.id", name="fk_appointments_patient_id", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    doctor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("doctors.id", name="fk_appointments_doctor_id", ondelete="RESTRICT"),
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=AppointmentStatus.SCHEDULED.value,
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_appointments_created_by_user_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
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
    patient: Mapped["Patient"] = relationship()
    doctor: Mapped["Doctor"] = relationship()
    created_by_user: Mapped["User"] = relationship()

    @validates("status")
    def _validate_status(self, key: str, value: AppointmentStatus | str) -> str:
        if not isinstance(value, str):
            raise ValueError("Invalid appointment status.")
        return AppointmentStatus(value).value

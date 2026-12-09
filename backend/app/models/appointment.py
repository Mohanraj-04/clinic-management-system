from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.api_key import ApiKey
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor
    from app.models.patient import Patient
    from app.models.user import User


class AppointmentStatus(StrEnum):
    """Lifecycle states for a scheduled or walk-in clinic appointment."""

    BOOKED = "booked"
    CHECKED_IN = "checked_in"
    IN_CONSULTATION = "in_consultation"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class AppointmentSource(StrEnum):
    """Channel through which an appointment was booked."""

    DASHBOARD = "dashboard"
    WALK_IN = "walk_in"
    WHATSAPP = "whatsapp"


class PaymentStatus(StrEnum):
    """Payment collection state for an appointment consultation fee."""

    UNPAID = "unpaid"
    PAID = "paid"


class PaymentMode(StrEnum):
    """Recorded consultation fee payment method."""

    NONE = "none"
    UPI = "upi"
    CASH = "cash"
    CARD = "card"
    RAZORPAY = "razorpay"


BLOCKING_APPOINTMENT_STATUSES: tuple[str, ...] = (
    AppointmentStatus.BOOKED.value,
    AppointmentStatus.CHECKED_IN.value,
    AppointmentStatus.IN_CONSULTATION.value,
    AppointmentStatus.COMPLETED.value,
)


class Appointment(Base):
    """Represents a clinic-scoped appointment with OPD queue token & fee tracking."""

    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(
            "starts_at < ends_at",
            name="ck_appointments_time_order",
        ),
        CheckConstraint(
            "status IN ('booked', 'checked_in', 'in_consultation', 'completed', 'cancelled', 'no_show')",
            name="ck_appointments_status",
        ),
        CheckConstraint(
            "source IN ('dashboard', 'walk_in', 'whatsapp')",
            name="ck_appointments_source",
        ),
        CheckConstraint(
            "fee_amount >= 0",
            name="ck_appointments_fee_non_negative",
        ),
        CheckConstraint(
            "payment_status IN ('unpaid', 'paid')",
            name="ck_appointments_payment_status",
        ),
        CheckConstraint(
            "payment_mode IN ('upi', 'cash', 'card', 'razorpay', 'none')",
            name="ck_appointments_payment_mode",
        ),
        CheckConstraint(
            "(payment_status = 'unpaid' AND payment_mode = 'none') "
            "OR (payment_status = 'paid' AND payment_mode IN ('upi', 'cash', 'card', 'razorpay'))",
            name="ck_appointments_payment_consistency",
        ),
        UniqueConstraint(
            "clinic_id",
            "doctor_id",
            "service_date",
            "token_number",
            name="uq_appointments_doctor_date_token",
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
        Index(
            "ix_appointments_clinic_service_date",
            "clinic_id",
            "service_date",
            "token_number",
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
        default=AppointmentStatus.BOOKED.value,
    )
    token_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    service_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=AppointmentSource.DASHBOARD.value,
        server_default=text("'dashboard'"),
    )
    fee_amount: Mapped[Decimal] = mapped_column(
        Numeric(10, 2, asdecimal=True),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("'0.00'"),
    )
    payment_status: Mapped[str] = mapped_column(
        String(12),
        nullable=False,
        default=PaymentStatus.UNPAID.value,
        server_default=text("'unpaid'"),
    )
    payment_mode: Mapped[str] = mapped_column(
        String(12),
        nullable=False,
        default=PaymentMode.NONE.value,
        server_default=text("'none'"),
    )
    payment_collected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    payment_collected_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_appointments_payment_collected_by_user_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_appointments_created_by_user_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    created_by_api_key_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "api_keys.id",
            name="fk_appointments_created_by_api_key_id",
            ondelete="SET NULL",
        ),
        nullable=True,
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
    created_by_user: Mapped["User | None"] = relationship(
        foreign_keys=[created_by_user_id]
    )
    created_by_api_key: Mapped["ApiKey | None"] = relationship(
        foreign_keys=[created_by_api_key_id]
    )
    payment_collected_by_user: Mapped["User | None"] = relationship(
        foreign_keys=[payment_collected_by_user_id]
    )

    @validates("status")
    def _validate_status(self, key: str, value: AppointmentStatus | str) -> str:
        if not isinstance(value, str):
            raise ValueError("Invalid appointment status.")
        return AppointmentStatus(value).value

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppointmentTokenCounter(Base):
    """Per-(clinic, doctor, clinic-local service_date) atomic queue token sequence."""

    __tablename__ = "appointment_token_counters"
    __table_args__ = (
        UniqueConstraint(
            "clinic_id",
            "doctor_id",
            "service_date",
            name="uq_appointment_token_counters_scope",
        ),
        CheckConstraint(
            "last_token_number >= 0",
            name="ck_appointment_token_counters_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "clinics.id",
            name="fk_appointment_token_counters_clinic_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    doctor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "doctors.id",
            name="fk_appointment_token_counters_doctor_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    service_date: Mapped[date] = mapped_column(Date, nullable=False)
    last_token_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )

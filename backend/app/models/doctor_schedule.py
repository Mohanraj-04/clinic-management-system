from datetime import date, datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Time,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic
    from app.models.doctor import Doctor


class DoctorAvailability(Base):
    """Weekly recurring working hours period for a clinic doctor (clinic-local wall-clock time)."""

    __tablename__ = "doctor_availabilities"
    __table_args__ = (
        CheckConstraint(
            "day_of_week >= 0 AND day_of_week <= 6",
            name="ck_doctor_availabilities_day_range",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_doctor_availabilities_time_order",
        ),
        Index(
            "ix_doctor_availabilities_doctor_day_active",
            "doctor_id",
            "day_of_week",
            "is_active",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "clinics.id",
            name="fk_doctor_availabilities_clinic_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    doctor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "doctors.id",
            name="fk_doctor_availabilities_doctor_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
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
    doctor: Mapped["Doctor"] = relationship()


class DoctorTimeOff(Base):
    """Full-day or multi-day leave window for a clinic doctor (clinic-local dates)."""

    __tablename__ = "doctor_time_off"
    __table_args__ = (
        CheckConstraint(
            "start_date <= end_date",
            name="ck_doctor_time_off_date_order",
        ),
        Index(
            "ix_doctor_time_off_doctor_dates_active",
            "doctor_id",
            "is_active",
            "start_date",
            "end_date",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "clinics.id",
            name="fk_doctor_time_off_clinic_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    doctor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "doctors.id",
            name="fk_doctor_time_off_doctor_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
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
    doctor: Mapped["Doctor"] = relationship()

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic
    from app.models.clinic_membership import ClinicMembership


class Doctor(Base):
    """Represents a clinic-scoped doctor profile linked to a doctor membership."""

    __tablename__ = "doctors"
    __table_args__ = (
        UniqueConstraint(
            "clinic_membership_id",
            name="uq_doctors_clinic_membership_id",
        ),
        CheckConstraint(
            "consultation_duration_minutes >= 5 AND consultation_duration_minutes <= 480",
            name="ck_doctors_duration_range",
        ),
        Index("ix_doctors_clinic_id_is_active", "clinic_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_doctors_clinic_id", ondelete="RESTRICT"),
        nullable=False,
    )
    clinic_membership_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "clinic_memberships.id",
            name="fk_doctors_clinic_membership_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    specialty: Mapped[str | None] = mapped_column(String(150), nullable=True)
    consultation_duration_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=30,
        server_default=text("30"),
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
    membership: Mapped["ClinicMembership"] = relationship()

    def __repr__(self) -> str:
        return (
            f"<Doctor(id={self.id!r}, clinic_id={self.clinic_id!r}, "
            f"clinic_membership_id={self.clinic_membership_id!r}, "
            f"is_active={self.is_active!r})>"
        )

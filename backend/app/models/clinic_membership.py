from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic
    from app.models.user import User


class ClinicRole(StrEnum):
    """Allowed membership roles for a user within a clinic."""

    OWNER = "owner"
    ADMIN = "admin"
    DOCTOR = "doctor"
    RECEPTIONIST = "receptionist"


class ClinicMembership(Base):
    """Associates a User with a Clinic and assigns a clinic-scoped role."""

    __tablename__ = "clinic_memberships"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "clinic_id",
            name="uq_clinic_memberships_user_clinic",
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'doctor', 'receptionist')",
            name="ck_clinic_memberships_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", name="fk_clinic_memberships_user_id", ondelete="CASCADE"),
        nullable=False,
    )
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_clinic_memberships_clinic_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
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

    user: Mapped["User"] = relationship()
    clinic: Mapped["Clinic"] = relationship()

    @validates("role")
    def _validate_role(self, key: str, value: ClinicRole | str) -> str:
        if not isinstance(value, str):
            raise ValueError("Invalid clinic role.")
        return ClinicRole(value).value

    def __repr__(self) -> str:
        return (
            f"<ClinicMembership(id={self.id!r}, user_id={self.user_id!r}, "
            f"clinic_id={self.clinic_id!r}, role={self.role!r}, "
            f"is_active={self.is_active!r})>"
        )

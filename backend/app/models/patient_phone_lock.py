from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PatientPhoneLock(Base):
    """Per-clinic coordination lock row preventing concurrent duplicate walk-in patients."""

    __tablename__ = "patient_phone_locks"

    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_patient_phone_locks_clinic_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    phone_key: Mapped[str] = mapped_column(String(28), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

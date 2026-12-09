from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.clinic import Clinic
    from app.models.user import User


class ApiKeyScope(StrEnum):
    """Operation scopes permitted for clinic API keys."""

    AVAILABILITY_READ = "availability:read"
    PATIENTS_READ = "patients:read"
    PATIENTS_WRITE = "patients:write"
    APPOINTMENTS_READ = "appointments:read"
    APPOINTMENTS_WRITE = "appointments:write"


DEFAULT_INTEGRATION_SCOPES: tuple[str, ...] = (
    ApiKeyScope.AVAILABILITY_READ.value,
    ApiKeyScope.PATIENTS_READ.value,
    ApiKeyScope.PATIENTS_WRITE.value,
    ApiKeyScope.APPOINTMENTS_READ.value,
    ApiKeyScope.APPOINTMENTS_WRITE.value,
)


class ApiKey(Base):
    """Clinic-scoped API key for external workflow integrations (e.g. n8n)."""

    __tablename__ = "api_keys"
    __table_args__ = (
        Index("ix_api_keys_clinic_id_is_active", "clinic_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clinic_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("clinics.id", name="fk_api_keys_clinic_id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    scopes: Mapped[str] = mapped_column(String(500), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "users.id",
            name="fk_api_keys_created_by_user_id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
    )

    clinic: Mapped["Clinic"] = relationship()
    created_by_user: Mapped["User | None"] = relationship()

    def scope_set(self) -> frozenset[str]:
        """Parse comma-delimited scopes stored on the key."""
        return frozenset(
            item.strip() for item in (self.scopes or "").split(",") if item.strip()
        )

    def __repr__(self) -> str:
        return (
            f"<ApiKey(id={self.id!r}, clinic_id={self.clinic_id!r}, "
            f"prefix={self.key_prefix!r}, is_active={self.is_active!r})>"
        )

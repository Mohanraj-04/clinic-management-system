"""Reusable FastAPI request dependencies."""

from app.dependencies.auth import get_current_user
from app.dependencies.clinic import (
    get_current_clinic_membership,
    require_clinic_roles,
)

__all__ = [
    "get_current_clinic_membership",
    "get_current_user",
    "require_clinic_roles",
]

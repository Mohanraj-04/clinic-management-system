"""Reusable FastAPI request dependencies."""

from app.dependencies.auth import get_current_user
from app.dependencies.clinic import (
    get_current_clinic_membership,
    require_clinic_roles,
)
from app.dependencies.integration import (
    get_current_clinic_from_api_key,
    require_api_key_scopes,
)

__all__ = [
    "get_current_clinic_from_api_key",
    "get_current_clinic_membership",
    "get_current_user",
    "require_api_key_scopes",
    "require_clinic_roles",
]

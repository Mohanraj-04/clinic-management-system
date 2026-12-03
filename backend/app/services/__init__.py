"""Business logic and persistence services."""

from app.services.clinic_membership_service import (
    ClinicMembershipNotFoundError,
    InactiveClinicError,
    InactiveClinicMembershipError,
    get_active_clinic_membership,
    get_clinic_membership,
)
from app.services.clinic_service import (
    DuplicateClinicSlugError,
    create_clinic_with_owner,
    deactivate_clinic,
    update_clinic,
)
from app.services.user_service import (
    DuplicateEmailError,
    InactiveUserError,
    InvalidCredentialsError,
    authenticate_user,
    get_user_by_id,
    register_user,
)

__all__ = [
    "ClinicMembershipNotFoundError",
    "DuplicateClinicSlugError",
    "DuplicateEmailError",
    "InactiveClinicError",
    "InactiveClinicMembershipError",
    "InactiveUserError",
    "InvalidCredentialsError",
    "authenticate_user",
    "create_clinic_with_owner",
    "deactivate_clinic",
    "get_active_clinic_membership",
    "get_clinic_membership",
    "get_user_by_id",
    "register_user",
    "update_clinic",
]

from collections.abc import Callable

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.api_key import ApiKey, ApiKeyScope
from app.services.clinic_membership_service import InactiveClinicError
from app.services.integration_service import (
    InvalidApiKeyError,
    authenticate_clinic_api_key,
)

api_key_header_scheme = APIKeyHeader(name="X-Clinic-API-Key", auto_error=False)


def get_current_clinic_from_api_key(
    raw_api_key: str | None = Security(api_key_header_scheme),
    db: Session = Depends(get_db),
) -> ApiKey:
    """Authenticate external integration callers via `X-Clinic-API-Key` header."""
    try:
        return authenticate_clinic_api_key(db, raw_api_key)
    except InvalidApiKeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except InactiveClinicError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


def require_api_key_scopes(*required_scopes: ApiKeyScope) -> Callable[..., ApiKey]:
    """Enforce required scopes on the authenticated clinic API key."""
    expected = frozenset(scope.value for scope in required_scopes)

    def _check_scopes(
        api_key: ApiKey = Depends(get_current_clinic_from_api_key),
    ) -> ApiKey:
        granted = api_key.scope_set()
        if not expected.issubset(granted):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="API key does not include required integration scopes.",
            )
        return api_key

    return _check_scopes

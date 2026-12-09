from fastapi import APIRouter, Response, status

from app.core.config import settings
from app.db.session import check_db_connection

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    status_code=status.HTTP_200_OK,
    summary="API liveness probe",
)
def health_check() -> dict[str, str]:
    """Return basic API liveness status."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.app_env,
    }


@router.get(
    "/health/db",
    summary="Database connectivity check",
    responses={
        503: {
            "description": "Configured database is unreachable or misconfigured.",
            "content": {
                "application/json": {
                    "example": {
                        "status": "error",
                        "database": "unavailable",
                        "detail": "Database connection failed.",
                    }
                }
            },
        }
    },
)
def database_health_check(response: Response) -> dict[str, str]:
    """Safely check connectivity to the configured SQL database."""
    is_connected, message = check_db_connection()
    if not is_connected:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "error",
            "database": "unavailable",
            "detail": message,
        }

    return {
        "status": "ok",
        "database": "connected",
        "detail": message,
    }

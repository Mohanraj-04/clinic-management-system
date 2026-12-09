import logging

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.routers.appointments import router as appointments_router
from app.routers.auth import router as auth_router
from app.routers.clinic_members import router as clinic_members_router
from app.routers.clinics import router as clinics_router
from app.routers.doctor_schedules import router as doctor_schedules_router
from app.routers.doctors import router as doctors_router
from app.routers.health import router as health_router
from app.routers.integrations_admin import router as integrations_admin_router
from app.routers.integrations_public import router as integrations_public_router
from app.routers.patients import router as patients_router
from app.routers.payments import clinic_payments_router, webhook_payments_router

logger = logging.getLogger(__name__)


class _RequestSizeLimitMiddleware:
    """Pure ASGI middleware rejecting requests larger than max_body_bytes with 413."""

    def __init__(self, app, max_body_bytes: int | None = None) -> None:
        self.app = app
        self._explicit_max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_body_bytes = (
            self._explicit_max_body_bytes
            if self._explicit_max_body_bytes is not None
            else settings.request_max_body_bytes
        )

        headers = dict(scope.get("headers", ()))
        content_length_raw = headers.get(b"content-length")
        if content_length_raw is not None:
            try:
                content_length = int(content_length_raw.decode("ascii"))
            except ValueError:
                content_length = -1
            if content_length > max_body_bytes:
                response = JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content={"detail": "Request payload is too large."},
                )
                await response(scope, receive, send)
                return

        received_bytes = 0

        async def _limited_receive():
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > max_body_bytes:
                    raise _PayloadTooLargeError()
            return message

        try:
            await self.app(scope, _limited_receive, send)
        except _PayloadTooLargeError:
            response = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Request payload is too large."},
            )
            await response(scope, receive, send)


class _PayloadTooLargeError(Exception):
    """Internal sentinel raised when streamed request body exceeds limit."""


_OPENAPI_DESCRIPTION = """
**Valoxis Clinic OS** is a multi-tenant B2B outpatient clinic operations backend built with FastAPI, SQLAlchemy 2, Alembic, and Pytest.

### Authentication Modes
1. **Staff & User Routes (JWT Bearer)**: Register via `POST /api/v1/auth/register` or sign in via `POST /api/v1/auth/login`, then click **Authorize** and paste your `access_token` (`Bearer <token>`).
2. **External Automation / n8n Routes (`X-Clinic-API-Key`)**: Manage clinic-scoped `vx_live_*` API keys under `/api/v1/clinics/{clinic_id}/api-keys`, then authorize external calls under `/api/v1/integrations/*` using the `X-Clinic-API-Key` header and an `Idempotency-Key` header for booking retries.

### Portfolio & Safety Notice
- All Razorpay endpoints operate strictly in **TEST MODE (`rzp_test_*`)** (`rzp_live_*` keys are blocked).
- Demo seed accounts use strictly fictional `.example` identities (`python -m app.seed_demo --confirm-demo`).
""".strip()

_OPENAPI_TAGS = [
    {"name": "Health", "description": "API liveness and configured database connectivity checks."},
    {"name": "Auth", "description": "User registration, Argon2 credential verification, JWT login, and profile lookup."},
    {"name": "Clinics", "description": "Multi-tenant clinic creation, timezone & country-code configuration, and soft deactivation."},
    {"name": "Clinic Members", "description": "Clinic-scoped staff memberships and RBAC role management (`owner`, `admin`, `doctor`, `receptionist`)."},
    {"name": "Patients", "description": "Clinic-scoped patient directory, phone normalization, shared-family phone locks, and indexed prefix search."},
    {"name": "Doctors", "description": "Clinic doctor profiles and consultation duration configuration."},
    {"name": "Doctor Availability", "description": "Weekly clinic-local working hours and time-off management."},
    {"name": "Appointments", "description": "Concurrent-safe booking, OPD walk-ins, atomic queue token allocation, state transitions, and fee collection."},
    {"name": "Payments", "description": "Razorpay TEST MODE order creation, Checkout signature verification, and raw-body webhook reconciliation."},
    {"name": "Clinic Integrations", "description": "Clinic-scoped API key lifecycle (`vx_live_*`) and encrypted outbound HMAC webhook management."},
    {"name": "External Integrations", "description": "n8n / WhatsApp-ready endpoints secured by `X-Clinic-API-Key` and `Idempotency-Key`."},
]


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    expose_docs = not settings.is_production or settings.enable_api_docs_in_prod
    application = FastAPI(
        title=settings.app_name,
        description=_OPENAPI_DESCRIPTION,
        openapi_tags=_OPENAPI_TAGS,
        swagger_ui_parameters={"persistAuthorization": True},
        debug=settings.app_debug,
        version="0.1.0",
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )

    @application.middleware("http")
    async def _security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        if request.url.path.startswith("/api/v1/auth"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        if settings.is_production:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    @application.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception):
        logger.error(
            "Unhandled %s on %s %s",
            type(exc).__name__,
            request.method,
            request.url.path,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error."},
        )

    application.add_middleware(_RequestSizeLimitMiddleware)

    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Clinic-API-Key",
                "Idempotency-Key",
            ],
        )
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(clinics_router, prefix="/api/v1")
    application.include_router(clinic_members_router, prefix="/api/v1")
    application.include_router(integrations_admin_router, prefix="/api/v1")
    application.include_router(integrations_public_router, prefix="/api/v1")
    application.include_router(patients_router, prefix="/api/v1")
    application.include_router(doctors_router, prefix="/api/v1")
    application.include_router(doctor_schedules_router, prefix="/api/v1")
    application.include_router(appointments_router, prefix="/api/v1")
    application.include_router(clinic_payments_router, prefix="/api/v1")
    application.include_router(webhook_payments_router, prefix="/api/v1")
    return application


app = create_app()

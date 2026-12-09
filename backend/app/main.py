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


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    expose_docs = not settings.is_production or settings.enable_api_docs_in_prod
    application = FastAPI(
        title=settings.app_name,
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

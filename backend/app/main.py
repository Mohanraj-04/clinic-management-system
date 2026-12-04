from fastapi import FastAPI

from app.core.config import settings
from app.routers.appointments import router as appointments_router
from app.routers.auth import router as auth_router
from app.routers.clinic_members import router as clinic_members_router
from app.routers.clinics import router as clinics_router
from app.routers.doctor_schedules import router as doctor_schedules_router
from app.routers.doctors import router as doctors_router
from app.routers.health import router as health_router
from app.routers.patients import router as patients_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(
        title=settings.app_name,
        debug=settings.app_debug,
        version="0.1.0",
    )
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(clinics_router, prefix="/api/v1")
    application.include_router(clinic_members_router, prefix="/api/v1")
    application.include_router(patients_router, prefix="/api/v1")
    application.include_router(doctors_router, prefix="/api/v1")
    application.include_router(doctor_schedules_router, prefix="/api/v1")
    application.include_router(appointments_router, prefix="/api/v1")
    return application


app = create_app()

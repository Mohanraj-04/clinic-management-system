from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.db.session import get_db
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_access_token_expire_minutes", 30)

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    cfg = Config(str(ALEMBIC_INI))
    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")

    testing_session_local = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        engine.dispose()


def test_mvp_end_to_end_clinic_workflow_and_openapi_schema(client: TestClient) -> None:
    # 1. Register owner & doctor accounts.
    owner_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner.mvp@clinic.example",
            "full_name": "MVP Owner",
            "password": "OwnerPassword123!",
        },
    )
    assert owner_reg.status_code == 201

    doc_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "doctor.mvp@clinic.example",
            "full_name": "Dr. MVP",
            "password": "DoctorPassword123!",
        },
    )
    assert doc_reg.status_code == 201

    # 2. Login as owner.
    owner_login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "owner.mvp@clinic.example",
            "password": "OwnerPassword123!",
        },
    )
    assert owner_login.status_code == 200
    owner_headers = {"Authorization": f"Bearer {owner_login.json()['access_token']}"}

    # 3. Create clinic (defaults to Asia/Kolkata).
    clinic_resp = client.post(
        "/api/v1/clinics",
        headers=owner_headers,
        json={"name": "Sunrise Clinic", "slug": "Sunrise-Clinic"},
    )
    assert clinic_resp.status_code == 201
    assert clinic_resp.json()["timezone"] == "Asia/Kolkata"
    clinic_id = clinic_resp.json()["id"]

    # 4. Add doctor membership.
    member_resp = client.post(
        f"/api/v1/clinics/{clinic_id}/members",
        headers=owner_headers,
        json={"email": "doctor.mvp@clinic.example", "role": "doctor"},
    )
    assert member_resp.status_code == 201
    doc_membership_id = member_resp.json()["id"]

    # 5. Create doctor profile.
    doctor_resp = client.post(
        f"/api/v1/clinics/{clinic_id}/doctors",
        headers=owner_headers,
        json={
            "clinic_membership_id": doc_membership_id,
            "specialty": "General Medicine",
            "consultation_duration_minutes": 30,
        },
    )
    assert doctor_resp.status_code == 201
    doctor_id = doctor_resp.json()["id"]

    # 6. Configure weekly availability (Monday 09:00-17:00 UTC).
    avail_resp = client.put(
        f"/api/v1/clinics/{clinic_id}/doctors/{doctor_id}/availability",
        headers=owner_headers,
        json={
            "periods": [
                {"day_of_week": 0, "start_time": "09:00:00", "end_time": "17:00:00"}
            ]
        },
    )
    assert avail_resp.status_code == 200

    # 7. Create patient.
    patient_resp = client.post(
        f"/api/v1/clinics/{clinic_id}/patients",
        headers=owner_headers,
        json={
            "full_name": "Patient Demo",
            "email": "patient.demo@example.com",
            "phone": "+1 555 010 9999",
        },
    )
    assert patient_resp.status_code == 201
    patient_id = patient_resp.json()["id"]

    # 8. Book appointment on a future Monday at 10:00-10:30 IST (+05:30).
    ist = timezone(timedelta(hours=5, minutes=30))
    today = datetime.now(ist).date()
    days_to_mon = (0 - today.weekday()) % 7 or 7
    future_monday = today + timedelta(days=days_to_mon + 7)
    starts_at = datetime.combine(future_monday, time(10, 0), tzinfo=ist)
    ends_at = datetime.combine(future_monday, time(10, 30), tzinfo=ist)

    appt_resp = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments",
        headers=owner_headers,
        json={
            "patient_id": patient_id,
            "doctor_id": doctor_id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "reason": "Routine consultation",
        },
    )
    assert appt_resp.status_code == 201
    appt_id = appt_resp.json()["id"]

    # 9. Retrieve appointment.
    get_appt = client.get(
        f"/api/v1/clinics/{clinic_id}/appointments/{appt_id}",
        headers=owner_headers,
    )
    assert get_appt.status_code == 200
    assert get_appt.json()["status"] == "booked"
    assert get_appt.json()["token_number"] == 1

    # 10. Cancel appointment.
    cancel_appt = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/{appt_id}/cancel",
        headers=owner_headers,
    )
    assert cancel_appt.status_code == 200
    assert cancel_appt.json()["status"] == "cancelled"

    # 11. Verify OpenAPI schema exposes all MVP endpoints.
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = set(openapi.json()["paths"].keys())
    expected_paths = {
        "/api/v1/health",
        "/api/v1/health/db",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/me",
        "/api/v1/clinics",
        "/api/v1/clinics/{clinic_id}",
        "/api/v1/clinics/{clinic_id}/deactivate",
        "/api/v1/clinics/{clinic_id}/members",
        "/api/v1/clinics/{clinic_id}/members/{membership_id}",
        "/api/v1/clinics/{clinic_id}/members/{membership_id}/deactivate",
        "/api/v1/clinics/{clinic_id}/patients",
        "/api/v1/clinics/{clinic_id}/patients/{patient_id}",
        "/api/v1/clinics/{clinic_id}/patients/{patient_id}/deactivate",
        "/api/v1/clinics/{clinic_id}/doctors",
        "/api/v1/clinics/{clinic_id}/doctors/{doctor_id}",
        "/api/v1/clinics/{clinic_id}/doctors/{doctor_id}/deactivate",
        "/api/v1/clinics/{clinic_id}/doctors/{doctor_id}/availability",
        "/api/v1/clinics/{clinic_id}/doctors/{doctor_id}/time-off",
        "/api/v1/clinics/{clinic_id}/doctors/{doctor_id}/time-off/{time_off_id}",
        "/api/v1/clinics/{clinic_id}/integrations",
        "/api/v1/clinics/{clinic_id}/api-keys",
        "/api/v1/clinics/{clinic_id}/api-keys/{key_id}",
        "/api/v1/clinics/{clinic_id}/api-keys/{key_id}/rotate",
        "/api/v1/clinics/{clinic_id}/webhook",
        "/api/v1/clinics/{clinic_id}/webhook/test",
        "/api/v1/integrations/availability",
        "/api/v1/integrations/patients/by-phone",
        "/api/v1/integrations/patients",
        "/api/v1/integrations/appointments",
        "/api/v1/integrations/appointments/{appointment_id}",
        "/api/v1/integrations/appointments/{appointment_id}/cancel",
        "/api/v1/clinics/{clinic_id}/appointments",
        "/api/v1/clinics/{clinic_id}/appointments/queue/today",
        "/api/v1/clinics/{clinic_id}/appointments/walk-in",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/cancel",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/status",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/check-in",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/start-consultation",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/complete",
        "/api/v1/clinics/{clinic_id}/appointments/{appointment_id}/collect-payment",
    }
    assert expected_paths.issubset(paths)

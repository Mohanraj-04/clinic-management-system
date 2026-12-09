from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.backfill_patient_phones import backfill_patient_phones
from app.core.config import Settings, settings
from app.core.phone import normalize_phone, phones_match
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models import (
    ApiKeyScope,
    Appointment,
    AppointmentStatus,
    Clinic,
    ClinicMembership,
    ClinicRole,
    Doctor,
    DoctorAvailability,
    Patient,
    PaymentMode,
    PaymentOrder,
    PaymentOrderStatus,
    PaymentStatus,
    User,
)
from app.services import appointment_service, integration_service, patient_service, payment_service

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"
TEST_ENC_KEY = "synthetic-fernet-seed-for-valoxis-tests"


def _create_sqlite_engine_with_fk():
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

    return engine


@pytest.fixture
def db_session_factory(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_access_token_expire_minutes", 30)
    monkeypatch.setattr(settings, "integration_encryption_key", TEST_ENC_KEY)
    monkeypatch.setattr(settings, "integration_rate_limit_requests", 50)
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_synthetic123456")
    monkeypatch.setattr(settings, "razorpay_key_secret", "synthetic_razorpay_secret_key")
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "synthetic_webhook_secret")

    engine = _create_sqlite_engine_with_fk()
    cfg = Config(str(ALEMBIC_INI))
    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")

    testing_session_local = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def override_get_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield testing_session_local
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture
def client(db_session_factory) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def _auth_header(user_id: int) -> dict[str, str]:
    token = create_access_token(
        subject=str(user_id),
        expires_delta=timedelta(minutes=30),
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_clinic(db, *, suffix: str = "a", default_country_code: str | None = "IN"):
    owner = User(
        email=f"owner-{suffix}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name="Clinic Owner",
        is_active=True,
    )
    receptionist = User(
        email=f"recep-{suffix}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name="Front Desk",
        is_active=True,
    )
    doctor_user = User(
        email=f"doc-{suffix}@example.com",
        hashed_password=hash_password("StrongPass123!"),
        full_name="Dr. Aditi Rao",
        is_active=True,
    )
    db.add_all([owner, receptionist, doctor_user])
    db.flush()

    clinic = Clinic(
        name=f"Valoxis Clinic {suffix.upper()}",
        slug=f"valoxis-{suffix}",
        timezone="Asia/Kolkata",
        default_country_code=default_country_code,
        is_active=True,
    )
    db.add(clinic)
    db.flush()

    owner_m = ClinicMembership(
        clinic_id=clinic.id,
        user_id=owner.id,
        role=ClinicRole.OWNER.value,
        is_active=True,
    )
    recep_m = ClinicMembership(
        clinic_id=clinic.id,
        user_id=receptionist.id,
        role=ClinicRole.RECEPTIONIST.value,
        is_active=True,
    )
    doc_m = ClinicMembership(
        clinic_id=clinic.id,
        user_id=doctor_user.id,
        role=ClinicRole.DOCTOR.value,
        is_active=True,
    )
    db.add_all([owner_m, recep_m, doc_m])
    db.flush()

    doctor = Doctor(
        clinic_id=clinic.id,
        clinic_membership_id=doc_m.id,
        specialty="General Medicine",
        consultation_duration_minutes=15,
        is_active=True,
    )
    db.add(doctor)
    db.flush()

    for dow in range(7):
        db.add(
            DoctorAvailability(
                clinic_id=clinic.id,
                doctor_id=doctor.id,
                day_of_week=dow,
                start_time=time(0, 0),
                end_time=time(23, 59),
                is_active=True,
            )
        )
    db.commit()
    return SimpleNamespace(
        clinic=clinic,
        owner=owner,
        receptionist=receptionist,
        doctor_user=doctor_user,
        owner_membership=owner_m,
        receptionist_membership=recep_m,
        doctor=doctor,
    )


def test_phone_normalization_vectors_and_strict_resolution_partition() -> None:
    p_e164 = normalize_phone("+91 98765-43210", default_country_code="IN")
    assert p_e164 is not None
    assert p_e164.phone_e164 == "+919876543210"
    assert p_e164.phone_digits == "919876543210"

    p_nat = normalize_phone("9876543210", default_country_code="IN")
    assert p_nat is not None
    assert p_nat.phone_e164 == "+919876543210"

    p_trunk = normalize_phone("09876543210", default_country_code="IN")
    assert p_trunk is not None
    assert p_trunk.phone_e164 == "+919876543210"

    p_bare_cc = normalize_phone("919876543210", default_country_code="IN")
    assert p_bare_cc is not None
    assert p_bare_cc.phone_e164 == "+919876543210"

    p_us = normalize_phone("(415) 555-0199", default_country_code="US")
    assert p_us is not None and p_us.phone_e164 == "+14155550199"

    p_gb = normalize_phone("+44 20 7946 0958", default_country_code="IN")
    assert p_gb is not None and p_gb.phone_e164 == "+442079460958"

    p_sg = normalize_phone("9123 4567", default_country_code="SG")
    assert p_sg is not None and p_sg.phone_e164 == "+6591234567"

    # Without explicit '+' AND default_country_code=None -> unresolved digits-only
    unresolved = normalize_phone("919876543210", default_country_code=None)
    assert unresolved is not None
    assert unresolved.phone_e164 is None
    assert unresolved.phone_digits == "919876543210"

    # Critical invariant: resolved E.164 never matches unresolved digits-only merely by digits
    assert phones_match(p_e164, p_nat) is True
    assert phones_match(p_e164, unresolved) is False
    assert phones_match(unresolved, normalize_phone("919876543210", None)) is True


def test_shared_phone_confirmation_provenance_and_role_guards(
    client: TestClient, db_session_factory
) -> None:
    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="shared")
        api_key_obj, raw_key = integration_service.create_clinic_api_key(
            db,
            actor_membership=seed.owner_membership,
            name="SharedPhoneKey",
            scopes=[
                ApiKeyScope.PATIENTS_READ,
                ApiKeyScope.PATIENTS_WRITE,
                ApiKeyScope.APPOINTMENTS_WRITE,
            ],
        )

    # First patient creates cleanly via dashboard API
    r1 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={"full_name": "Arjun Sharma", "phone": "+91 98765 43210"},
    )
    assert r1.status_code == 201
    arjun_id = r1.json()["id"]

    # Creating a second patient with the same phone requires confirmation (409 structured)
    r2 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={"full_name": "Riya Sharma", "phone": "9876543210"},
    )
    assert r2.status_code == 409
    detail = r2.json()["detail"]
    assert detail["code"] == "SHARED_PHONE_CONFIRMATION_REQUIRED"
    assert [c["id"] for c in detail["candidates"]] == [arjun_id]

    # Updating another patient to collide with Arjun's phone also returns 409 unless confirmed
    other = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={"full_name": "Temp Name", "phone": "+91 99999 00001"},
    )
    assert other.status_code == 201
    other_id = other.json()["id"]
    upd_conflict = client.patch(
        f"/api/v1/clinics/{seed.clinic.id}/patients/{other_id}",
        headers=_auth_header(seed.receptionist.id),
        json={"phone": "+919876543210"},
    )
    assert upd_conflict.status_code == 409
    assert upd_conflict.json()["detail"]["code"] == "SHARED_PHONE_CONFIRMATION_REQUIRED"

    # Doctor role cannot create/override shared phone records (403)
    doc_override = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.doctor_user.id),
        json={
            "full_name": "Riya Sharma",
            "phone": "+919876543210",
            "allow_shared_phone_create": True,
        },
    )
    assert doc_override.status_code == 403

    # Receptionist confirmation persists shared_phone_authorized_by_user_id provenance
    r2_ok = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={
            "full_name": "Riya Sharma",
            "phone": "09876543210",
            "allow_shared_phone_create": True,
        },
    )
    assert r2_ok.status_code == 201
    riya_id = r2_ok.json()["id"]

    # Integration POST /api/v1/integrations/patients records API key provenance on confirmation
    ext_conflict = client.post(
        "/api/v1/integrations/patients",
        headers={"X-Clinic-API-Key": raw_key},
        json={"full_name": "Meera Sharma", "phone": "+919876543210"},
    )
    assert ext_conflict.status_code == 409
    ext_ok = client.post(
        "/api/v1/integrations/patients",
        headers={"X-Clinic-API-Key": raw_key},
        json={
            "full_name": "Meera Sharma",
            "phone": "+919876543210",
            "allow_shared_phone_create": True,
        },
    )
    assert ext_ok.status_code == 201
    meera_id = ext_ok.json()["id"]

    with db_session_factory() as db:
        riya = db.get(Patient, riya_id)
        meera = db.get(Patient, meera_id)
        assert riya.shared_phone_authorized_by_user_id == seed.receptionist.id
        assert riya.shared_phone_authorized_at is not None
        assert meera.shared_phone_authorized_by_api_key_id == api_key_obj.id
        assert meera.shared_phone_authorized_at is not None

    # Integration /patients/by-phone returns 409 AMBIGUOUS_PHONE_MATCH; /lookup lists all matches
    amb = client.get(
        "/api/v1/integrations/patients/by-phone",
        params={"phone": "9876543210"},
        headers={"X-Clinic-API-Key": raw_key},
    )
    assert amb.status_code == 409
    assert amb.json()["detail"]["code"] == "AMBIGUOUS_PHONE_MATCH"

    bad_phone = client.get(
        "/api/v1/integrations/patients/by-phone",
        params={"phone": "invalid-phone"},
        headers={"X-Clinic-API-Key": raw_key},
    )
    assert bad_phone.status_code == 422

    lookup = client.get(
        "/api/v1/integrations/patients/lookup",
        params={"phone": "+919876543210"},
        headers={"X-Clinic-API-Key": raw_key},
    )
    assert lookup.status_code == 200
    assert len(lookup.json()["matches"]) == 3


def test_walkin_grace_window_shared_phone_disambiguation_and_explicit_id_mismatch(
    client: TestClient, db_session_factory
) -> None:
    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="walkin")
        p1 = Patient(
            clinic_id=seed.clinic.id,
            full_name="Kabir Sen",
            phone="+91 98111 22334",
            phone_e164="+919811122334",
            phone_digits="919811122334",
            is_active=True,
        )
        db.add(p1)
        db.commit()
        p1_id = p1.id

    now = datetime.now(timezone.utc)
    # 5 minutes in past -> allowed for walk-in (10m grace)
    walkin_ok = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/walk-in",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_id": p1_id,
            "starts_at": (now - timedelta(minutes=5)).isoformat(),
            "ends_at": (now + timedelta(minutes=15)).isoformat(),
        },
    )
    assert walkin_ok.status_code == 201

    # Regular booking 1 minute in the past -> rejected (422 schema rule)
    regular_past = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_id": p1_id,
            "starts_at": (now - timedelta(minutes=1)).isoformat(),
            "ends_at": (now + timedelta(minutes=14)).isoformat(),
        },
    )
    assert regular_past.status_code == 422

    # Walk-in >10m in the past -> rejected
    walkin_too_old = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/walk-in",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_id": p1_id,
            "starts_at": (now - timedelta(minutes=11)).isoformat(),
            "ends_at": (now + timedelta(minutes=5)).isoformat(),
        },
    )
    assert walkin_too_old.status_code == 409

    # Explicit patient_id with conflicting phone/name -> 409 mismatch instead of silent overwrite
    mismatch = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/walk-in",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_id": p1_id,
            "patient_phone": "+91 90000 11111",
            "starts_at": (now + timedelta(hours=1)).isoformat(),
            "ends_at": (now + timedelta(hours=1, minutes=15)).isoformat(),
        },
    )
    assert mismatch.status_code == 409

    # Shared phone walk-in with different name -> 409 -> confirm creates second family member
    fam_conflict = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/walk-in",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_full_name": "Tara Sen",
            "patient_phone": "9811122334",
            "starts_at": (now + timedelta(hours=2)).isoformat(),
            "ends_at": (now + timedelta(hours=2, minutes=15)).isoformat(),
        },
    )
    assert fam_conflict.status_code == 409
    assert fam_conflict.json()["detail"]["code"] == "PHONE_NAME_MISMATCH"

    fam_ok = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/walk-in",
        headers=_auth_header(seed.receptionist.id),
        json={
            "doctor_id": seed.doctor.id,
            "patient_full_name": "Tara Sen",
            "patient_phone": "9811122334",
            "allow_shared_phone_create": True,
            "starts_at": (now + timedelta(hours=2)).isoformat(),
            "ends_at": (now + timedelta(hours=2, minutes=15)).isoformat(),
        },
    )
    assert fam_ok.status_code == 201
    assert fam_ok.json()["patient_id"] != p1_id


def test_search_pagination_cross_clinic_escaping_rate_limit_deadlock_retry_and_backfill(
    client: TestClient, db_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        seed_a = _seed_clinic(db, suffix="srcha")
        seed_b = _seed_clinic(db, suffix="srchb")
        db.add_all(
            [
                Patient(
                    clinic_id=seed_a.clinic.id,
                    full_name="100%_Special",
                    phone="+91 98222 11111",
                    phone_e164="+919822211111",
                    phone_digits="919822211111",
                    is_active=True,
                ),
                Patient(
                    clinic_id=seed_a.clinic.id,
                    full_name="1000ZSpecial",
                    phone="+91 98222 22222",
                    phone_e164="+919822222222",
                    phone_digits="919822222222",
                    is_active=True,
                ),
                Patient(
                    clinic_id=seed_a.clinic.id,
                    full_name="100%ZPatient",
                    phone="+91 98222 33333",
                    phone_e164="+919822233333",
                    phone_digits="919822233333",
                    is_active=True,
                ),
                Patient(
                    clinic_id=seed_b.clinic.id,
                    full_name="100% Other Clinic",
                    phone="+91 98222 11111",
                    phone_e164="+919822211111",
                    phone_digits="919822211111",
                    is_active=True,
                ),
                # Legacy un-backfilled patient row
                Patient(
                    clinic_id=seed_a.clinic.id,
                    full_name="Legacy Unbackfilled",
                    phone="9876500001",
                    phone_e164=None,
                    phone_digits=None,
                    is_active=True,
                ),
            ]
        )
        db.commit()

        _, raw_key_a = integration_service.create_clinic_api_key(
            db,
            actor_membership=seed_a.owner_membership,
            name="RateLimitKey",
            scopes=[ApiKeyScope.PATIENTS_READ],
        )

    # Escapes literal '%' and '_' in prefix search and preserves clinic isolation
    srch_pct = client.get(
        f"/api/v1/clinics/{seed_a.clinic.id}/patients/search",
        params={"q": "100%"},
        headers=_auth_header(seed_a.receptionist.id),
    )
    assert srch_pct.status_code == 200
    assert srch_pct.json()["total"] == 2
    assert "1000ZSpecial" not in [i["full_name"] for i in srch_pct.json()["items"]]

    srch_under = client.get(
        f"/api/v1/clinics/{seed_a.clinic.id}/patients/search",
        params={"q": "100%_"},
        headers=_auth_header(seed_a.receptionist.id),
    )
    assert srch_under.status_code == 200
    assert srch_under.json()["total"] == 1
    assert srch_under.json()["items"][0]["full_name"] == "100%_Special"

    # Untouched list endpoint remains available as list
    lst = client.get(
        f"/api/v1/clinics/{seed_a.clinic.id}/patients",
        headers=_auth_header(seed_a.receptionist.id),
    )
    assert lst.status_code == 200
    assert isinstance(lst.json(), list) and len(lst.json()) == 4

    # Integration rate limit enforces 429 with Retry-After header
    monkeypatch.setattr(settings, "integration_rate_limit_requests", 2)
    r_ok1 = client.get(
        "/api/v1/integrations/patients/lookup",
        params={"phone": "9822211111"},
        headers={"X-Clinic-API-Key": raw_key_a},
    )
    r_ok2 = client.get(
        "/api/v1/integrations/patients/lookup",
        params={"phone": "9822211111"},
        headers={"X-Clinic-API-Key": raw_key_a},
    )
    r_429 = client.get(
        "/api/v1/integrations/patients/lookup",
        params={"phone": "9822211111"},
        headers={"X-Clinic-API-Key": raw_key_a},
    )
    assert r_ok1.status_code == 200 and r_ok2.status_code == 200
    assert r_429.status_code == 429
    assert "Retry-After" in r_429.headers

    # Resumable backfill populates phone_e164 / phone_digits without altering raw phone
    with db_session_factory() as db:
        summary1 = backfill_patient_phones(db, clinic_id=seed_a.clinic.id, batch_size=2)
        summary2 = backfill_patient_phones(db, clinic_id=seed_a.clinic.id, batch_size=2)
        assert summary1.rows_updated == 1
        assert summary1.resolved_e164 == 1
        assert summary2.rows_updated == 0
        legacy = db.scalar(
            select(Patient).where(
                Patient.clinic_id == seed_a.clinic.id,
                Patient.full_name == "Legacy Unbackfilled",
            )
        )
        assert legacy.phone == "9876500001"
        assert legacy.phone_e164 == "+919876500001"
        assert legacy.phone_digits == "919876500001"

    # Patient service deadlock 1213 retries while 1205 lock wait timeout is NOT retried
    with db_session_factory() as db:
        attempts_1213 = {"n": 0}

        def op_1213() -> str:
            attempts_1213["n"] += 1
            if attempts_1213["n"] < 2:
                raise OperationalError(
                    "UPDATE", {}, Exception(1213, "Deadlock found")
                )
            return "recovered"

        assert patient_service._execute_patient_write(db, op_1213) == "recovered"
        assert attempts_1213["n"] == 2

        attempts_1205 = {"n": 0}

        def op_1205() -> str:
            attempts_1205["n"] += 1
            raise OperationalError(
                "UPDATE", {}, Exception(1205, "Lock wait timeout exceeded")
            )

        with pytest.raises(OperationalError):
            patient_service._execute_patient_write(db, op_1205)
        assert attempts_1205["n"] == 1


def test_reschedule_locks_patient_before_appointment_and_rejects_deactivated_patient(
    db_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="lockord")
        patient = Patient(
            clinic_id=seed.clinic.id,
            full_name="Lock Order Patient",
            phone="+91 98333 44444",
            phone_e164="+919833344444",
            phone_digits="919833344444",
            is_active=True,
        )
        db.add(patient)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(hours=3)
        appt = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=patient.id,
            doctor_id=seed.doctor.id,
            starts_at=start,
            ends_at=start + timedelta(minutes=15),
            status=AppointmentStatus.BOOKED.value,
        )
        db.add(appt)
        db.commit()
        patient_id = patient.id
        appt_id = appt.id

    with db_session_factory() as db:
        locked_models: list[str] = []
        orig_scalar = db.scalar

        def spy_scalar(stmt, *args, **kwargs):
            sql = str(stmt)
            if "patients" in sql:
                locked_models.append("patient")
            elif "appointments" in sql:
                locked_models.append("appointment")
            return orig_scalar(stmt, *args, **kwargs)

        # Deactivate patient right when appointment is about to be locked during reschedule
        orig_lock_appt = appointment_service._lock_appointment_with_doctors
        deactivated_once = {"done": False}

        def simulate_concurrent_deactivation(*args, **kwargs):
            if not deactivated_once["done"]:
                deactivated_once["done"] = True
                with db_session_factory() as other_db:
                    row = other_db.get(Patient, patient_id)
                    row.is_active = False
                    other_db.commit()
            return orig_lock_appt(*args, **kwargs)

        monkeypatch.setattr(db, "scalar", spy_scalar)
        monkeypatch.setattr(
            appointment_service,
            "_lock_appointment_with_doctors",
            simulate_concurrent_deactivation,
        )

        from app.schemas.appointment import AppointmentUpdateRequest

        with pytest.raises(patient_service.InactivePatientError):
            appointment_service.update_appointment(
                db,
                actor_membership=seed.receptionist_membership,
                appointment_id=appt_id,
                payload=AppointmentUpdateRequest(
                    starts_at=start + timedelta(hours=1),
                    ends_at=start + timedelta(hours=1, minutes=15),
                ),
            )
        # First Patient row lock check occurred BEFORE Appointment row lock
        assert "patient" in locked_models
        assert "appointment" in locked_models
        assert locked_models.index("patient") < locked_models.index("appointment")


def test_razorpay_test_mode_order_verify_webhook_and_live_key_guard(
    client: TestClient, db_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Settings validator rejects rzp_live_ keys even when constructed explicitly
    with pytest.raises(ValueError, match="TEST MODE"):
        Settings(
            _env_file=None,
            razorpay_key_id="rzp_live_forbidden123",
        )

    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="rzp")
        patient = Patient(
            clinic_id=seed.clinic.id,
            full_name="Payment Patient",
            phone="+91 98444 55555",
            phone_e164="+919844455555",
            phone_digits="919844455555",
            is_active=True,
        )
        db.add(patient)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        appt_verify = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=patient.id,
            doctor_id=seed.doctor.id,
            starts_at=start,
            ends_at=start + timedelta(minutes=15),
            status=AppointmentStatus.BOOKED.value,
            fee_amount=Decimal("500.00"),
            payment_status=PaymentStatus.UNPAID.value,
            payment_mode=PaymentMode.NONE.value,
        )
        appt_wh_paid = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=patient.id,
            doctor_id=seed.doctor.id,
            starts_at=start + timedelta(hours=1),
            ends_at=start + timedelta(hours=1, minutes=15),
            status=AppointmentStatus.BOOKED.value,
            fee_amount=Decimal("600.00"),
            payment_status=PaymentStatus.UNPAID.value,
            payment_mode=PaymentMode.NONE.value,
        )
        appt_wh_fail = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=patient.id,
            doctor_id=seed.doctor.id,
            starts_at=start + timedelta(hours=2),
            ends_at=start + timedelta(hours=2, minutes=15),
            status=AppointmentStatus.BOOKED.value,
            fee_amount=Decimal("700.00"),
            payment_status=PaymentStatus.UNPAID.value,
            payment_mode=PaymentMode.NONE.value,
        )
        db.add_all([appt_verify, appt_wh_paid, appt_wh_fail])
        db.commit()
        a1_id, a2_id, a3_id = appt_verify.id, appt_wh_paid.id, appt_wh_fail.id

    order_seq = {"n": 0}

    def fake_handler(request: httpx.Request) -> httpx.Response:
        order_seq["n"] += 1
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": f"order_test_{order_seq['n']}",
                "amount": payload["amount"],
                "currency": payload["currency"],
                "receipt": payload["receipt"],
                "status": "created",
            },
        )

    real_httpx_client = httpx.Client

    def mock_httpx_client(**kwargs):
        kwargs["transport"] = httpx.MockTransport(fake_handler)
        return real_httpx_client(**kwargs)

    monkeypatch.setattr(payment_service.httpx, "Client", mock_httpx_client)

    # 1. Server-side order creation for appt 1
    ord1 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a1_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
        json={"fee_amount": "550.00"},
    )
    assert ord1.status_code == 201
    ord1_body = ord1.json()
    assert ord1_body["provider_order_id"] == "order_test_1"
    assert ord1_body["amount_paise"] == 55000
    assert ord1_body["key_id"] == "rzp_test_synthetic123456"

    # 2. Tampered verify signature -> 401
    bad_sig = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a1_id}/razorpay/verify",
        headers=_auth_header(seed.receptionist.id),
        json={
            "razorpay_order_id": "order_test_1",
            "razorpay_payment_id": "pay_test_1",
            "razorpay_signature": "deadbeef" * 8,
        },
    )
    assert bad_sig.status_code == 401

    # 3. Valid verify signature -> 200 & Appointment marked PAID + RAZORPAY
    valid_sig = payment_service.sign_razorpay_payment(
        settings.razorpay_key_secret, "order_test_1", "pay_test_1"
    )
    ok_verify = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a1_id}/razorpay/verify",
        headers=_auth_header(seed.receptionist.id),
        json={
            "razorpay_order_id": "order_test_1",
            "razorpay_payment_id": "pay_test_1",
            "razorpay_signature": valid_sig,
        },
    )
    assert ok_verify.status_code == 200
    assert ok_verify.json()["payment_status"] == "paid"
    assert ok_verify.json()["payment_mode"] == "razorpay"
    assert ok_verify.json()["fee_amount"] == "550.00"

    # Repeat verify is idempotent
    repeat_verify = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a1_id}/razorpay/verify",
        headers=_auth_header(seed.receptionist.id),
        json={
            "razorpay_order_id": "order_test_1",
            "razorpay_payment_id": "pay_test_1",
            "razorpay_signature": valid_sig,
        },
    )
    assert repeat_verify.status_code == 200
    assert repeat_verify.json()["payment_status"] == "paid"

    # 4. Webhook payment.captured + duplicate protection + invalid signature + payment.failed
    ord2 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a2_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
    )
    ord3 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{a3_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
    )
    assert ord2.status_code == 201 and ord3.status_code == 201

    captured_raw = json.dumps(
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {"id": "pay_wh_2", "order_id": "order_test_2"}
                }
            },
        }
    ).encode("utf-8")
    wh_sig = payment_service.sign_razorpay_webhook_body(
        settings.razorpay_webhook_secret, captured_raw
    )

    bad_wh = client.post(
        "/api/v1/webhooks/razorpay",
        content=captured_raw,
        headers={
            "X-Razorpay-Signature": "wrong_hmac",
            "X-Razorpay-Event-Id": "evt_bad_1",
        },
    )
    assert bad_wh.status_code == 401

    good_wh = client.post(
        "/api/v1/webhooks/razorpay",
        content=captured_raw,
        headers={
            "X-Razorpay-Signature": wh_sig,
            "X-Razorpay-Event-Id": "evt_cap_2",
        },
    )
    assert good_wh.status_code == 200
    assert good_wh.json()["status"] == "processed"

    dup_wh = client.post(
        "/api/v1/webhooks/razorpay",
        content=captured_raw,
        headers={
            "X-Razorpay-Signature": wh_sig,
            "X-Razorpay-Event-Id": "evt_cap_2",
        },
    )
    assert dup_wh.status_code == 200
    assert dup_wh.json()["status"] == "duplicate_ignored"

    failed_raw = json.dumps(
        {
            "event": "payment.failed",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_wh_3",
                        "order_id": "order_test_3",
                        "error_description": "Bank declined test transaction",
                    }
                }
            },
        }
    ).encode("utf-8")
    fail_sig = payment_service.sign_razorpay_webhook_body(
        settings.razorpay_webhook_secret, failed_raw
    )
    fail_wh = client.post(
        "/api/v1/webhooks/razorpay",
        content=failed_raw,
        headers={
            "X-Razorpay-Signature": fail_sig,
            "X-Razorpay-Event-Id": "evt_fail_3",
        },
    )
    assert fail_wh.status_code == 200

    with db_session_factory() as db:
        a2 = db.get(Appointment, a2_id)
        a3 = db.get(Appointment, a3_id)
        po3 = db.scalar(
            select(PaymentOrder).where(PaymentOrder.provider_order_id == "order_test_3")
        )
        assert a2.payment_status == PaymentStatus.PAID.value
        assert a2.payment_mode == PaymentMode.RAZORPAY.value
        assert a3.payment_status == PaymentStatus.UNPAID.value
        assert po3.status == PaymentOrderStatus.FAILED.value
        assert po3.failure_reason == "Bank declined test transaction"


def test_razorpay_missing_order_404_malformed_webhook_422_paid_twice_and_lock_free_http(
    client: TestClient, db_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="rzpedge", default_country_code="IN")
        p1 = Patient(
            clinic_id=seed.clinic.id,
            full_name="Edge Patient",
            phone="+91 98444 66666",
            phone_e164="+919844466666",
            phone_digits="919844466666",
            is_active=True,
        )
        db.add(p1)
        db.flush()
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        appt_manual = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=p1.id,
            doctor_id=seed.doctor.id,
            starts_at=start,
            ends_at=start + timedelta(minutes=15),
            status=AppointmentStatus.BOOKED.value,
            fee_amount=Decimal("500.00"),
            payment_status=PaymentStatus.UNPAID.value,
            payment_mode=PaymentMode.NONE.value,
        )
        appt_lock = Appointment(
            clinic_id=seed.clinic.id,
            patient_id=p1.id,
            doctor_id=seed.doctor.id,
            starts_at=start + timedelta(hours=1),
            ends_at=start + timedelta(hours=1, minutes=15),
            status=AppointmentStatus.BOOKED.value,
            fee_amount=Decimal("600.00"),
            payment_status=PaymentStatus.UNPAID.value,
            payment_mode=PaymentMode.NONE.value,
        )
        db.add_all([appt_manual, appt_lock])
        db.commit()
        m_id, l_id = appt_manual.id, appt_lock.id

    call_trace: list[str] = []
    http_calls = {"n": 0}
    orig_lock = payment_service._lock_appointment_with_doctors

    def traced_lock(*args, **kwargs):
        call_trace.append("db_lock")
        return orig_lock(*args, **kwargs)

    def fake_handler(request: httpx.Request) -> httpx.Response:
        call_trace.append("http_post")
        http_calls["n"] += 1
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": f"order_edge_{http_calls['n']}",
                "amount": payload["amount"],
                "currency": payload["currency"],
                "receipt": payload["receipt"],
                "status": "created",
            },
        )

    real_httpx_client = httpx.Client

    def mock_httpx_client(**kwargs):
        kwargs["transport"] = httpx.MockTransport(fake_handler)
        return real_httpx_client(**kwargs)

    monkeypatch.setattr(payment_service, "_lock_appointment_with_doctors", traced_lock)
    monkeypatch.setattr(payment_service.httpx, "Client", mock_httpx_client)

    # 1. Missing Razorpay order -> clean 404 Not Found (never 500 TypeError)
    missing_sig = payment_service.sign_razorpay_payment(
        settings.razorpay_key_secret, "order_nonexistent", "pay_1"
    )
    missing_resp = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{m_id}/razorpay/verify",
        headers=_auth_header(seed.receptionist.id),
        json={
            "razorpay_order_id": "order_nonexistent",
            "razorpay_payment_id": "pay_1",
            "razorpay_signature": missing_sig,
        },
    )
    assert missing_resp.status_code == 404
    assert "not found" in missing_resp.json()["detail"].lower()

    # 2. Malformed Razorpay webhook JSON (even with valid HMAC) -> controlled 422
    bad_json = b"{not-valid-json"
    bad_json_sig = payment_service.sign_razorpay_webhook_body(
        settings.razorpay_webhook_secret, bad_json
    )
    wh_422 = client.post(
        "/api/v1/webhooks/razorpay",
        content=bad_json,
        headers={
            "X-Razorpay-Signature": bad_json_sig,
            "X-Razorpay-Event-Id": "evt_malformed_1",
        },
    )
    assert wh_422.status_code == 422

    # 3. Order creation executes HTTP BEFORE acquiring Appointment FOR UPDATE locks & reuses open order
    call_trace.clear()
    o1 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{l_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
    )
    assert o1.status_code == 201
    assert call_trace == ["http_post", "db_lock"]

    # Repeat order creation for same appointment & fee reuses existing open order (no duplicate HTTP)
    o1_retry = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{l_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
    )
    assert o1_retry.status_code == 201
    assert o1_retry.json()["provider_order_id"] == "order_edge_1"
    assert http_calls["n"] == 1

    # Capture via verify, then verify second collection / mismatched verify / manual override -> 409
    v_sig = payment_service.sign_razorpay_payment(
        settings.razorpay_key_secret, "order_edge_1", "pay_edge_1"
    )
    v_ok = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{l_id}/razorpay/verify",
        headers=_auth_header(seed.receptionist.id),
        json={
            "razorpay_order_id": "order_edge_1",
            "razorpay_payment_id": "pay_edge_1",
            "razorpay_signature": v_sig,
        },
    )
    assert v_ok.status_code == 200

    manual_after_rzp = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{l_id}/collect-payment",
        headers=_auth_header(seed.receptionist.id),
        json={"payment_mode": "cash"},
    )
    assert manual_after_rzp.status_code == 409

    # 4. Manual cash payment first -> delayed Razorpay webhook on earlier order ignores overwrite
    pre_order = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{m_id}/razorpay/order",
        headers=_auth_header(seed.receptionist.id),
    )
    assert pre_order.status_code == 201
    pre_order_id = pre_order.json()["provider_order_id"]

    cash_ok = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/appointments/{m_id}/collect-payment",
        headers=_auth_header(seed.receptionist.id),
        json={"fee_amount": "500.00", "payment_mode": "cash"},
    )
    assert cash_ok.status_code == 200

    wh_body = json.dumps(
        {
            "event": "payment.captured",
            "payload": {
                "payment": {"entity": {"id": "pay_late", "order_id": pre_order_id}}
            },
        }
    ).encode("utf-8")
    wh_sig = payment_service.sign_razorpay_webhook_body(
        settings.razorpay_webhook_secret, wh_body
    )
    late_wh = client.post(
        "/api/v1/webhooks/razorpay",
        content=wh_body,
        headers={
            "X-Razorpay-Signature": wh_sig,
            "X-Razorpay-Event-Id": "evt_late_1",
        },
    )
    assert late_wh.status_code == 200
    assert late_wh.json()["status"] == "already_paid_ignored"
    with db_session_factory() as db:
        m_appt = db.get(Appointment, m_id)
        assert m_appt.payment_mode == PaymentMode.CASH.value


def test_national_phone_search_clinic_country_code_exposure_and_doctor_nonphone_edit(
    client: TestClient, db_session_factory
) -> None:
    with db_session_factory() as db:
        seed = _seed_clinic(db, suffix="ccsrch", default_country_code="IN")

    # GET /api/v1/clinics returns default_country_code
    clinics_resp = client.get(
        "/api/v1/clinics",
        headers=_auth_header(seed.owner.id),
    )
    assert clinics_resp.status_code == 200
    assert clinics_resp.json()[0]["default_country_code"] == "IN"

    # Create Indian national phone patient + family member + international UK patient
    p1 = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={"full_name": "Rohan Nair", "phone": "9876543210"},
    )
    assert p1.status_code == 201
    p1_id = p1.json()["id"]

    p_fam = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={
            "full_name": "Meera Nair",
            "phone": "9876543210",
            "allow_shared_phone_create": True,
        },
    )
    assert p_fam.status_code == 201

    p_uk = client.post(
        f"/api/v1/clinics/{seed.clinic.id}/patients",
        headers=_auth_header(seed.receptionist.id),
        json={"full_name": "Oliver Smith", "phone": "+44 20 7946 0958"},
    )
    assert p_uk.status_code == 201

    # Numeric national searches (full, partial prefix, trunk 0) match Indian patients
    for q in ("9876543210", "98765", "098765"):
        res = client.get(
            f"/api/v1/clinics/{seed.clinic.id}/patients/search",
            params={"q": q},
            headers=_auth_header(seed.receptionist.id),
        )
        assert res.status_code == 200
        names = [i["full_name"] for i in res.json()["items"]]
        assert "Rohan Nair" in names and "Meera Nair" in names

    # International prefix search matches UK patient cleanly
    res_uk = client.get(
        f"/api/v1/clinics/{seed.clinic.id}/patients/search",
        params={"q": "+44207946"},
        headers=_auth_header(seed.receptionist.id),
    )
    assert res_uk.status_code == 200
    assert [i["full_name"] for i in res_uk.json()["items"]] == ["Oliver Smith"]

    # Doctor role can update non-phone fields even if unchanged phone is included (no false 409/403)
    doc_edit = client.patch(
        f"/api/v1/clinics/{seed.clinic.id}/patients/{p1_id}",
        headers=_auth_header(seed.doctor_user.id),
        json={"full_name": "Rohan K. Nair", "phone": "9876543210"},
    )
    assert doc_edit.status_code == 200
    assert doc_edit.json()["full_name"] == "Rohan K. Nair"

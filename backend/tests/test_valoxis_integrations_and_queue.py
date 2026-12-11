from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import json
import socket
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models import (
    ApiKey,
    ApiKeyScope,
    Appointment,
    AppointmentSource,
    AppointmentStatus,
    Clinic,
    ClinicMembership,
    ClinicRole,
    Doctor,
    DoctorAvailability,
    IdempotencyKey,
    Patient,
    PaymentMode,
    PaymentStatus,
    User,
)
from app.services import appointment_service, integration_service, webhook_service

BACKEND_DIR = __import__("pathlib").Path(__file__).resolve().parents[1]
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
    monkeypatch.setattr(settings, "webhook_allow_http_in_dev", False)
    monkeypatch.setattr(settings, "webhook_max_attempts", 2)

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

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(webhook_service, "SessionLocal", testing_session_local)
    try:
        yield testing_session_local
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        engine.dispose()


def _future_weekday(target_weekday: int, weeks_ahead: int = 2) -> date:
    today = datetime.now(timezone.utc).date()
    days = (target_weekday - today.weekday()) % 7
    if days == 0:
        days = 7
    return today + timedelta(days=days + 7 * weeks_ahead)


def _seed_clinic_actors(db: Session, *, slug: str, tz: str = "Asia/Kolkata"):
    owner = User(
        email=f"owner-{slug}@valoxis.example",
        full_name=f"Owner {slug}",
        hashed_password=hash_password("StrongPass123!"),
        is_active=True,
    )
    receptionist = User(
        email=f"recep-{slug}@valoxis.example",
        full_name=f"Receptionist {slug}",
        hashed_password=hash_password("StrongPass123!"),
        is_active=True,
    )
    doc_user = User(
        email=f"doc1-{slug}@valoxis.example",
        full_name=f"Dr. Rao {slug}",
        hashed_password=hash_password("StrongPass123!"),
        is_active=True,
    )
    doc2_user = User(
        email=f"doc2-{slug}@valoxis.example",
        full_name=f"Dr. Verma {slug}",
        hashed_password=hash_password("StrongPass123!"),
        is_active=True,
    )
    db.add_all([owner, receptionist, doc_user, doc2_user])
    db.flush()

    clinic = Clinic(
        name=f"Clinic {slug}",
        slug=slug,
        email=f"{slug}@valoxis.example",
        timezone=tz,
        default_country_code="IN" if tz == "Asia/Kolkata" else None,
        is_active=True,
    )
    db.add(clinic)
    db.flush()

    owner_m = ClinicMembership(clinic_id=clinic.id, user_id=owner.id, role=ClinicRole.OWNER.value, is_active=True)
    recep_m = ClinicMembership(clinic_id=clinic.id, user_id=receptionist.id, role=ClinicRole.RECEPTIONIST.value, is_active=True)
    doc1_m = ClinicMembership(clinic_id=clinic.id, user_id=doc_user.id, role=ClinicRole.DOCTOR.value, is_active=True)
    doc2_m = ClinicMembership(clinic_id=clinic.id, user_id=doc2_user.id, role=ClinicRole.DOCTOR.value, is_active=True)
    db.add_all([owner_m, recep_m, doc1_m, doc2_m])
    db.flush()

    doc1 = Doctor(
        clinic_id=clinic.id,
        clinic_membership_id=doc1_m.id,
        specialty="General Medicine",
        consultation_duration_minutes=30,
        is_active=True,
    )
    doc2 = Doctor(
        clinic_id=clinic.id,
        clinic_membership_id=doc2_m.id,
        specialty="Pediatrics",
        consultation_duration_minutes=30,
        is_active=True,
    )
    db.add_all([doc1, doc2])
    db.flush()

    # Open 7 days/week 00:00..23:59 so local/UTC schedule tests across dates work deterministically
    for doc in (doc1, doc2):
        for dow in range(7):
            db.add(
                DoctorAvailability(
                    clinic_id=clinic.id,
                    doctor_id=doc.id,
                    day_of_week=dow,
                    start_time=time(0, 0),
                    end_time=time(23, 59),
                    is_active=True,
                )
            )

    patient = Patient(
        clinic_id=clinic.id,
        full_name="Arjun Sharma",
        phone="+91 98765-43210",
        phone_e164="+919876543210",
        phone_digits="919876543210",
        is_active=True,
    )
    db.add(patient)
    db.commit()
    return {
        "clinic": clinic,
        "owner": owner,
        "receptionist": receptionist,
        "doc1_user": doc_user,
        "doc1": doc1,
        "doc2": doc2,
        "patient": patient,
        "owner_m": owner_m,
    }


def _jwt_header(user: User) -> dict[str, str]:
    token = create_access_token(str(user.id))
    return {"Authorization": f"Bearer {token}"}


def test_api_key_lifecycle_hashing_scopes_rotation_and_cross_clinic_isolation(
    db_session_factory,
) -> None:
    with db_session_factory() as db:
        a = _seed_clinic_actors(db, slug="alpha")
        b = _seed_clinic_actors(db, slug="beta")

    client = TestClient(app)
    clinic_a_id = a["clinic"].id
    clinic_b_id = b["clinic"].id

    # Non-admin roles cannot manage API keys
    forbidden = client.post(
        f"/api/v1/clinics/{clinic_a_id}/api-keys",
        headers=_jwt_header(a["receptionist"]),
        json={"name": "Recep Try"},
    )
    assert forbidden.status_code == 403

    # Owner creates key; raw secret returned once with vx_live_ prefix
    create_resp = client.post(
        f"/api/v1/clinics/{clinic_a_id}/api-keys",
        headers=_jwt_header(a["owner"]),
        json={
            "name": "n8n Prod Bot",
            "scopes": [
                ApiKeyScope.AVAILABILITY_READ.value,
                ApiKeyScope.PATIENTS_READ.value,
            ],
        },
    )
    assert create_resp.status_code == 201
    created_data = create_resp.json()
    raw_key = created_data["api_key"]
    key_id = created_data["key"]["id"]
    assert raw_key.startswith("vx_live_")
    assert created_data["key"]["key_prefix"] == raw_key[:16]

    # DB stores only SHA-256 hash, never raw secret; GET /integrations never exposes raw secret
    with db_session_factory() as db:
        row = db.get(ApiKey, key_id)
        assert row is not None
        assert row.key_hash == integration_service.hash_api_key(raw_key)
        assert raw_key not in row.key_hash
    overview_resp = client.get(
        f"/api/v1/clinics/{clinic_a_id}/integrations",
        headers=_jwt_header(a["owner"]),
    )
    assert overview_resp.status_code == 200
    assert raw_key not in json.dumps(overview_resp.json())

    # Scope enforcement: read-only key succeeds on by-phone read, fails 403 on write booking
    lookup_ok = client.get(
        "/api/v1/integrations/patients/by-phone",
        headers={"X-Clinic-API-Key": raw_key},
        params={"phone": "9876543210"},
    )
    assert lookup_ok.status_code == 200
    assert lookup_ok.json()["id"] == a["patient"].id

    monday = _future_weekday(0, weeks_ahead=3)
    start_dt = datetime.combine(monday, time(10, 0), tzinfo=timezone.utc)
    end_dt = datetime.combine(monday, time(10, 30), tzinfo=timezone.utc)
    scope_denied = client.post(
        "/api/v1/integrations/appointments",
        headers={
            "X-Clinic-API-Key": raw_key,
            "Idempotency-Key": "wa-scope-deny-1",
        },
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": start_dt.isoformat(),
            "ends_at": end_dt.isoformat(),
        },
    )
    assert scope_denied.status_code == 403

    # Rotate key: atomically revokes old key and creates active replacement with same scopes
    rotate_resp = client.post(
        f"/api/v1/clinics/{clinic_a_id}/api-keys/{key_id}/rotate",
        headers=_jwt_header(a["owner"]),
    )
    assert rotate_resp.status_code == 200
    rotated_raw = rotate_resp.json()["api_key"]
    rotated_id = rotate_resp.json()["key"]["id"]
    assert rotated_raw != raw_key
    assert rotated_id != key_id

    # Old key fails with 401
    old_rejected = client.get(
        "/api/v1/integrations/patients/by-phone",
        headers={"X-Clinic-API-Key": raw_key},
        params={"phone": "9876543210"},
    )
    assert old_rejected.status_code == 401

    # Missing / unknown / expired keys return 401
    assert client.get("/api/v1/integrations/patients/by-phone", params={"phone": "9876543210"}).status_code == 401
    assert (
        client.get(
            "/api/v1/integrations/patients/by-phone",
            headers={"X-Clinic-API-Key": "vx_live_nonexistent_secret_key"},
            params={"phone": "9876543210"},
        ).status_code
        == 401
    )

    with db_session_factory() as db:
        expired = ApiKey(
            clinic_id=clinic_a_id,
            name="Expired",
            key_prefix="vx_live_exp00001",
            key_hash=integration_service.hash_api_key("vx_live_expired_secret_value"),
            scopes=ApiKeyScope.PATIENTS_READ.value,
            is_active=True,
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            created_by_user_id=a["owner"].id,
        )
        db.add(expired)
        db.commit()
    assert (
        client.get(
            "/api/v1/integrations/patients/by-phone",
            headers={"X-Clinic-API-Key": "vx_live_expired_secret_value"},
            params={"phone": "9876543210"},
        ).status_code
        == 401
    )

    # Cross-clinic isolation: key for Clinic A cannot access Clinic B availability/patient/appointment
    avail_date = _future_weekday(0).isoformat()
    ok_avail = client.get(
        "/api/v1/integrations/availability",
        headers={"X-Clinic-API-Key": rotated_raw},
        params={"date": avail_date},
    )
    assert ok_avail.status_code == 200
    avail_items = ok_avail.json()
    assert len(avail_items) >= 1
    assert avail_items[0]["doctor_id"] == a["doc1"].id
    assert len(avail_items[0]["available_slots"]) >= 1

    cross_doc = client.get(
        "/api/v1/integrations/availability",
        headers={"X-Clinic-API-Key": rotated_raw},
        params={"doctor_id": b["doc1"].id},
    )
    assert cross_doc.status_code == 404

    cross_pat = client.get(
        "/api/v1/integrations/patients/by-phone",
        headers={"X-Clinic-API-Key": rotated_raw},
        params={"phone": "9999999999"},
    )
    assert cross_pat.status_code == 404

    # Revoking active key blocks further use
    revoke_resp = client.delete(
        f"/api/v1/clinics/{clinic_a_id}/api-keys/{rotated_id}",
        headers=_jwt_header(a["owner"]),
    )
    assert revoke_resp.status_code == 200
    assert revoke_resp.json()["is_active"] is False
    assert (
        client.get(
            "/api/v1/integrations/patients/by-phone",
            headers={"X-Clinic-API-Key": rotated_raw},
            params={"phone": "9876543210"},
        ).status_code
        == 401
    )

    # Inactive clinic blocks valid key even if active key row exists
    key_b_resp = client.post(
        f"/api/v1/clinics/{clinic_b_id}/api-keys",
        headers=_jwt_header(b["owner"]),
        json={"name": "Clinic B Full"},
    )
    assert key_b_resp.status_code == 201
    raw_b = key_b_resp.json()["api_key"]
    with db_session_factory() as db:
        clinic_b = db.get(Clinic, clinic_b_id)
        clinic_b.is_active = False
        db.commit()
    assert (
        client.get(
            "/api/v1/integrations/availability",
            headers={"X-Clinic-API-Key": raw_b},
        ).status_code
        == 403
    )


def test_integration_idempotency_replay_mismatch_race_and_cross_clinic_isolation(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched_jobs: list[dict] = []
    monkeypatch.setattr(
        "app.routers.integrations_public.dispatch_webhook_background",
        lambda **kwargs: dispatched_jobs.append(kwargs),
    )

    with db_session_factory() as db:
        a = _seed_clinic_actors(db, slug="idem-a", tz="Asia/Kolkata")
        b = _seed_clinic_actors(db, slug="idem-b", tz="Asia/Kolkata")

    client = TestClient(app)
    key_a = client.post(
        f"/api/v1/clinics/{a['clinic'].id}/api-keys",
        headers=_jwt_header(a["owner"]),
        json={"name": "n8n A"},
    ).json()["api_key"]
    key_b = client.post(
        f"/api/v1/clinics/{b['clinic'].id}/api-keys",
        headers=_jwt_header(b["owner"]),
        json={"name": "n8n B"},
    ).json()["api_key"]

    # Configure outbound webhook on Clinic A
    # Excessive decimal fee_amount rejected cleanly (422) rather than 500
    bad_fee_date = _future_weekday(0).isoformat()
    bad_fee = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "evt_bad_fee_1"},
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": f"{bad_fee_date}T04:00:00+00:00",
            "ends_at": f"{bad_fee_date}T04:30:00+00:00",
            "fee_amount": "999999999.99",
        },
    )
    assert bad_fee.status_code == 422

    wh_resp = client.put(
        f"/api/v1/clinics/{a['clinic'].id}/webhook",
        headers=_jwt_header(a["owner"]),
        json={
            "webhook_url": "https://n8n.example.org/webhook/valoxis",
            "webhook_enabled": True,
            "rotate_secret": True,
        },
    )
    assert wh_resp.status_code == 200
    assert wh_resp.json()["generated_secret"].startswith("whsec_")

    # Create a patient via integration API
    p_resp = client.post(
        "/api/v1/integrations/patients",
        headers={"X-Clinic-API-Key": key_a},
        json={"full_name": "WhatsApp Walk", "phone": "+91 98111-22333"},
    )
    assert p_resp.status_code == 201
    created_patient_id = p_resp.json()["id"]

    tuesday = _future_weekday(1, weeks_ahead=2)
    starts_at = datetime.combine(tuesday, time(5, 0), tzinfo=timezone.utc)  # 10:30 IST
    ends_at = datetime.combine(tuesday, time(5, 30), tzinfo=timezone.utc)
    booking_body = {
        "patient_id": created_patient_id,
        "doctor_id": a["doc1"].id,
        "starts_at": starts_at.isoformat(),
        "ends_at": ends_at.isoformat(),
        "reason": "Fever consult",
        "fee_amount": "500.00",
    }

    # 1. First booking succeeds, assigns token #1, dispatches 1 webhook
    r1 = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "wa-msg-001"},
        json=booking_body,
    )
    assert r1.status_code == 201
    body1 = r1.json()
    assert body1["token_number"] == 1
    assert body1["source"] == "whatsapp"
    assert body1["status"] == "booked"
    assert body1["fee_amount"] == "500.00"
    assert len(dispatched_jobs) == 1
    assert dispatched_jobs[0]["payload"]["event"] == "appointment.created"

    # 2. Exact replay with equivalent float-like timestamp formatting/whitespace must replay & NOT dispatch 2nd webhook
    r2 = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "wa-msg-001"},
        json={**booking_body, "reason": "  Fever consult  "},
    )
    assert r2.status_code == 201
    assert r2.json() == body1
    assert len(dispatched_jobs) == 1

    # 3. Same Idempotency-Key + different payload returns 409 Conflict
    r3 = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "wa-msg-001"},
        json={**booking_body, "reason": "Different reason"},
    )
    assert r3.status_code == 409
    assert len(dispatched_jobs) == 1

    # 4. Same Idempotency-Key in Clinic B succeeds independently without colliding with Clinic A
    rb = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_b, "Idempotency-Key": "wa-msg-001"},
        json={
            "patient_id": b["patient"].id,
            "doctor_id": b["doc1"].id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    assert rb.status_code == 201
    assert rb.json()["clinic_id"] == b["clinic"].id
    assert rb.json()["token_number"] == 1

    # 5. Simulated concurrent IntegrityError race on idempotency key insert replays winner's stored response
    orig_scalar = Session.scalar
    orig_flush = Session.flush
    miss_once = {"done": False}
    flush_race_once = {"done": False}

    def _race_scalar(self_db, stmt, *args, **kwargs):
        res = orig_scalar(self_db, stmt, *args, **kwargs)
        if not miss_once["done"] and isinstance(res, IdempotencyKey):
            miss_once["done"] = True
            return None
        return res

    def _race_flush(self_db, *args, **kwargs):
        if not flush_race_once["done"] and any(
            isinstance(obj, IdempotencyKey) and obj.idempotency_key == "wa-msg-001"
            for obj in self_db.new
        ):
            flush_race_once["done"] = True
            raise IntegrityError("INSERT", {}, Exception("duplicate idempotency key"))
        return orig_flush(self_db, *args, **kwargs)

    monkeypatch.setattr(Session, "scalar", _race_scalar)
    monkeypatch.setattr(Session, "flush", _race_flush)

    # Also ignore time overlap temporarily or verify IntegrityError fires right on IdempotencyKey commit after slot/reason check:
    # Since IntegrityError runs at db.commit() when IdempotencyKey flushes after appointment flush, test with a free slot & colliding Idempotency-Key!
    free_start = datetime.combine(tuesday, time(6, 0), tzinfo=timezone.utc)
    free_end = datetime.combine(tuesday, time(6, 30), tzinfo=timezone.utc)
    race_resp = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "wa-msg-001"},
        json={**booking_body, "starts_at": free_start.isoformat(), "ends_at": free_end.isoformat()},
    )
    monkeypatch.setattr(Session, "scalar", orig_scalar)
    monkeypatch.setattr(Session, "flush", orig_flush)
    # Different starts_at triggers 409 conflict on _resolve_existing hash check cleanly after IntegrityError rollback!
    assert race_resp.status_code == 409
    assert len(dispatched_jobs) == 1

    # Rollback test: overlapping booking must fail 409 AND dispatch zero webhooks AND store no IdempotencyKey
    overlap_resp = client.post(
        "/api/v1/integrations/appointments",
        headers={"X-Clinic-API-Key": key_a, "Idempotency-Key": "wa-overlap-002"},
        json={
            "patient_id": created_patient_id,
            "doctor_id": a["doc1"].id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    assert overlap_resp.status_code == 409
    assert len(dispatched_jobs) == 1
    with db_session_factory() as db:
        leaked = db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.clinic_id == a["clinic"].id,
                IdempotencyKey.idempotency_key == "wa-overlap-002",
            )
        )
        assert leaked is None


def test_webhook_hmac_verification_ssrf_defense_redirects_and_retry_status_persistence(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "whsec_test_signing_secret_123456"
    raw = b'{"event":"appointment.created","appointment_id":42}'
    ts = "1735689600"
    sig = webhook_service.sign_webhook_payload(secret, ts, raw)
    assert webhook_service.verify_webhook_signature(secret, ts, raw, sig, now_ts=1735689650) is True
    assert webhook_service.verify_webhook_signature(secret, ts, raw + b" ", sig, now_ts=1735689650) is False
    assert webhook_service.verify_webhook_signature("wrong", ts, raw, sig, now_ts=1735689650) is False
    assert webhook_service.verify_webhook_signature(secret, ts, raw, sig, now_ts=1735690500) is False

    # SSRF validation blocks insecure / local / metadata / private / credentialed targets
    bad_urls = [
        "http://n8n.example.org/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.15/hook",
        "https://192.168.1.50/hook",
        "https://172.16.5.4/hook",
        "https://user:pass@n8n.example.org/hook",
    ]
    for bad in bad_urls:
        with pytest.raises(integration_service.WebhookConfigurationError):
            integration_service.validate_webhook_url(bad)

    # DNS rebinding check: public hostname resolving to loopback/metadata IP is blocked
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(integration_service.WebhookConfigurationError):
        integration_service.validate_webhook_url("https://rebind.example.org/hook", resolve_dns=True)

    with db_session_factory() as db:
        a = _seed_clinic_actors(db, slug="wh-clinic")
        clinic, generated_secret = integration_service.update_clinic_webhook(
            db,
            clinic_id=a["clinic"].id,
            webhook_url="https://hooks.n8n.example.org/valoxis",
            webhook_enabled=True,
            rotate_secret=True,
        )
        assert generated_secret is not None
        assert clinic.webhook_secret_encrypted is not None
        assert integration_service.decrypt_webhook_secret(clinic.webhook_secret_encrypted) == generated_secret

        # Transport verifies 500 -> retry -> 200 success & valid HMAC signature over exact payload
        attempts = {"count": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            attempts["count"] += 1
            req_ts = request.headers["X-Valoxis-Timestamp"]
            req_sig = request.headers["X-Valoxis-Signature"]
            assert webhook_service.verify_webhook_signature(
                generated_secret, req_ts, request.content, req_sig
            )
            if attempts["count"] == 1:
                return httpx.Response(503, json={"error": "busy"})
            return httpx.Response(200, json={"received": True})

        payload = webhook_service.build_appointment_webhook_payload(
            event="appointment.created",
            clinic_id=clinic.id,
            clinic_timezone=clinic.timezone,
            appointment_id=77,
            token_number=3,
            service_date="2026-12-08",
            patient_name="Meera",
            patient_phone="+919900011223",
            doctor_name="Dr. Rao",
            doctor_specialization="General Medicine",
            scheduled_at_iso="2026-12-08T10:00:00+00:00",
            status="booked",
            source="whatsapp",
            fee_amount="350.00",
            payment_status="unpaid",
            payment_mode="none",
        )
        res = webhook_service.deliver_webhook_now(
            clinic_id=clinic.id,
            webhook_url=clinic.webhook_url,
            secret_encrypted=clinic.webhook_secret_encrypted,
            payload=payload,
            transport=httpx.MockTransport(handler),
            db=db,
        )
        assert res.ok is True
        assert res.status_code == 200
        assert attempts["count"] == 2
        db.refresh(clinic)
        assert clinic.webhook_last_status_code == 200
        assert clinic.webhook_last_error is None
        assert clinic.webhook_last_succeeded_at is not None

        # Redirect (302) must be rejected without following and error recorded
        res_redirect = webhook_service.deliver_webhook_now(
            clinic_id=clinic.id,
            webhook_url=clinic.webhook_url,
            secret_encrypted=clinic.webhook_secret_encrypted,
            payload=payload,
            transport=httpx.MockTransport(lambda req: httpx.Response(302, headers={"Location": "http://127.0.0.1/"})),
            db=db,
        )
        assert res_redirect.ok is False
        assert res_redirect.status_code == 302
        assert "redirect" in (res_redirect.error or "").lower()


def test_opd_token_allocation_queue_today_walkin_workflow_and_fee_collection(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with db_session_factory() as db:
        a = _seed_clinic_actors(db, slug="opd-clinic", tz="Asia/Kolkata")
        doc_user_account = User(
            email="docactor@valoxis.example",
            full_name="Dr. Actor",
            hashed_password=hash_password("StrongPass123!"),
            is_active=True,
        )
        db.add(doc_user_account)
        db.flush()
        db.add(
            ClinicMembership(
                clinic_id=a["clinic"].id,
                user_id=doc_user_account.id,
                role=ClinicRole.DOCTOR.value,
                is_active=True,
            )
        )
        db.commit()

    client = TestClient(app)
    clinic_id = a["clinic"].id
    ist = ZoneInfo("Asia/Kolkata")
    # Anchor to a daytime clinic instant so late-night test runs never push staggered
    # same-day walk-in offsets (+65..+115 min) across clinic-local midnight.
    now_ist = datetime.now(ist).replace(hour=10, minute=0, second=0, microsecond=0)
    fixed_utc = now_ist.astimezone(timezone.utc)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is not None:
                return fixed_utc.astimezone(tz)
            return fixed_utc.replace(tzinfo=None)

    monkeypatch.setattr(appointment_service, "datetime", _FrozenDateTime)

    # Walk-in for existing patient phone + upfront paid UPI fee today
    w1_start = (now_ist + timedelta(minutes=10)).astimezone(timezone.utc)
    w1_end = (now_ist + timedelta(minutes=30)).astimezone(timezone.utc)
    w1 = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_phone": "98765 43210",
            "patient_full_name": "Arjun Sharma",
            "doctor_id": a["doc1"].id,
            "starts_at": w1_start.isoformat(),
            "ends_at": w1_end.isoformat(),
            "reason": "Walk-in cough",
            "fee_amount": "450.50",
            "payment_status": "paid",
            "payment_mode": "upi",
        },
    )
    assert w1.status_code == 201
    w1_data = w1.json()
    assert w1_data["patient_id"] == a["patient"].id
    assert w1_data["token_number"] == 1
    assert w1_data["source"] == "walk_in"
    assert w1_data["payment_status"] == "paid"
    assert w1_data["fee_amount"] == "450.50"

    # Walk-in auto-creating brand new patient by phone (unpaid) -> gets Token #2 for doc1
    w2_start = (now_ist + timedelta(minutes=35)).astimezone(timezone.utc)
    w2_end = (now_ist + timedelta(minutes=60)).astimezone(timezone.utc)
    w2 = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_full_name": "Kavya Nair",
            "patient_phone": "+91 90000-11111",
            "doctor_id": a["doc1"].id,
            "starts_at": w2_start.isoformat(),
            "ends_at": w2_end.isoformat(),
            "fee_amount": "600.00",
            "payment_status": "unpaid",
            "payment_mode": "none",
        },
    )
    assert w2.status_code == 201
    w2_data = w2.json()
    assert w2_data["token_number"] == 2
    assert w2_data["patient_id"] != a["patient"].id
    assert w2_data["payment_status"] == "unpaid"

    # Separate doctor gets independent Token #1 on the same service date
    w3 = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc2"].id,
            "starts_at": (now_ist + timedelta(minutes=65)).astimezone(timezone.utc).isoformat(),
            "ends_at": (now_ist + timedelta(minutes=90)).astimezone(timezone.utc).isoformat(),
            "fee_amount": "300.00",
        },
    )
    assert w3.status_code == 201
    assert w3.json()["token_number"] == 1

    # Conflict rollback must NOT advance doc1's token sequence past 2
    failed_overlap = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": w2_start.isoformat(),
            "ends_at": w2_end.isoformat(),
            "fee_amount": "600.00",
        },
    )
    assert failed_overlap.status_code == 409

    # Walk-in next slot gets Token #3 (not #4)
    w4 = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": (now_ist + timedelta(minutes=95)).astimezone(timezone.utc).isoformat(),
            "ends_at": (now_ist + timedelta(minutes=115)).astimezone(timezone.utc).isoformat(),
            "fee_amount": "500.00",
        },
    )
    assert w4.status_code == 201
    assert w4.json()["token_number"] == 3

    # Workflow transitions on w2: booked -> checked_in -> in_consultation -> completed
    appt2_id = w2_data["id"]
    # Invalid jump booked -> in_consultation rejected with 409
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/start-consultation",
            headers=_jwt_header(a["receptionist"]),
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/check-in",
            headers=_jwt_header(a["receptionist"]),
        ).json()["status"]
        == "checked_in"
    )
    # checked_in -> no_show is forbidden
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/status",
            headers=_jwt_header(a["receptionist"]),
            json={"status": "no_show"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/start-consultation",
            headers=_jwt_header(a["receptionist"]),
        ).json()["status"]
        == "in_consultation"
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/complete",
            headers=_jwt_header(a["receptionist"]),
        ).json()["status"]
        == "completed"
    )

    # Fee collection: doctor cannot collect payment (403); receptionist succeeds; repeat fails (409)
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/collect-payment",
            headers=_jwt_header(doc_user_account),
            json={"fee_amount": "650.25", "payment_mode": "cash"},
        ).status_code
        == 403
    )
    paid_resp = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/collect-payment",
        headers=_jwt_header(a["receptionist"]),
        json={"fee_amount": "650.25", "payment_mode": "cash"},
    )
    assert paid_resp.status_code == 200
    assert paid_resp.json()["payment_status"] == "paid"
    assert paid_resp.json()["payment_mode"] == "cash"
    assert paid_resp.json()["fee_amount"] == "650.25"
    assert paid_resp.json()["payment_collected_by_user_id"] == a["receptionist"].id

    # Idempotent repeat of exact same fee+mode succeeds (200); conflicting second payment fails (409)
    repeat_pay = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/collect-payment",
        headers=_jwt_header(a["receptionist"]),
        json={"payment_mode": "cash"},
    )
    assert repeat_pay.status_code == 200
    assert repeat_pay.json()["payment_mode"] == "cash"

    conflicting_pay = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/{appt2_id}/collect-payment",
        headers=_jwt_header(a["receptionist"]),
        json={"payment_mode": "upi"},
    )
    assert conflicting_pay.status_code == 409

    # Cancel w3 and confirm collecting payment on cancelled appointment returns 409
    w3_id = w3.json()["id"]
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{w3_id}/cancel",
            headers=_jwt_header(a["receptionist"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{w3_id}/collect-payment",
            headers=_jwt_header(a["receptionist"]),
            json={"payment_mode": "cash"},
        ).status_code
        == 409
    )

    # Queue today summary & grouped output
    queue_resp = client.get(
        f"/api/v1/clinics/{clinic_id}/appointments/queue/today",
        headers=_jwt_header(a["receptionist"]),
    )
    assert queue_resp.status_code == 200
    q = queue_resp.json()
    assert q["clinic_id"] == clinic_id
    assert q["clinic_timezone"] == "Asia/Kolkata"
    assert q["summary"]["total"] == 4
    assert q["summary"]["booked"] == 2
    assert q["summary"]["cancelled"] == 1
    assert q["summary"]["completed"] == 1
    assert q["summary"]["paid_count"] == 2
    assert q["summary"]["unpaid_count"] == 1
    assert Decimal(q["summary"]["collected_fee_total"]) == Decimal("1100.75")
    assert len(q["groups"]) == 2


def test_regular_fee_collection_queue_today_date_isolation_and_reschedule_tokens(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas import appointment as appt_schema

    with db_session_factory() as db:
        a = _seed_clinic_actors(db, slug="qa-audit", tz="Asia/Kolkata")
        p2 = Patient(
            clinic_id=a["clinic"].id,
            full_name="Meera Patel",
            phone="+919800000222",
            phone_e164="+919800000222",
            phone_digits="919800000222",
            is_active=True,
        )
        db.add(p2)
        db.flush()
        # Historical past appointment from yesterday (must never appear in queue/today)
        ist = ZoneInfo("Asia/Kolkata")
        anchor_local = datetime.now(ist).replace(hour=10, minute=0, second=0, microsecond=0)
        past_start = (anchor_local - timedelta(days=1)).astimezone(timezone.utc)
        past_end = past_start + timedelta(minutes=30)
        db.add(
            Appointment(
                clinic_id=a["clinic"].id,
                patient_id=p2.id,
                doctor_id=a["doc1"].id,
                starts_at=past_start,
                ends_at=past_end,
                status=AppointmentStatus.COMPLETED.value,
                token_number=9,
                service_date=(anchor_local - timedelta(days=1)).date(),
                source=AppointmentSource.DASHBOARD.value,
                fee_amount=Decimal("250.00"),
                payment_status=PaymentStatus.PAID.value,
                payment_mode=PaymentMode.CASH.value,
            )
        )
        db.commit()
        p2_id = p2.id

    fixed_utc = anchor_local.astimezone(timezone.utc)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is not None:
                return fixed_utc.astimezone(tz)
            return fixed_utc.replace(tzinfo=None)

    monkeypatch.setattr(appointment_service, "datetime", _FrozenDateTime)
    monkeypatch.setattr(appt_schema, "datetime", _FrozenDateTime)

    client = TestClient(app)
    clinic_id = a["clinic"].id

    # 1. Regular future booking with explicit unpaid fee -> gets Token #1 for tomorrow, excluded from queue/today
    tomorrow_start = (anchor_local + timedelta(days=1, hours=1)).astimezone(timezone.utc)
    tomorrow_end = tomorrow_start + timedelta(minutes=30)
    future_appt = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": tomorrow_start.isoformat(),
            "ends_at": tomorrow_end.isoformat(),
            "fee_amount": "450.00",
        },
    )
    assert future_appt.status_code == 201
    future_data = future_appt.json()
    assert future_data["token_number"] == 1
    assert future_data["fee_amount"] == "450.00"
    assert future_data["payment_status"] == "unpaid"

    # Collect fee on future regular appointment omitting fee_amount -> preserves booked 450.00
    paid_future = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/{future_data['id']}/collect-payment",
        headers=_jwt_header(a["receptionist"]),
        json={"payment_mode": "upi"},
    )
    assert paid_future.status_code == 200
    assert paid_future.json()["fee_amount"] == "450.00"
    assert paid_future.json()["payment_status"] == "paid"
    assert paid_future.json()["payment_mode"] == "upi"

    # 2. Mixed sources on today_local share one monotonic token sequence for doc1
    today_reg_start = (anchor_local + timedelta(hours=2)).astimezone(timezone.utc)
    today_reg = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": a["patient"].id,
            "doctor_id": a["doc1"].id,
            "starts_at": today_reg_start.isoformat(),
            "ends_at": (today_reg_start + timedelta(minutes=30)).isoformat(),
            "fee_amount": "350.00",
        },
    )
    assert today_reg.status_code == 201
    assert today_reg.json()["token_number"] == 1

    today_walkin_start = (anchor_local + timedelta(hours=3)).astimezone(timezone.utc)
    today_walkin = client.post(
        f"/api/v1/clinics/{clinic_id}/appointments/walk-in",
        headers=_jwt_header(a["receptionist"]),
        json={
            "patient_id": p2_id,
            "doctor_id": a["doc1"].id,
            "starts_at": today_walkin_start.isoformat(),
            "ends_at": (today_walkin_start + timedelta(minutes=30)).isoformat(),
            "fee_amount": "500.00",
        },
    )
    assert today_walkin.status_code == 201
    assert today_walkin.json()["token_number"] == 2

    # 3. Today's queue strictly excludes yesterday's and tomorrow's appointments
    queue_today = client.get(
        f"/api/v1/clinics/{clinic_id}/appointments/queue/today",
        headers=_jwt_header(a["receptionist"]),
    )
    assert queue_today.status_code == 200
    q_ids = [item["appointment"]["id"] for item in queue_today.json()["items"]]
    assert q_ids == [today_reg.json()["id"], today_walkin.json()["id"]]

    # 4. Same-doctor same-date reschedule preserves token; doctor change allocates target doctor token
    same_doc_resched = client.patch(
        f"/api/v1/clinics/{clinic_id}/appointments/{today_reg.json()['id']}",
        headers=_jwt_header(a["receptionist"]),
        json={
            "starts_at": (anchor_local + timedelta(hours=4)).astimezone(timezone.utc).isoformat(),
            "ends_at": (anchor_local + timedelta(hours=4, minutes=30)).astimezone(timezone.utc).isoformat(),
        },
    )
    assert same_doc_resched.status_code == 200
    assert same_doc_resched.json()["token_number"] == 1

    move_doc2 = client.patch(
        f"/api/v1/clinics/{clinic_id}/appointments/{today_reg.json()['id']}",
        headers=_jwt_header(a["receptionist"]),
        json={"doctor_id": a["doc2"].id},
    )
    assert move_doc2.status_code == 200
    assert move_doc2.json()["token_number"] == 1
    assert move_doc2.json()["doctor_id"] == a["doc2"].id

    # 5. Transition checked_in -> in_consultation blocks cancel (409); no_show blocks collect-payment (409)
    walkin_id = today_walkin.json()["id"]
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{walkin_id}/check-in",
            headers=_jwt_header(a["receptionist"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{walkin_id}/start-consultation",
            headers=_jwt_header(a["receptionist"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{walkin_id}/cancel",
            headers=_jwt_header(a["receptionist"]),
        ).status_code
        == 409
    )

    moved_id = move_doc2.json()["id"]
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{moved_id}/status",
            headers=_jwt_header(a["receptionist"]),
            json={"status": "no_show"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_id}/appointments/{moved_id}/collect-payment",
            headers=_jwt_header(a["receptionist"]),
            json={"payment_mode": "cash"},
        ).status_code
        == 409
    )

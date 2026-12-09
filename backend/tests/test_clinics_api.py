from datetime import date, time
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models import (
    Appointment,
    AppointmentStatus,
    Clinic,
    ClinicMembership,
    ClinicRole,
    Doctor,
    DoctorAvailability,
    DoctorTimeOff,
    Patient,
    User,
)
from app.schemas.clinic import ClinicCreateRequest, ClinicUpdateRequest
from app.services import clinic_service
from app.services.clinic_service import (
    ClinicTimezoneChangeConflictError,
    create_clinic_with_owner,
    update_clinic,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


@pytest.fixture
def db_session_factory(monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite DB at Alembic head with FK enforcement."""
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
        yield testing_session_local
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        engine.dispose()


@pytest.fixture
def client(db_session_factory) -> TestClient:
    return TestClient(app)


def _create_user(
    db_session_factory,
    *,
    email: str,
    full_name: str = "Test User",
    is_active: bool = True,
) -> User:
    with db_session_factory() as db:
        user = User(
            email=email,
            hashed_password=hash_password("ClinicPass#2026"),
            full_name=full_name,
            is_active=is_active,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _create_membership(
    db_session_factory,
    *,
    user_id: int,
    clinic_id: int,
    role: ClinicRole,
    is_active: bool = True,
) -> ClinicMembership:
    with db_session_factory() as db:
        membership = ClinicMembership(
            user_id=user_id,
            clinic_id=clinic_id,
            role=role,
            is_active=is_active,
        )
        db.add(membership)
        db.commit()
        db.refresh(membership)
        return membership


def _auth_header(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_create_clinic_success_normalizes_fields_and_creates_owner_membership(
    client: TestClient,
    db_session_factory,
) -> None:
    creator = _create_user(db_session_factory, email="owner@clinic.example")

    response = client.post(
        "/api/v1/clinics",
        headers=_auth_header(creator),
        json={
            "name": "  Oak Health Clinic  ",
            "slug": "  Oak-Clinic  ",
            "email": "  FrontDesk@OakClinic.COM ",
            "phone": "   ",
            "address": "  \t ",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["name"] == "Oak Health Clinic"
    assert payload["slug"] == "oak-clinic"
    assert payload["email"] == "frontdesk@oakclinic.com"
    assert payload["phone"] is None
    assert payload["address"] is None
    assert payload["timezone"] == "Asia/Kolkata"
    assert payload["is_active"] is True
    assert isinstance(payload["id"], int)

    with db_session_factory() as db:
        membership = db.scalar(
            select(ClinicMembership).where(
                ClinicMembership.clinic_id == payload["id"],
                ClinicMembership.user_id == creator.id,
            )
        )
        assert membership is not None
        assert membership.role == ClinicRole.OWNER
        assert membership.is_active is True


def test_create_clinic_requires_active_authenticated_user(
    client: TestClient,
    db_session_factory,
) -> None:
    unauthenticated = client.post(
        "/api/v1/clinics",
        json={"name": "No Auth Clinic", "slug": "no-auth"},
    )
    assert unauthenticated.status_code == 401

    inactive = _create_user(
        db_session_factory,
        email="inactive@clinic.example",
        is_active=False,
    )
    inactive_resp = client.post(
        "/api/v1/clinics",
        headers=_auth_header(inactive),
        json={"name": "Inactive Owner Clinic", "slug": "inactive-owner"},
    )
    assert inactive_resp.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"name": "   ", "slug": "valid-slug"},
        {"name": "Valid Clinic", "slug": "a"},
        {"name": "Valid Clinic", "slug": "-leading-hyphen"},
        {"name": "Valid Clinic", "slug": "trailing-hyphen-"},
        {"name": "Valid Clinic", "slug": "double--hyphen"},
        {"name": "Valid Clinic", "slug": "has_underscore"},
        {"name": "Valid Clinic", "slug": "has space"},
        {"name": "Valid Clinic", "slug": "valid-slug", "email": "not-an-email"},
        {"name": "Valid Clinic", "slug": "valid-slug", "id": 99},
        {"name": "Valid Clinic", "slug": "valid-slug", "is_active": False},
        {"name": "Valid Clinic", "slug": "valid-slug", "role": "owner"},
    ],
)
def test_create_clinic_rejects_invalid_and_protected_fields(
    client: TestClient,
    db_session_factory,
    body: dict,
) -> None:
    user = _create_user(db_session_factory, email="validator@clinic.example")
    response = client.post(
        "/api/v1/clinics",
        headers=_auth_header(user),
        json=body,
    )
    assert response.status_code == 422


def test_create_clinic_rejects_duplicate_slug_and_handles_race_condition(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user1 = _create_user(db_session_factory, email="first@clinic.example")
    user2 = _create_user(db_session_factory, email="second@clinic.example")

    first = client.post(
        "/api/v1/clinics",
        headers=_auth_header(user1),
        json={"name": "Oak Clinic", "slug": "Oak-Clinic"},
    )
    assert first.status_code == 201

    duplicate = client.post(
        "/api/v1/clinics",
        headers=_auth_header(user2),
        json={"name": "Another Oak", "slug": "  OAK-CLINIC  "},
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "A clinic with this slug already exists."}

    # Simulate a concurrent slug insert between pre-check and commit.
    real_slug_exists = clinic_service._slug_exists
    call_count = 0

    def racing_slug_exists(db: Session, slug: str, **kwargs) -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            with db_session_factory() as concurrent_db:
                concurrent_db.add(Clinic(name="Concurrent Clinic", slug=slug))
                concurrent_db.commit()
            return False
        return real_slug_exists(db, slug, **kwargs)

    monkeypatch.setattr(clinic_service, "_slug_exists", racing_slug_exists)

    race_resp = client.post(
        "/api/v1/clinics",
        headers=_auth_header(user2),
        json={"name": "Racing Clinic", "slug": "Race-Slug"},
    )
    assert race_resp.status_code == 409
    assert call_count == 2

    with db_session_factory() as db:
        memberships_for_user2 = db.scalars(
            select(ClinicMembership).where(ClinicMembership.user_id == user2.id)
        ).all()
        assert memberships_for_user2 == []


def test_create_clinic_rolls_back_clinic_if_membership_creation_fails(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="atomic@clinic.example")

    class _BoomError(RuntimeError):
        pass

    def failing_membership(*args, **kwargs):
        raise _BoomError("simulated membership failure")

    monkeypatch.setattr(clinic_service, "ClinicMembership", failing_membership)

    with db_session_factory() as db:
        payload = ClinicCreateRequest(name="Atomic Clinic", slug="atomic-clinic")
        with pytest.raises(_BoomError, match="simulated membership failure"):
            create_clinic_with_owner(db, owner=owner, payload=payload)

    with db_session_factory() as db:
        assert db.scalar(select(Clinic).where(Clinic.slug == "atomic-clinic")) is None


def test_create_clinic_reraises_non_slug_integrity_error_after_rollback(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="nondup@clinic.example")

    with db_session_factory() as db:
        rollback_called = False
        real_rollback = db.rollback

        def tracked_rollback() -> None:
            nonlocal rollback_called
            rollback_called = True
            real_rollback()

        def failing_commit() -> None:
            raise IntegrityError("INSERT INTO clinics", {}, Exception("other constraint"))

        monkeypatch.setattr(db, "rollback", tracked_rollback)
        monkeypatch.setattr(db, "commit", failing_commit)

        payload = ClinicCreateRequest(name="Other Error Clinic", slug="other-error")
        with pytest.raises(IntegrityError):
            create_clinic_with_owner(db, owner=owner, payload=payload)

        assert rollback_called is True


@pytest.mark.parametrize(
    "role",
    [
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.DOCTOR,
        ClinicRole.RECEPTIONIST,
    ],
)
def test_get_clinic_allows_all_active_members(
    client: TestClient,
    db_session_factory,
    role: ClinicRole,
) -> None:
    owner = _create_user(db_session_factory, email="creator@clinic.example")
    created = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Care Clinic", "slug": "care-clinic"},
    ).json()

    if role == ClinicRole.OWNER:
        actor = owner
    else:
        actor = _create_user(db_session_factory, email=f"{role.value}@clinic.example")
        _create_membership(
            db_session_factory,
            user_id=actor.id,
            clinic_id=created["id"],
            role=role,
        )

    resp = client.get(f"/api/v1/clinics/{created['id']}", headers=_auth_header(actor))
    assert resp.status_code == 200
    assert resp.json()["slug"] == "care-clinic"


def test_get_clinic_rejects_non_member_nonexistent_inactive_membership_and_unauth(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="get-owner@clinic.example")
    outsider = _create_user(db_session_factory, email="outsider@clinic.example")
    inactive_member = _create_user(
        db_session_factory,
        email="inactive-member@clinic.example",
    )

    clinic = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Private Clinic", "slug": "private-clinic"},
    ).json()
    _create_membership(
        db_session_factory,
        user_id=inactive_member.id,
        clinic_id=clinic["id"],
        role=ClinicRole.DOCTOR,
        is_active=False,
    )

    assert client.get(f"/api/v1/clinics/{clinic['id']}").status_code == 401
    assert (
        client.get(
            f"/api/v1/clinics/{clinic['id']}",
            headers=_auth_header(outsider),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/clinics/999999",
            headers=_auth_header(owner),
        ).status_code
        == 403
    )
    inactive_resp = client.get(
        f"/api/v1/clinics/{clinic['id']}",
        headers=_auth_header(inactive_member),
    )
    assert inactive_resp.status_code == 403
    assert inactive_resp.json() == {"detail": "Your clinic membership is inactive."}


def test_update_clinic_role_permissions_partial_updates_and_validations(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="upd-owner@clinic.example")
    admin = _create_user(db_session_factory, email="upd-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="upd-doctor@clinic.example")
    receptionist = _create_user(db_session_factory, email="upd-recep@clinic.example")
    outsider = _create_user(db_session_factory, email="upd-outsider@clinic.example")

    clinic_a = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={
            "name": "Oak Clinic",
            "slug": "oak-clinic",
            "email": "info@oak.example",
            "phone": "+1-555-0100",
            "address": "100 Oak St",
        },
    ).json()
    clinic_b = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Pine Clinic", "slug": "pine-clinic"},
    ).json()

    _create_membership(
        db_session_factory,
        user_id=admin.id,
        clinic_id=clinic_a["id"],
        role=ClinicRole.ADMIN,
    )
    _create_membership(
        db_session_factory,
        user_id=doctor.id,
        clinic_id=clinic_a["id"],
        role=ClinicRole.DOCTOR,
    )
    _create_membership(
        db_session_factory,
        user_id=receptionist.id,
        clinic_id=clinic_a["id"],
        role=ClinicRole.RECEPTIONIST,
    )

    # Doctor, receptionist, and outsider cannot update.
    for blocked in (doctor, receptionist, outsider):
        resp = client.patch(
            f"/api/v1/clinics/{clinic_a['id']}",
            headers=_auth_header(blocked),
            json={"name": "Blocked Update"},
        )
        assert resp.status_code == 403

    # Admin can partially update, clear optional fields, and keep same slug.
    admin_resp = client.patch(
        f"/api/v1/clinics/{clinic_a['id']}",
        headers=_auth_header(admin),
        json={
            "name": "  Oak Medical Center  ",
            "slug": "OAK-CLINIC",
            "phone": "   ",
            "address": None,
        },
    )
    assert admin_resp.status_code == 200
    updated = admin_resp.json()
    assert updated["name"] == "Oak Medical Center"
    assert updated["slug"] == "oak-clinic"
    assert updated["email"] == "info@oak.example"
    assert updated["phone"] is None
    assert updated["address"] is None

    # Owner can change slug (normalized from uppercase) and clear email.
    owner_resp = client.patch(
        f"/api/v1/clinics/{clinic_a['id']}",
        headers=_auth_header(owner),
        json={"slug": "New-Oak-Clinic", "email": None},
    )
    assert owner_resp.status_code == 200
    assert owner_resp.json()["slug"] == "new-oak-clinic"
    assert owner_resp.json()["email"] is None

    # Duplicate slug against another clinic returns 409.
    dup_slug = client.patch(
        f"/api/v1/clinics/{clinic_a['id']}",
        headers=_auth_header(owner),
        json={"slug": "Pine-Clinic"},
    )
    assert dup_slug.status_code == 409

    # Empty PATCH, null required fields, and protected/unexpected fields return 422.
    for invalid_patch in (
        {},
        {"name": None},
        {"slug": None},
        {"id": 999},
        {"is_active": False},
        {"role": "doctor"},
        {"user_id": outsider.id},
    ):
        invalid_resp = client.patch(
            f"/api/v1/clinics/{clinic_a['id']}",
            headers=_auth_header(owner),
            json=invalid_patch,
        )
        assert invalid_resp.status_code == 422


def test_update_clinic_slug_race_condition_returns_409(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="patch-race@clinic.example")
    clinic_a = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Clinic One", "slug": "clinic-one"},
    ).json()
    client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Clinic Two", "slug": "clinic-two"},
    )

    real_slug_exists = clinic_service._slug_exists
    call_count = 0

    def racing_slug_exists(db: Session, slug: str, **kwargs) -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return False
        return real_slug_exists(db, slug, **kwargs)

    monkeypatch.setattr(clinic_service, "_slug_exists", racing_slug_exists)

    resp = client.patch(
        f"/api/v1/clinics/{clinic_a['id']}",
        headers=_auth_header(owner),
        json={"slug": "clinic-two"},
    )
    assert resp.status_code == 409
    assert resp.json() == {"detail": "A clinic with this slug already exists."}
    assert call_count == 2


def test_deactivate_clinic_is_owner_only_and_blocks_subsequent_access(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="deact-owner@clinic.example")
    admin = _create_user(db_session_factory, email="deact-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="deact-doctor@clinic.example")
    receptionist = _create_user(db_session_factory, email="deact-recep@clinic.example")
    outsider = _create_user(db_session_factory, email="deact-outsider@clinic.example")

    clinic = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Closing Clinic", "slug": "closing-clinic"},
    ).json()
    other_clinic = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "Active Sibling", "slug": "active-sibling"},
    ).json()

    for user, role in (
        (admin, ClinicRole.ADMIN),
        (doctor, ClinicRole.DOCTOR),
        (receptionist, ClinicRole.RECEPTIONIST),
    ):
        _create_membership(
            db_session_factory,
            user_id=user.id,
            clinic_id=clinic["id"],
            role=role,
        )

    for non_owner in (admin, doctor, receptionist, outsider):
        denied = client.post(
            f"/api/v1/clinics/{clinic['id']}/deactivate",
            headers=_auth_header(non_owner),
        )
        assert denied.status_code == 403

    deactivated = client.post(
        f"/api/v1/clinics/{clinic['id']}/deactivate",
        headers=_auth_header(owner),
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["id"] == clinic["id"]
    assert deactivated.json()["is_active"] is False

    # Soft-deactivated clinic remains in DB.
    with db_session_factory() as db:
        persisted = db.get(Clinic, clinic["id"])
        assert persisted is not None
        assert persisted.is_active is False

    # Inactive clinic is inaccessible via GET, PATCH, and deactivate even for owner.
    for method, url, kwargs in (
        ("get", f"/api/v1/clinics/{clinic['id']}", {}),
        (
            "patch",
            f"/api/v1/clinics/{clinic['id']}",
            {"json": {"name": "After Close"}},
        ),
        ("post", f"/api/v1/clinics/{clinic['id']}/deactivate", {}),
    ):
        resp = getattr(client, method)(url, headers=_auth_header(owner), **kwargs)
        assert resp.status_code == 403
        assert resp.json() == {"detail": "This clinic is inactive."}

    # Sibling active clinic remains accessible.
    sibling_resp = client.get(
        f"/api/v1/clinics/{other_clinic['id']}",
        headers=_auth_header(owner),
    )
    assert sibling_resp.status_code == 200


def test_clinic_timezone_validation_and_change_restrictions(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="tz-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="tz-doc@clinic.example")

    # Reject invalid / wrong-case / non-IANA / empty timezones on create.
    for bad_tz in (
        "",
        "   ",
        "asia/kolkata",
        "AMERICA/NEW_YORK",
        "Invalid/Zone",
        "UTC+05:30",
        "localtime",
    ):
        bad_resp = client.post(
            "/api/v1/clinics",
            headers=_auth_header(owner),
            json={"name": "Bad TZ", "slug": "bad-tz", "timezone": bad_tz},
        )
        assert bad_resp.status_code == 422

    # Valid IANA timezone (including valid IANA alias) is preserved with exact casing.
    created = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={
            "name": "NY Clinic",
            "slug": "ny-clinic",
            "timezone": "  America/New_York  ",
        },
    )
    assert created.status_code == 201
    clinic_id = created.json()["id"]
    assert created.json()["timezone"] == "America/New_York"

    alias_clinic = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={
            "name": "Alias Clinic",
            "slug": "alias-clinic",
            "timezone": "Asia/Calcutta",
        },
    )
    assert alias_clinic.status_code == 201
    assert alias_clinic.json()["timezone"] == "Asia/Calcutta"

    # Reject null/invalid timezone on PATCH; allow valid change while empty.
    for bad_patch in ({"timezone": None}, {"timezone": "asia/kolkata"}, {"timezone": "Mars/Phobos"}):
        assert (
            client.patch(
                f"/api/v1/clinics/{clinic_id}",
                headers=_auth_header(owner),
                json=bad_patch,
            ).status_code
            == 422
        )

    switched = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"timezone": "Europe/London"},
    )
    assert switched.status_code == 200
    assert switched.json()["timezone"] == "Europe/London"

    # Create doctor + patient to test each blocking record category.
    doc_m = _create_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic_id, role=ClinicRole.DOCTOR
    )
    with db_session_factory() as db:
        doc = Doctor(clinic_id=clinic_id, clinic_membership_id=doc_m.id)
        pat = Patient(clinic_id=clinic_id, full_name="TZ Patient")
        db.add_all([doc, pat])
        db.commit()
        db.refresh(doc)
        db.refresh(pat)

    # 1. Availability record (even inactive) blocks timezone change with 409.
    with db_session_factory() as db:
        avail = DoctorAvailability(
            clinic_id=clinic_id,
            doctor_id=doc.id,
            day_of_week=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
            is_active=False,
        )
        db.add(avail)
        db.commit()
        avail_id = avail.id

    conflict_avail = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"timezone": "Asia/Kolkata"},
    )
    assert conflict_avail.status_code == 409
    assert "availability" in conflict_avail.json()["detail"].lower()

    # Updating another field while resending the SAME timezone still succeeds.
    noop_tz = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"name": "London Medical", "timezone": "Europe/London"},
    )
    assert noop_tz.status_code == 200
    assert noop_tz.json()["name"] == "London Medical"
    assert noop_tz.json()["timezone"] == "Europe/London"

    with db_session_factory() as db:
        row = db.get(DoctorAvailability, avail_id)
        assert row is not None
        db.delete(row)
        db.commit()

    # 2. Time-off record (even inactive) blocks timezone change with 409.
    with db_session_factory() as db:
        time_off = DoctorTimeOff(
            clinic_id=clinic_id,
            doctor_id=doc.id,
            start_date=date(2027, 5, 1),
            end_date=date(2027, 5, 1),
            is_active=False,
        )
        db.add(time_off)
        db.commit()
        time_off_id = time_off.id

    conflict_time_off = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"timezone": "Asia/Kolkata"},
    )
    assert conflict_time_off.status_code == 409

    with db_session_factory() as db:
        row = db.get(DoctorTimeOff, time_off_id)
        assert row is not None
        db.delete(row)
        db.commit()

    # 3. Appointment record (even cancelled) blocks timezone change with 409.
    with db_session_factory() as db:
        from datetime import datetime, timezone

        appt = Appointment(
            clinic_id=clinic_id,
            patient_id=pat.id,
            doctor_id=doc.id,
            starts_at=datetime(2027, 5, 3, 9, 0, tzinfo=timezone.utc),
            ends_at=datetime(2027, 5, 3, 9, 30, tzinfo=timezone.utc),
            status=AppointmentStatus.CANCELLED.value,
            created_by_user_id=owner.id,
        )
        db.add(appt)
        db.commit()

    conflict_appt = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"timezone": "Asia/Kolkata"},
    )
    assert conflict_appt.status_code == 409

    # Capture actual executed ORM locking queries inside clinic_service.update_clinic().
    with db_session_factory() as db:
        locked_ops: list[tuple[str, str]] = []

        def _record_locks(execute_state) -> None:
            stmt = execute_state.statement
            for_update_arg = getattr(stmt, "_for_update_arg", None)
            if for_update_arg is None:
                return
            compiled = str(stmt.compile(dialect=mysql.dialect()))
            sql_lower = compiled.lower()
            table = next(
                (
                    candidate
                    for candidate in (
                        "doctor_availabilities",
                        "doctor_time_off",
                        "appointments",
                        "clinics",
                    )
                    if f"from {candidate}" in sql_lower
                ),
                "unknown",
            )
            locked_ops.append((table, compiled))

        event.listen(db, "do_orm_execute", _record_locks)
        clinic_row = db.get(Clinic, clinic_id)
        assert clinic_row is not None
        with pytest.raises(ClinicTimezoneChangeConflictError):
            update_clinic(
                db,
                clinic=clinic_row,
                payload=ClinicUpdateRequest(timezone="Asia/Kolkata"),
            )
        assert [op[0] for op in locked_ops] == [
            "clinics",
            "doctor_availabilities",
            "doctor_time_off",
            "appointments",
        ]
        assert locked_ops[0][1].endswith("FOR UPDATE")
        assert all(op[1].endswith("LOCK IN SHARE MODE") for op in locked_ops[1:])


def test_clinic_timezone_update_rollback_and_deadlock_retry(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="tz-retry-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="tz-retry-doc@clinic.example")
    with db_session_factory() as db:
        clinic = create_clinic_with_owner(
            db,
            owner=owner,
            payload=ClinicCreateRequest(
                name="Retry TZ Clinic",
                slug="retry-tz-clinic",
                timezone="Asia/Kolkata",
            ),
        )
        doc_m = ClinicMembership(
            user_id=doc_user.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
        )
        db.add(doc_m)
        db.flush()
        doc = Doctor(clinic_id=clinic.id, clinic_membership_id=doc_m.id)
        db.add(doc)
        db.flush()
        avail = DoctorAvailability(
            clinic_id=clinic.id,
            doctor_id=doc.id,
            day_of_week=0,
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        db.add(avail)
        db.commit()
        clinic_id, avail_id = clinic.id, avail.id

    # 1. Verify db.rollback() runs on ClinicTimezoneChangeConflictError.
    with db_session_factory() as db:
        clinic_obj = db.get(Clinic, clinic_id)
        assert clinic_obj is not None
        rollback_count = 0
        real_rollback = db.rollback

        def _count_rb() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "rollback", _count_rb)
        with pytest.raises(ClinicTimezoneChangeConflictError):
            update_clinic(
                db,
                clinic=clinic_obj,
                payload=ClinicUpdateRequest(timezone="UTC"),
            )
        assert rollback_count == 1

    # Remove availability so timezone change is eligible.
    with db_session_factory() as db:
        row = db.get(DoctorAvailability, avail_id)
        assert row is not None
        db.delete(row)
        db.commit()

    class _FakeMySQLException(Exception):
        def __init__(self, errno: int) -> None:
            super().__init__(f"MySQL error {errno}")
            self.args = (errno, "Deadlock")

    # 2. Bounded 3-attempt MySQL 1213 deadlock retry succeeds on attempt 3 with 2 rollbacks.
    with db_session_factory() as db:
        clinic_obj = db.get(Clinic, clinic_id)
        assert clinic_obj is not None
        commit_attempts = 0
        rollback_count = 0
        real_commit = db.commit
        real_rollback = db.rollback

        def _deadlock_twice() -> None:
            nonlocal commit_attempts
            commit_attempts += 1
            if commit_attempts < 3:
                raise OperationalError("UPDATE clinics", {}, _FakeMySQLException(1213))
            real_commit()

        def _count_rb_1213() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", _deadlock_twice)
        monkeypatch.setattr(db, "rollback", _count_rb_1213)
        updated = update_clinic(
            db,
            clinic=clinic_obj,
            payload=ClinicUpdateRequest(timezone="America/New_York"),
        )
        assert updated.timezone == "America/New_York"
        assert commit_attempts == 3
        assert rollback_count == 2

    # 3. Exhausting 3 attempts on 1213 rolls back 3 times and raises OperationalError; 1205 does not retry.
    for errno, expected_attempts in ((1213, 3), (1205, 1)):
        with db_session_factory() as db:
            clinic_obj = db.get(Clinic, clinic_id)
            assert clinic_obj is not None
            commit_attempts = 0
            rollback_count = 0
            real_rollback = db.rollback

            def _fail_commit(err: int = errno) -> None:
                nonlocal commit_attempts
                commit_attempts += 1
                raise OperationalError("UPDATE clinics", {}, _FakeMySQLException(err))

            def _count_rb_fail() -> None:
                nonlocal rollback_count
                rollback_count += 1
                real_rollback()

            monkeypatch.setattr(db, "commit", _fail_commit)
            monkeypatch.setattr(db, "rollback", _count_rb_fail)
            with pytest.raises(OperationalError):
                update_clinic(
                    db,
                    clinic=clinic_obj,
                    payload=ClinicUpdateRequest(timezone="Europe/London"),
                )
            assert commit_attempts == expected_attempts
            assert rollback_count == expected_attempts


def test_list_my_clinics_returns_only_active_user_clinics_with_role_and_membership_id(
    client: TestClient,
    db_session_factory,
) -> None:
    unauth = client.get("/api/v1/clinics")
    assert unauth.status_code == 401

    user_a = _create_user(db_session_factory, email="usera@clinic.example")
    user_b = _create_user(db_session_factory, email="userb@clinic.example")

    with db_session_factory() as db:
        c1 = Clinic(name="Clinic One", slug="clinic-one", timezone="Asia/Kolkata", is_active=True)
        c2 = Clinic(name="Clinic Two", slug="clinic-two", timezone="UTC", is_active=True)
        c3 = Clinic(name="Clinic Three", slug="clinic-three", timezone="UTC", is_active=True)
        c4 = Clinic(name="Clinic Four Inactive", slug="clinic-four", timezone="UTC", is_active=False)
        c5 = Clinic(name="Clinic Five Other", slug="clinic-five", timezone="UTC", is_active=True)
        db.add_all([c1, c2, c3, c4, c5])
        db.flush()

        m1 = ClinicMembership(user_id=user_a.id, clinic_id=c1.id, role=ClinicRole.OWNER, is_active=True)
        m2 = ClinicMembership(user_id=user_a.id, clinic_id=c2.id, role=ClinicRole.RECEPTIONIST, is_active=True)
        m3 = ClinicMembership(user_id=user_a.id, clinic_id=c3.id, role=ClinicRole.DOCTOR, is_active=False)
        m4 = ClinicMembership(user_id=user_a.id, clinic_id=c4.id, role=ClinicRole.ADMIN, is_active=True)
        m5 = ClinicMembership(user_id=user_b.id, clinic_id=c5.id, role=ClinicRole.OWNER, is_active=True)
        db.add_all([m1, m2, m3, m4, m5])
        db.commit()
        c1_id, c2_id, m1_id, m2_id = c1.id, c2.id, m1.id, m2.id

    res = client.get("/api/v1/clinics", headers=_auth_header(user_a))
    assert res.status_code == 200
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert "cache-control" not in {k.lower() for k in res.headers.keys()}

    items = res.json()
    assert [item["id"] for item in items] == [c1_id, c2_id]
    assert items[0]["role"] == "owner"
    assert items[0]["membership_id"] == m1_id
    assert items[1]["role"] == "receptionist"
    assert items[1]["membership_id"] == m2_id


def test_patch_clinic_clears_email_with_empty_string_and_deactivate_retries_deadlock(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.clinic_membership_service import InactiveClinicError
    from app.services.clinic_service import deactivate_clinic

    owner = _create_user(db_session_factory, email="clear-owner@clinic.example")
    clinic_res = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={
            "name": "Clear Email Clinic",
            "slug": "clear-email-clinic",
            "email": "desk@clear.example",
        },
    )
    assert clinic_res.status_code == 201
    clinic_id = clinic_res.json()["id"]

    cleared = client.patch(
        f"/api/v1/clinics/{clinic_id}",
        headers=_auth_header(owner),
        json={"email": "   "},
    )
    assert cleared.status_code == 200
    assert cleared.json()["email"] is None

    class _FakeDeadlock(Exception):
        def __init__(self, errno: int) -> None:
            self.args = (errno, "Deadlock")

    with db_session_factory() as db:
        clinic_obj = db.get(Clinic, clinic_id)
        assert clinic_obj is not None
        attempts = 0
        real_commit = db.commit

        def _commit_deadlock_once() -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OperationalError("UPDATE clinics", {}, _FakeDeadlock(1213))
            real_commit()

        monkeypatch.setattr(db, "commit", _commit_deadlock_once)
        deact = deactivate_clinic(db, clinic=clinic_obj)
        assert deact.is_active is False
        assert attempts == 2

        with pytest.raises(InactiveClinicError):
            deactivate_clinic(db, clinic=clinic_obj)

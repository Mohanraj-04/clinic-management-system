from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models import Clinic, ClinicMembership, ClinicRole, User
from app.schemas.clinic import ClinicCreateRequest
from app.services import clinic_service
from app.services.clinic_service import create_clinic_with_owner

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

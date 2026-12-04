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
from app.models import Clinic, ClinicMembership, ClinicRole, User
from app.schemas.clinic_membership import (
    ClinicMemberAddRequest,
    ClinicMemberRoleUpdateRequest,
)
from app.services import clinic_membership_service
from app.services.clinic_membership_service import add_clinic_member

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


def _create_clinic(
    db_session_factory,
    *,
    name: str,
    slug: str,
    is_active: bool = True,
) -> Clinic:
    with db_session_factory() as db:
        clinic = Clinic(name=name, slug=slug, is_active=is_active)
        db.add(clinic)
        db.commit()
        db.refresh(clinic)
        return clinic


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


@pytest.mark.parametrize(
    "role",
    [
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.DOCTOR,
        ClinicRole.RECEPTIONIST,
    ],
)
def test_list_members_allows_active_clinic_members_and_filters_inactive_and_other_clinics(
    client: TestClient,
    db_session_factory,
    role: ClinicRole,
) -> None:
    actor = _create_user(db_session_factory, email=f"{role.value}@clinic.example")
    colleague = _create_user(db_session_factory, email="colleague@clinic.example")
    inactive_member_user = _create_user(
        db_session_factory,
        email="former@clinic.example",
    )
    other_clinic_user = _create_user(
        db_session_factory,
        email="other@clinic.example",
    )

    clinic_a = _create_clinic(db_session_factory, name="Clinic A", slug="clinic-a")
    clinic_b = _create_clinic(db_session_factory, name="Clinic B", slug="clinic-b")

    _create_membership(
        db_session_factory,
        user_id=actor.id,
        clinic_id=clinic_a.id,
        role=role,
    )
    _create_membership(
        db_session_factory,
        user_id=colleague.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.DOCTOR if role != ClinicRole.DOCTOR else ClinicRole.ADMIN,
    )
    _create_membership(
        db_session_factory,
        user_id=inactive_member_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
        is_active=False,
    )
    _create_membership(
        db_session_factory,
        user_id=other_clinic_user.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.OWNER,
    )

    resp = client.get(
        f"/api/v1/clinics/{clinic_a.id}/members",
        headers=_auth_header(actor),
    )
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 2
    assert {item["user"]["email"] for item in items} == {
        actor.email,
        colleague.email,
    }
    for item in items:
        assert item["clinic_id"] == clinic_a.id
        assert item["is_active"] is True
        assert set(item["user"].keys()) == {"id", "email", "full_name", "is_active"}
        assert "hashed_password" not in item["user"]
        assert "password" not in item["user"]


def test_list_members_rejects_unauthenticated_non_member_inactive_member_and_inactive_clinic(
    client: TestClient,
    db_session_factory,
) -> None:
    outsider = _create_user(db_session_factory, email="outsider@clinic.example")
    inactive_member = _create_user(db_session_factory, email="inactive@clinic.example")
    owner = _create_user(db_session_factory, email="owner@clinic.example")

    clinic = _create_clinic(db_session_factory, name="Active Clinic", slug="active")
    inactive_clinic = _create_clinic(
        db_session_factory,
        name="Closed Clinic",
        slug="closed",
        is_active=False,
    )

    _create_membership(
        db_session_factory,
        user_id=inactive_member.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
        is_active=False,
    )
    _create_membership(
        db_session_factory,
        user_id=owner.id,
        clinic_id=inactive_clinic.id,
        role=ClinicRole.OWNER,
    )

    assert client.get(f"/api/v1/clinics/{clinic.id}/members").status_code == 401
    assert (
        client.get(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(outsider),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(inactive_member),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/clinics/{inactive_clinic.id}/members",
            headers=_auth_header(owner),
        ).status_code
        == 403
    )


def test_add_member_permissions_normalization_and_validation(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="add-owner@clinic.example")
    admin = _create_user(db_session_factory, email="add-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="add-doctor@clinic.example")
    receptionist = _create_user(db_session_factory, email="add-recep@clinic.example")
    outsider = _create_user(db_session_factory, email="add-outsider@clinic.example")

    candidate_doc = _create_user(db_session_factory, email="newdoc@clinic.example")
    candidate_admin = _create_user(db_session_factory, email="newadmin@clinic.example")
    candidate_owner = _create_user(db_session_factory, email="newowner@clinic.example")
    inactive_global = _create_user(
        db_session_factory,
        email="disabled@clinic.example",
        is_active=False,
    )

    clinic = _create_clinic(db_session_factory, name="Add Clinic", slug="add-clinic")
    _create_membership(
        db_session_factory,
        user_id=owner.id,
        clinic_id=clinic.id,
        role=ClinicRole.OWNER,
    )
    _create_membership(
        db_session_factory,
        user_id=admin.id,
        clinic_id=clinic.id,
        role=ClinicRole.ADMIN,
    )
    _create_membership(
        db_session_factory,
        user_id=doctor.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )
    _create_membership(
        db_session_factory,
        user_id=receptionist.id,
        clinic_id=clinic.id,
        role=ClinicRole.RECEPTIONIST,
    )

    # Doctor, receptionist, and outsider cannot add members.
    for blocked in (doctor, receptionist, outsider):
        resp = client.post(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(blocked),
            json={"email": candidate_doc.email, "role": "doctor"},
        )
        assert resp.status_code == 403

    # Admin can add doctor/admin/receptionist with normalized email, but NOT owner.
    admin_adds_doc = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(admin),
        json={"email": "  NewDoc@Clinic.EXAMPLE  ", "role": "doctor"},
    )
    assert admin_adds_doc.status_code == 201
    assert admin_adds_doc.json()["role"] == "doctor"
    assert admin_adds_doc.json()["user"]["email"] == "newdoc@clinic.example"

    admin_adds_admin = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(admin),
        json={"email": candidate_admin.email, "role": "admin"},
    )
    assert admin_adds_admin.status_code == 201

    admin_adds_owner = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(admin),
        json={"email": candidate_owner.email, "role": "owner"},
    )
    assert admin_adds_owner.status_code == 403
    assert admin_adds_owner.json() == {
        "detail": "Only clinic owners can assign the owner role."
    }

    # Owner can add an additional owner.
    owner_adds_owner = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(owner),
        json={"email": candidate_owner.email, "role": "owner"},
    )
    assert owner_adds_owner.status_code == 201
    assert owner_adds_owner.json()["role"] == "owner"

    # Missing user returns 404 and does not create a global User.
    missing_user = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(owner),
        json={"email": "doesnotexist@clinic.example", "role": "doctor"},
    )
    assert missing_user.status_code == 404
    with db_session_factory() as db:
        assert (
            db.scalar(
                select(User).where(User.email == "doesnotexist@clinic.example")
            )
            is None
        )

    # Inactive global user returns 409 Conflict.
    inactive_user_resp = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(owner),
        json={"email": inactive_global.email, "role": "receptionist"},
    )
    assert inactive_user_resp.status_code == 409

    # Invalid role or extra fields return 422.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(owner),
            json={"email": "x@clinic.example", "role": "superadmin"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(owner),
            json={"email": "x@clinic.example", "role": "doctor", "is_active": False},
        ).status_code
        == 422
    )


def test_add_member_rejects_active_and_inactive_duplicates_and_race_conditions(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="dup-owner@clinic.example")
    active_user = _create_user(db_session_factory, email="active-dup@clinic.example")
    inactive_user = _create_user(
        db_session_factory, email="inactive-dup@clinic.example"
    )
    race_user = _create_user(db_session_factory, email="race-dup@clinic.example")

    clinic = _create_clinic(db_session_factory, name="Dup Clinic", slug="dup-clinic")
    owner_m = _create_membership(
        db_session_factory,
        user_id=owner.id,
        clinic_id=clinic.id,
        role=ClinicRole.OWNER,
    )
    _create_membership(
        db_session_factory,
        user_id=active_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
        is_active=True,
    )
    _create_membership(
        db_session_factory,
        user_id=inactive_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
        is_active=False,
    )

    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/members",
            headers=_auth_header(owner),
            json={"email": active_user.email, "role": "admin"},
        ).status_code
        == 409
    )

    # Inactive membership must NOT be silently reactivated by POST.
    inactive_dup = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(owner),
        json={"email": inactive_user.email, "role": "doctor"},
    )
    assert inactive_dup.status_code == 409
    with db_session_factory() as db:
        refetched = db.scalar(
            select(ClinicMembership).where(
                ClinicMembership.user_id == inactive_user.id,
                ClinicMembership.clinic_id == clinic.id,
            )
        )
        assert refetched is not None
        assert refetched.is_active is False

    # Simulate concurrent add race between pre-check and commit.
    real_exists = clinic_membership_service._membership_exists
    call_count = 0

    def racing_exists(db: Session, *, user_id: int, clinic_id: int) -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            with db_session_factory() as concurrent_db:
                concurrent_db.add(
                    ClinicMembership(
                        user_id=user_id,
                        clinic_id=clinic_id,
                        role=ClinicRole.RECEPTIONIST,
                    )
                )
                concurrent_db.commit()
            return False
        return real_exists(db, user_id=user_id, clinic_id=clinic_id)

    monkeypatch.setattr(clinic_membership_service, "_membership_exists", racing_exists)

    race_resp = client.post(
        f"/api/v1/clinics/{clinic.id}/members",
        headers=_auth_header(owner),
        json={"email": race_user.email, "role": "doctor"},
    )
    assert race_resp.status_code == 409
    assert call_count == 2

    # Non-duplicate IntegrityError must rollback and re-raise.
    monkeypatch.setattr(clinic_membership_service, "_membership_exists", real_exists)
    other_user = _create_user(db_session_factory, email="nondup@clinic.example")
    with db_session_factory() as db:
        rollback_called = False
        real_rollback = db.rollback

        def tracked_rollback() -> None:
            nonlocal rollback_called
            rollback_called = True
            real_rollback()

        def failing_commit() -> None:
            raise IntegrityError("INSERT", {}, Exception("other constraint"))

        monkeypatch.setattr(db, "rollback", tracked_rollback)
        monkeypatch.setattr(db, "commit", failing_commit)

        with pytest.raises(IntegrityError):
            add_clinic_member(
                db,
                actor_membership=owner_m,
                payload=ClinicMemberAddRequest(
                    email=other_user.email,
                    role=ClinicRole.DOCTOR,
                ),
            )
        assert rollback_called is True


def test_update_member_role_safeguards_and_cross_clinic_isolation(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner1 = _create_user(db_session_factory, email="role-owner1@clinic.example")
    owner2 = _create_user(db_session_factory, email="role-owner2@clinic.example")
    admin = _create_user(db_session_factory, email="role-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="role-doc@clinic.example")
    inactive_user = _create_user(db_session_factory, email="role-inactive@clinic.example")
    other_clinic_user = _create_user(db_session_factory, email="role-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Role Clinic A", slug="role-a")
    clinic_b = _create_clinic(db_session_factory, name="Role Clinic B", slug="role-b")

    owner1_m = _create_membership(
        db_session_factory, user_id=owner1.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    admin_m = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    inactive_m = _create_membership(
        db_session_factory,
        user_id=inactive_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
        is_active=False,
    )
    other_m = _create_membership(
        db_session_factory,
        user_id=other_clinic_user.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.DOCTOR,
    )

    # Doctor cannot change roles.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{admin_m.id}",
            headers=_auth_header(doctor),
            json={"role": "receptionist"},
        ).status_code
        == 403
    )

    # Self-role change is forbidden for both owner and admin.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}",
            headers=_auth_header(owner1),
            json={"role": "admin"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{admin_m.id}",
            headers=_auth_header(admin),
            json={"role": "owner"},
        ).status_code
        == 403
    )

    # Admin cannot modify an owner or promote a member to owner.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}",
            headers=_auth_header(admin),
            json={"role": "admin"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{doc_m.id}",
            headers=_auth_header(admin),
            json={"role": "owner"},
        ).status_code
        == 403
    )

    # Admin can change non-owner roles.
    admin_updates_doc = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{doc_m.id}",
        headers=_auth_header(admin),
        json={"role": "receptionist"},
    )
    assert admin_updates_doc.status_code == 200
    assert admin_updates_doc.json()["role"] == "receptionist"

    # Cannot change role of an inactive membership.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{inactive_m.id}",
            headers=_auth_header(owner1),
            json={"role": "admin"},
        ).status_code
        == 409
    )

    # Cross-clinic IDOR returns 404.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{other_m.id}",
            headers=_auth_header(owner1),
            json={"role": "admin"},
        ).status_code
        == 404
    )

    # Owner promotes another active member (owner2) to owner, then can demote owner2;
    # last active owner cannot be demoted.
    owner2_m = _create_membership(
        db_session_factory, user_id=owner2.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    promote_resp = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner2_m.id}",
        headers=_auth_header(owner1),
        json={"role": "owner"},
    )
    assert promote_resp.status_code == 200
    assert promote_resp.json()["role"] == "owner"

    # Now owner2 can demote owner1 because 2 active owners exist.
    demote_owner1 = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}",
        headers=_auth_header(owner2),
        json={"role": "admin"},
    )
    assert demote_owner1.status_code == 200
    assert demote_owner1.json()["role"] == "admin"

    # owner2 is now the last active owner: even after promotion attempt? Self is 403;
    # promote owner1 back, deactivate owner1? Instead verify last-owner check via service/API:
    # owner1 promoted back -> owner1 demotes owner2 -> ok; if only 1 owner left and another owner
    # couldn't exist, test single-owner demotion directly at service level as well.
    client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}",
        headers=_auth_header(owner2),
        json={"role": "owner"},
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/members/{owner2_m.id}",
            headers=_auth_header(owner1),
            json={"role": "doctor"},
        ).status_code
        == 200
    )

    # Last active owner cannot be demoted (guardrail verified even if 2 owners race).
    monkeypatch.setattr(
        clinic_membership_service,
        "_count_locked_active_owners",
        lambda db, *, clinic_id: 1,
    )
    client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner2_m.id}",
        headers=_auth_header(owner1),
        json={"role": "owner"},
    )
    last_owner_demotion = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner2_m.id}",
        headers=_auth_header(owner1),
        json={"role": "admin"},
    )
    assert last_owner_demotion.status_code == 409
    assert last_owner_demotion.json() == {
        "detail": "Cannot demote the last active owner of the clinic."
    }


def test_deactivate_member_safeguards_and_scope_isolation(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner1 = _create_user(db_session_factory, email="deact-owner1@clinic.example")
    owner2 = _create_user(db_session_factory, email="deact-owner2@clinic.example")
    admin = _create_user(db_session_factory, email="deact-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="deact-doc@clinic.example")
    other_user = _create_user(db_session_factory, email="deact-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Deact A", slug="deact-a")
    clinic_b = _create_clinic(db_session_factory, name="Deact B", slug="deact-b")

    owner1_m = _create_membership(
        db_session_factory, user_id=owner1.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    owner2_m = _create_membership(
        db_session_factory, user_id=owner2.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    admin_m = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    doc_clinic_b_m = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic_b.id, role=ClinicRole.DOCTOR
    )
    other_b_m = _create_membership(
        db_session_factory, user_id=other_user.id, clinic_id=clinic_b.id, role=ClinicRole.ADMIN
    )

    # Doctor cannot deactivate anyone; self-deactivation is forbidden.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{admin_m.id}/deactivate",
            headers=_auth_header(doctor),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{admin_m.id}/deactivate",
            headers=_auth_header(admin),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}/deactivate",
            headers=_auth_header(owner1),
        ).status_code
        == 403
    )

    # Admin cannot deactivate an owner.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{owner1_m.id}/deactivate",
            headers=_auth_header(admin),
        ).status_code
        == 403
    )

    # Cross-clinic IDOR returns 404.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{other_b_m.id}/deactivate",
            headers=_auth_header(owner1),
        ).status_code
        == 404
    )

    # Admin can deactivate doctor; doctor immediately loses Clinic A access but keeps Clinic B & /me.
    deact_doc = client.post(
        f"/api/v1/clinics/{clinic_a.id}/members/{doc_m.id}/deactivate",
        headers=_auth_header(admin),
    )
    assert deact_doc.status_code == 200
    assert deact_doc.json()["is_active"] is False

    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/members",
            headers=_auth_header(doctor),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/clinics/{clinic_b.id}/members",
            headers=_auth_header(doctor),
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/auth/me", headers=_auth_header(doctor)).status_code == 200
    )
    assert doc_clinic_b_m.is_active is True

    # Already inactive membership returns 409.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/members/{doc_m.id}/deactivate",
            headers=_auth_header(owner1),
        ).status_code
        == 409
    )

    # Owner1 can deactivate owner2 while 2 owners exist; then owner1 is the last active owner.
    deact_owner2 = client.post(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner2_m.id}/deactivate",
        headers=_auth_header(owner1),
    )
    assert deact_owner2.status_code == 200
    assert deact_owner2.json()["is_active"] is False

    # Last active owner cannot be deactivated (guardrail verified via API).
    owner3 = _create_user(db_session_factory, email="deact-owner3@clinic.example")
    owner3_m = _create_membership(
        db_session_factory, user_id=owner3.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    monkeypatch.setattr(
        clinic_membership_service,
        "_count_locked_active_owners",
        lambda db, *, clinic_id: 1,
    )
    last_owner_deact = client.post(
        f"/api/v1/clinics/{clinic_a.id}/members/{owner3_m.id}/deactivate",
        headers=_auth_header(owner1),
    )
    assert last_owner_deact.status_code == 409
    assert last_owner_deact.json() == {
        "detail": "Cannot deactivate the last active owner of the clinic."
    }


def test_mysql_innodb_for_update_locking_queries_compile_cleanly() -> None:
    from sqlalchemy import select as sa_select

    clinic_lock_sql = str(
        sa_select(Clinic.id)
        .where(Clinic.id == 1)
        .with_for_update()
        .compile(dialect=mysql.dialect())
    )
    owner_lock_sql = str(
        sa_select(ClinicMembership.id)
        .where(
            ClinicMembership.clinic_id == 1,
            ClinicMembership.role == ClinicRole.OWNER,
            ClinicMembership.is_active.is_(True),
        )
        .with_for_update()
        .compile(dialect=mysql.dialect())
    )
    assert clinic_lock_sql.endswith("FOR UPDATE")
    assert owner_lock_sql.endswith("FOR UPDATE")


def test_ownership_mutations_lock_parent_clinic_and_revalidate_stale_actor(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="lock-owner@clinic.example")
    admin = _create_user(db_session_factory, email="lock-admin@clinic.example")
    candidate = _create_user(db_session_factory, email="lock-cand@clinic.example")
    doctor = _create_user(db_session_factory, email="lock-doc@clinic.example")

    clinic = _create_clinic(db_session_factory, name="Lock Clinic", slug="lock-clinic")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    admin_m = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic.id, role=ClinicRole.ADMIN
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )

    locked_clinics: list[int] = []
    real_lock = clinic_membership_service._lock_clinic_for_membership_write

    def tracked_lock(db: Session, *, clinic_id: int):
        locked_clinics.append(clinic_id)
        return real_lock(db, clinic_id=clinic_id)

    monkeypatch.setattr(
        clinic_membership_service, "_lock_clinic_for_membership_write", tracked_lock
    )

    with db_session_factory() as db:
        add_clinic_member(
            db,
            actor_membership=owner_m,
            payload=ClinicMemberAddRequest(
                email=candidate.email,
                role=ClinicRole.OWNER,
            ),
        )
        assert locked_clinics == [clinic.id]

    # Simulate concurrent demotion of admin_m before admin_m executes add/update/deactivate.
    with db_session_factory() as db:
        db_admin = db.get(ClinicMembership, admin_m.id)
        assert db_admin is not None
        db_admin.role = ClinicRole.DOCTOR
        db.commit()

    with db_session_factory() as db:
        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            add_clinic_member(
                db,
                actor_membership=admin_m,
                payload=ClinicMemberAddRequest(
                    email="any@clinic.example",
                    role=ClinicRole.RECEPTIONIST,
                ),
            )
        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            clinic_membership_service.update_clinic_member_role(
                db,
                actor_membership=admin_m,
                target_membership_id=doc_m.id,
                payload=clinic_membership_service.ClinicMemberRoleUpdateRequest(
                    role=ClinicRole.RECEPTIONIST
                ),
            )
        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            clinic_membership_service.deactivate_clinic_member(
                db,
                actor_membership=admin_m,
                target_membership_id=doc_m.id,
            )

    # Simulate concurrent clinic deactivation before owner_m executes mutation.
    with db_session_factory() as db:
        db_clinic = db.get(Clinic, clinic.id)
        assert db_clinic is not None
        db_clinic.is_active = False
        db.commit()

    with db_session_factory() as db:
        with pytest.raises(clinic_membership_service.InactiveClinicError):
            add_clinic_member(
                db,
                actor_membership=owner_m,
                payload=ClinicMemberAddRequest(
                    email="any@clinic.example",
                    role=ClinicRole.DOCTOR,
                ),
            )

    # Verify populate_existing=True refreshes already-cached identity_map objects
    # (actor_membership, clinic, target_membership, and actor user) when another session mutates them.
    clinic2 = _create_clinic(db_session_factory, name="Fresh Cache", slug="fresh-cache")
    o2 = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic2.id, role=ClinicRole.OWNER
    )
    a2 = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic2.id, role=ClinicRole.ADMIN
    )
    d2 = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic2.id, role=ClinicRole.DOCTOR
    )

    with db_session_factory() as db:
        # Warm identity map via get_active_clinic_membership (simulating FastAPI Depends).
        cached_actor = clinic_membership_service.get_active_clinic_membership(
            db, user_id=admin.id, clinic_id=clinic2.id
        )
        cached_target = db.get(ClinicMembership, d2.id)
        assert cached_actor.role == ClinicRole.ADMIN
        assert cached_target is not None and cached_target.role == ClinicRole.DOCTOR

        # Another session promotes target to OWNER while this session still holds stale cached objects.
        with db_session_factory() as other_db:
            t_row = other_db.get(ClinicMembership, d2.id)
            assert t_row is not None
            t_row.role = ClinicRole.OWNER
            other_db.commit()

        # Admin cannot modify an OWNER -> must refresh target.role via populate_existing=True and reject!
        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            clinic_membership_service.update_clinic_member_role(
                db,
                actor_membership=cached_actor,
                target_membership_id=d2.id,
                payload=clinic_membership_service.ClinicMemberRoleUpdateRequest(
                    role=ClinicRole.RECEPTIONIST
                ),
            )

    with db_session_factory() as db:
        cached_owner = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic2.id
        )
        with db_session_factory() as other_db:
            u_row = other_db.get(User, owner.id)
            assert u_row is not None
            u_row.is_active = False
            other_db.commit()

        # Concurrent user deactivation of actor user must also be caught via current read!
        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            clinic_membership_service.update_clinic_member_role(
                db,
                actor_membership=cached_owner,
                target_membership_id=a2.id,
                payload=clinic_membership_service.ClinicMemberRoleUpdateRequest(
                    role=ClinicRole.RECEPTIONIST
                ),
            )

    with db_session_factory() as db:
        cached_admin = clinic_membership_service.get_active_clinic_membership(
            db, user_id=admin.id, clinic_id=clinic2.id
        )
        with db_session_factory() as other_db:
            c_row = other_db.get(Clinic, clinic2.id)
            assert c_row is not None
            c_row.is_active = False
            other_db.commit()

        # Concurrent clinic deactivation must refresh cached clinic.is_active and reject!
        with pytest.raises(clinic_membership_service.InactiveClinicError):
            add_clinic_member(
                db,
                actor_membership=cached_admin,
                payload=ClinicMemberAddRequest(
                    email="any2@clinic.example",
                    role=ClinicRole.RECEPTIONIST,
                ),
            )


def _make_mysql_op_error(errno: int) -> OperationalError:
    class _OrigError(Exception):
        def __init__(self, code: int) -> None:
            self.errno = code
            self.args = (code, f"MySQL error {code}")

    return OperationalError("UPDATE/INSERT", {}, _OrigError(errno))


def test_membership_write_deadlock_1213_succeeds_on_third_attempt(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clinic = _create_clinic(db_session_factory, name="Retry Clinic", slug="retry-clinic")
    owner = _create_user(db_session_factory, email="retry-owner@clinic.example")
    new_member = _create_user(db_session_factory, email="retry-new@clinic.example")
    existing_user = _create_user(db_session_factory, email="retry-existing@clinic.example")

    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    target_m = _create_membership(
        db_session_factory,
        user_id=existing_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )

    # 1. add_clinic_member recovers on 3rd attempt after two 1213 deadlocks.
    with db_session_factory() as db:
        actor = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic.id
        )
        attempts = 0
        rollbacks = 0
        real_commit = db.commit
        real_rollback = db.rollback

        def commit_deadlock_twice() -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise _make_mysql_op_error(1213)
            real_commit()

        def count_rollback() -> None:
            nonlocal rollbacks
            rollbacks += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", commit_deadlock_twice)
        monkeypatch.setattr(db, "rollback", count_rollback)

        created = add_clinic_member(
            db,
            actor_membership=actor,
            payload=ClinicMemberAddRequest(
                email=new_member.email,
                role=ClinicRole.RECEPTIONIST,
            ),
        )
        assert attempts == 3
        assert rollbacks == 2
        assert created.user_id == new_member.id
        assert created.role == ClinicRole.RECEPTIONIST

    # 2. update_clinic_member_role recovers on 3rd attempt after two 1213 deadlocks.
    with db_session_factory() as db:
        actor = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic.id
        )
        attempts = 0
        rollbacks = 0
        real_commit = db.commit
        real_rollback = db.rollback

        def commit_deadlock_twice() -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise _make_mysql_op_error(1213)
            real_commit()

        def count_rollback() -> None:
            nonlocal rollbacks
            rollbacks += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", commit_deadlock_twice)
        monkeypatch.setattr(db, "rollback", count_rollback)

        updated = clinic_membership_service.update_clinic_member_role(
            db,
            actor_membership=actor,
            target_membership_id=target_m.id,
            payload=ClinicMemberRoleUpdateRequest(role=ClinicRole.ADMIN),
        )
        assert attempts == 3
        assert rollbacks == 2
        assert updated.role == ClinicRole.ADMIN

    # 3. deactivate_clinic_member recovers on 3rd attempt after two 1213 deadlocks.
    with db_session_factory() as db:
        actor = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic.id
        )
        attempts = 0
        rollbacks = 0
        real_commit = db.commit
        real_rollback = db.rollback

        def commit_deadlock_twice() -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise _make_mysql_op_error(1213)
            real_commit()

        def count_rollback() -> None:
            nonlocal rollbacks
            rollbacks += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", commit_deadlock_twice)
        monkeypatch.setattr(db, "rollback", count_rollback)

        deactivated = clinic_membership_service.deactivate_clinic_member(
            db,
            actor_membership=actor,
            target_membership_id=target_m.id,
        )
        assert attempts == 3
        assert rollbacks == 2
        assert deactivated.is_active is False


def test_membership_write_deadlock_1213_exhausts_three_attempts(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clinic = _create_clinic(db_session_factory, name="Exhaust Clinic", slug="exhaust-clinic")
    owner = _create_user(db_session_factory, email="exhaust-owner@clinic.example")
    candidate = _create_user(db_session_factory, email="exhaust-candidate@clinic.example")
    existing = _create_user(db_session_factory, email="exhaust-existing@clinic.example")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    target_m = _create_membership(
        db_session_factory,
        user_id=existing.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )

    for action_name in ("add", "role", "deactivate"):
        with db_session_factory() as db:
            actor = clinic_membership_service.get_active_clinic_membership(
                db, user_id=owner.id, clinic_id=clinic.id
            )
            attempts = 0
            rollbacks = 0
            real_rollback = db.rollback

            def always_deadlock() -> None:
                nonlocal attempts
                attempts += 1
                raise _make_mysql_op_error(1213)

            def count_rollback() -> None:
                nonlocal rollbacks
                rollbacks += 1
                real_rollback()

            monkeypatch.setattr(db, "commit", always_deadlock)
            monkeypatch.setattr(db, "rollback", count_rollback)

            with pytest.raises(OperationalError):
                if action_name == "add":
                    add_clinic_member(
                        db,
                        actor_membership=actor,
                        payload=ClinicMemberAddRequest(
                            email=candidate.email,
                            role=ClinicRole.RECEPTIONIST,
                        ),
                    )
                elif action_name == "role":
                    clinic_membership_service.update_clinic_member_role(
                        db,
                        actor_membership=actor,
                        target_membership_id=target_m.id,
                        payload=ClinicMemberRoleUpdateRequest(role=ClinicRole.ADMIN),
                    )
                else:
                    clinic_membership_service.deactivate_clinic_member(
                        db,
                        actor_membership=actor,
                        target_membership_id=target_m.id,
                    )

            assert attempts == 3
            assert rollbacks == 3

    with db_session_factory() as check_db:
        assert (
            check_db.scalar(
                select(ClinicMembership).where(
                    ClinicMembership.clinic_id == clinic.id,
                    ClinicMembership.user_id == candidate.id,
                )
            )
            is None
        )
        reloaded_target = check_db.get(ClinicMembership, target_m.id)
        assert reloaded_target is not None
        assert reloaded_target.role == ClinicRole.DOCTOR
        assert reloaded_target.is_active is True


def test_membership_write_lock_timeout_1205_not_retried(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clinic = _create_clinic(db_session_factory, name="Timeout Clinic", slug="timeout-clinic")
    owner = _create_user(db_session_factory, email="timeout-owner@clinic.example")
    candidate = _create_user(db_session_factory, email="timeout-candidate@clinic.example")
    existing = _create_user(db_session_factory, email="timeout-existing@clinic.example")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    target_m = _create_membership(
        db_session_factory,
        user_id=existing.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )

    for action_name in ("add", "role", "deactivate"):
        with db_session_factory() as db:
            actor = clinic_membership_service.get_active_clinic_membership(
                db, user_id=owner.id, clinic_id=clinic.id
            )
            attempts = 0
            rollbacks = 0
            real_rollback = db.rollback

            def fail_1205() -> None:
                nonlocal attempts
                attempts += 1
                raise _make_mysql_op_error(1205)

            def count_rollback() -> None:
                nonlocal rollbacks
                rollbacks += 1
                real_rollback()

            monkeypatch.setattr(db, "commit", fail_1205)
            monkeypatch.setattr(db, "rollback", count_rollback)

            with pytest.raises(OperationalError):
                if action_name == "add":
                    add_clinic_member(
                        db,
                        actor_membership=actor,
                        payload=ClinicMemberAddRequest(
                            email=candidate.email,
                            role=ClinicRole.RECEPTIONIST,
                        ),
                    )
                elif action_name == "role":
                    clinic_membership_service.update_clinic_member_role(
                        db,
                        actor_membership=actor,
                        target_membership_id=target_m.id,
                        payload=ClinicMemberRoleUpdateRequest(role=ClinicRole.ADMIN),
                    )
                else:
                    clinic_membership_service.deactivate_clinic_member(
                        db,
                        actor_membership=actor,
                        target_membership_id=target_m.id,
                    )

            assert attempts == 1
            assert rollbacks == 1


def test_add_clinic_member_integrity_error_uses_scalars_without_retry(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clinic = _create_clinic(db_session_factory, name="Scalar Clinic", slug="scalar-clinic")
    owner = _create_user(db_session_factory, email="scalar-owner@clinic.example")
    candidate = _create_user(db_session_factory, email="scalar-candidate@clinic.example")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )

    with db_session_factory() as db:
        actor = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic.id
        )
        exists_calls: list[tuple[int, int]] = []
        commit_calls = 0

        def fake_membership_exists(session, *, user_id: int, clinic_id: int) -> bool:
            assert isinstance(user_id, int)
            assert isinstance(clinic_id, int)
            exists_calls.append((user_id, clinic_id))
            # False before INSERT; True on post-rollback check (simulating concurrent insert)
            return len(exists_calls) > 1

        def fail_integrity() -> None:
            nonlocal commit_calls
            commit_calls += 1
            # Expire target_user/actor on rollback right before checking exists_calls
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))

        monkeypatch.setattr(clinic_membership_service, "_membership_exists", fake_membership_exists)
        monkeypatch.setattr(db, "commit", fail_integrity)

        with pytest.raises(clinic_membership_service.DuplicateClinicMembershipError):
            add_clinic_member(
                db,
                actor_membership=actor,
                payload=ClinicMemberAddRequest(
                    email=candidate.email,
                    role=ClinicRole.RECEPTIONIST,
                ),
            )

        assert commit_calls == 1
        assert exists_calls == [(candidate.id, clinic.id), (candidate.id, clinic.id)]


def test_membership_deadlock_retry_reloads_fresh_state_after_rollback(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clinic = _create_clinic(db_session_factory, name="Reload Clinic", slug="reload-clinic")
    owner = _create_user(db_session_factory, email="reload-owner@clinic.example")
    admin = _create_user(db_session_factory, email="reload-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="reload-doctor@clinic.example")
    candidate = _create_user(db_session_factory, email="reload-candidate@clinic.example")

    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    admin_m = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic.id, role=ClinicRole.ADMIN
    )
    doctor_m = _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )

    # 1. Deadlock on attempt 1 of update_clinic_member_role expires cached ORM objects;
    # concurrent session promotes target doctor -> OWNER; attempt 2 must see fresh OWNER role.
    with db_session_factory() as db:
        cached_admin = clinic_membership_service.get_active_clinic_membership(
            db, user_id=admin.id, clinic_id=clinic.id
        )
        attempts = 0
        real_commit = db.commit

        def deadlock_then_promote() -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                with db_session_factory() as other_db:
                    row = other_db.get(ClinicMembership, doctor_m.id)
                    assert row is not None
                    row.role = ClinicRole.OWNER
                    other_db.commit()
                raise _make_mysql_op_error(1213)
            real_commit()

        monkeypatch.setattr(db, "commit", deadlock_then_promote)

        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            clinic_membership_service.update_clinic_member_role(
                db,
                actor_membership=cached_admin,
                target_membership_id=doctor_m.id,
                payload=ClinicMemberRoleUpdateRequest(role=ClinicRole.RECEPTIONIST),
            )
        assert attempts == 1

    # 2. Deadlock on attempt 1 of add_clinic_member expires actor_membership;
    # concurrent session demotes actor owner -> ADMIN; attempt 2 must reject OWNER assignment.
    with db_session_factory() as db:
        cached_owner = clinic_membership_service.get_active_clinic_membership(
            db, user_id=owner.id, clinic_id=clinic.id
        )
        attempts = 0
        real_commit = db.commit

        def deadlock_then_demote_actor() -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                with db_session_factory() as other_db:
                    row = other_db.get(ClinicMembership, owner_m.id)
                    assert row is not None
                    row.role = ClinicRole.ADMIN
                    other_db.commit()
                raise _make_mysql_op_error(1213)
            real_commit()

        monkeypatch.setattr(db, "commit", deadlock_then_demote_actor)

        with pytest.raises(clinic_membership_service.MembershipPermissionError):
            add_clinic_member(
                db,
                actor_membership=cached_owner,
                payload=ClinicMemberAddRequest(
                    email=candidate.email,
                    role=ClinicRole.OWNER,
                ),
            )
        assert attempts == 1

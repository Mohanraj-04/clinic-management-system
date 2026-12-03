from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import JWT_ALGORITHM, create_access_token, hash_password
from app.db.session import get_db
from app.dependencies import get_current_clinic_membership, require_clinic_roles
from app.main import create_app
from app.models import Clinic, ClinicMembership, ClinicRole, User
from app.services import (
    ClinicMembershipNotFoundError,
    InactiveClinicError,
    InactiveClinicMembershipError,
    get_active_clinic_membership,
    get_clinic_membership,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


def _build_test_router() -> APIRouter:
    router = APIRouter(prefix="/test-clinics", tags=["Test Clinics"])

    @router.get("/{clinic_id}/member")
    def member_endpoint(
        membership: ClinicMembership = Depends(get_current_clinic_membership),
    ) -> dict[str, int | str]:
        return {
            "user_id": membership.user_id,
            "clinic_id": membership.clinic_id,
            "role": membership.role,
        }

    @router.get("/{clinic_id}/owner-only")
    def owner_only_endpoint(
        membership: ClinicMembership = Depends(require_clinic_roles(ClinicRole.OWNER)),
    ) -> dict[str, int | str]:
        return {
            "user_id": membership.user_id,
            "clinic_id": membership.clinic_id,
            "role": membership.role,
        }

    @router.get("/{clinic_id}/manage")
    def manage_endpoint(
        membership: ClinicMembership = Depends(
            require_clinic_roles(ClinicRole.OWNER, ClinicRole.ADMIN)
        ),
    ) -> dict[str, int | str]:
        return {
            "user_id": membership.user_id,
            "clinic_id": membership.clinic_id,
            "role": membership.role,
        }

    @router.get("/{clinic_id}/clinical")
    def clinical_endpoint(
        membership: ClinicMembership = Depends(
            require_clinic_roles("doctor", "receptionist")
        ),
    ) -> dict[str, int | str]:
        return {
            "user_id": membership.user_id,
            "clinic_id": membership.clinic_id,
            "role": membership.role,
        }

    return router


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated SQLite DB at Alembic head and a test FastAPI app."""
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

    test_app = create_app()
    test_app.include_router(_build_test_router(), prefix="/api/v1")

    def override_get_db():
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    previous_overrides = test_app.dependency_overrides.copy()
    test_app.dependency_overrides[get_db] = override_get_db
    try:
        yield testing_session_local, TestClient(test_app)
    finally:
        test_app.dependency_overrides.clear()
        test_app.dependency_overrides.update(previous_overrides)
        engine.dispose()


def _create_user(
    session_factory,
    *,
    email: str,
    password: str = "ClinicPass#2026",
    full_name: str = "Test User",
    is_active: bool = True,
) -> User:
    with session_factory() as db:
        user = User(
            email=email,
            hashed_password=hash_password(password),
            full_name=full_name,
            is_active=is_active,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _create_clinic(
    session_factory,
    *,
    name: str,
    slug: str,
    is_active: bool = True,
) -> Clinic:
    with session_factory() as db:
        clinic = Clinic(name=name, slug=slug, is_active=is_active)
        db.add(clinic)
        db.commit()
        db.refresh(clinic)
        return clinic


def _create_membership(
    session_factory,
    *,
    user_id: int,
    clinic_id: int,
    role: ClinicRole | str,
    is_active: bool = True,
) -> ClinicMembership:
    with session_factory() as db:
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


def _auth_header_for(user: User) -> dict[str, str]:
    token = create_access_token(subject=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_membership_service_lookup_and_validation(isolated_env) -> None:
    session_factory, _ = isolated_env
    user = _create_user(session_factory, email="svc@clinic.example")
    active_clinic = _create_clinic(session_factory, name="Active", slug="active-clinic")
    inactive_clinic = _create_clinic(
        session_factory,
        name="Inactive",
        slug="inactive-clinic",
        is_active=False,
    )
    other_clinic = _create_clinic(session_factory, name="Other", slug="other-clinic")

    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=active_clinic.id,
        role=ClinicRole.DOCTOR,
        is_active=True,
    )
    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=inactive_clinic.id,
        role=ClinicRole.ADMIN,
        is_active=True,
    )
    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=other_clinic.id,
        role=ClinicRole.RECEPTIONIST,
        is_active=False,
    )

    with session_factory() as db:
        found_active = get_clinic_membership(
            db, user_id=user.id, clinic_id=active_clinic.id
        )
        assert found_active is not None
        assert found_active.role == ClinicRole.DOCTOR

        # get_clinic_membership returns inactive memberships too.
        found_inactive = get_clinic_membership(
            db, user_id=user.id, clinic_id=other_clinic.id
        )
        assert found_inactive is not None
        assert found_inactive.is_active is False

        # Missing membership returns None.
        assert get_clinic_membership(db, user_id=user.id, clinic_id=999999) is None

        # get_active_clinic_membership enforces existence, membership active, and clinic active.
        verified = get_active_clinic_membership(
            db, user_id=user.id, clinic_id=active_clinic.id
        )
        assert verified.id == found_active.id

        with pytest.raises(ClinicMembershipNotFoundError):
            get_active_clinic_membership(db, user_id=user.id, clinic_id=999999)

        with pytest.raises(InactiveClinicMembershipError):
            get_active_clinic_membership(db, user_id=user.id, clinic_id=other_clinic.id)

        with pytest.raises(InactiveClinicError):
            get_active_clinic_membership(
                db, user_id=user.id, clinic_id=inactive_clinic.id
            )


def test_require_clinic_roles_rejects_empty_and_invalid_roles() -> None:
    with pytest.raises(ValueError, match="At least one clinic role"):
        require_clinic_roles()

    for bad_role in ("patient", "OWNER", "superadmin", "", None, 123):
        with pytest.raises(ValueError):
            require_clinic_roles(bad_role)  # type: ignore[arg-type]


def test_membership_dependency_allows_valid_and_rejects_missing_nonexistent_inactive(
    isolated_env,
) -> None:
    session_factory, client = isolated_env
    user = _create_user(session_factory, email="member@clinic.example")
    clinic_a = _create_clinic(session_factory, name="Clinic A", slug="clinic-a")
    clinic_b = _create_clinic(session_factory, name="Clinic B", slug="clinic-b")
    clinic_inactive = _create_clinic(
        session_factory,
        name="Clinic Inactive",
        slug="clinic-inactive",
        is_active=False,
    )
    clinic_unjoined = _create_clinic(
        session_factory,
        name="Clinic Unjoined",
        slug="clinic-unjoined",
    )

    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.DOCTOR,
        is_active=True,
    )
    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.DOCTOR,
        is_active=False,
    )
    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=clinic_inactive.id,
        role=ClinicRole.OWNER,
        is_active=True,
    )

    headers = _auth_header_for(user)

    ok = client.get(f"/api/v1/test-clinics/{clinic_a.id}/member", headers=headers)
    assert ok.status_code == 200
    assert ok.json() == {
        "user_id": user.id,
        "clinic_id": clinic_a.id,
        "role": "doctor",
    }

    missing = client.get(
        f"/api/v1/test-clinics/{clinic_unjoined.id}/member",
        headers=headers,
    )
    assert missing.status_code == 403
    assert missing.json() == {"detail": "You do not have access to this clinic."}

    nonexistent = client.get("/api/v1/test-clinics/999999/member", headers=headers)
    assert nonexistent.status_code == 403
    assert nonexistent.json() == {"detail": "You do not have access to this clinic."}

    inactive_membership = client.get(
        f"/api/v1/test-clinics/{clinic_b.id}/member",
        headers=headers,
    )
    assert inactive_membership.status_code == 403
    assert inactive_membership.json() == {"detail": "Your clinic membership is inactive."}

    inactive_clinic = client.get(
        f"/api/v1/test-clinics/{clinic_inactive.id}/owner-only",
        headers=headers,
    )
    assert inactive_clinic.status_code == 403
    assert inactive_clinic.json() == {"detail": "This clinic is inactive."}

    invalid_clinic_id = client.get("/api/v1/test-clinics/0/member", headers=headers)
    assert invalid_clinic_id.status_code == 422


def test_cross_clinic_isolation_and_multi_clinic_different_roles(isolated_env) -> None:
    session_factory, client = isolated_env
    alice = _create_user(session_factory, email="alice@clinic.example")
    bob = _create_user(session_factory, email="bob@clinic.example")

    clinic_a = _create_clinic(session_factory, name="Clinic Alpha", slug="alpha")
    clinic_b = _create_clinic(session_factory, name="Clinic Beta", slug="beta")

    # Alice is owner in Clinic A and receptionist in Clinic B.
    _create_membership(
        session_factory,
        user_id=alice.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.OWNER,
    )
    _create_membership(
        session_factory,
        user_id=alice.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.RECEPTIONIST,
    )
    # Bob is owner only in Clinic B.
    _create_membership(
        session_factory,
        user_id=bob.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.OWNER,
    )

    alice_headers = _auth_header_for(alice)
    bob_headers = _auth_header_for(bob)

    # Alice can access Clinic A owner-only & manage routes, not clinical (doctor/receptionist).
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_a.id}/owner-only",
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_a.id}/manage",
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_a.id}/clinical",
            headers=alice_headers,
        ).status_code
        == 403
    )

    # In Clinic B, Alice is receptionist: denied on owner-only/manage, allowed on clinical/member.
    alice_b_owner = client.get(
        f"/api/v1/test-clinics/{clinic_b.id}/owner-only",
        headers=alice_headers,
    )
    assert alice_b_owner.status_code == 403
    assert alice_b_owner.json() == {
        "detail": "Insufficient permissions for this clinic."
    }
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_b.id}/manage",
            headers=alice_headers,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_b.id}/clinical",
            headers=alice_headers,
        ).status_code
        == 200
    )

    # Bob is isolated from Clinic A despite being owner in Clinic B.
    bob_a = client.get(
        f"/api/v1/test-clinics/{clinic_a.id}/owner-only",
        headers=bob_headers,
    )
    assert bob_a.status_code == 403
    assert bob_a.json() == {"detail": "You do not have access to this clinic."}
    assert (
        client.get(
            f"/api/v1/test-clinics/{clinic_b.id}/owner-only",
            headers=bob_headers,
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    ("role", "owner_status", "manage_status"),
    [
        (ClinicRole.OWNER, 200, 200),
        (ClinicRole.ADMIN, 403, 200),
        (ClinicRole.DOCTOR, 403, 403),
        (ClinicRole.RECEPTIONIST, 403, 403),
    ],
)
def test_owner_only_and_owner_admin_role_matrix(
    isolated_env,
    role: ClinicRole,
    owner_status: int,
    manage_status: int,
) -> None:
    session_factory, client = isolated_env
    user = _create_user(session_factory, email=f"{role.value}@clinic.example")
    clinic = _create_clinic(session_factory, name="Matrix Clinic", slug="matrix-clinic")
    _create_membership(
        session_factory,
        user_id=user.id,
        clinic_id=clinic.id,
        role=role,
    )

    headers = _auth_header_for(user)
    owner_resp = client.get(
        f"/api/v1/test-clinics/{clinic.id}/owner-only",
        headers=headers,
    )
    manage_resp = client.get(
        f"/api/v1/test-clinics/{clinic.id}/manage",
        headers=headers,
    )

    assert owner_resp.status_code == owner_status
    assert manage_resp.status_code == manage_status


def test_clinic_routes_preserve_jwt_401_and_inactive_user_403_behavior(
    isolated_env,
) -> None:
    session_factory, client = isolated_env
    active_user = _create_user(session_factory, email="active@clinic.example")
    inactive_user = _create_user(
        session_factory,
        email="disabled@clinic.example",
        is_active=False,
    )
    clinic = _create_clinic(session_factory, name="Auth Clinic", slug="auth-clinic")
    _create_membership(
        session_factory,
        user_id=inactive_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.OWNER,
        is_active=True,
    )

    # Missing, malformed, and expired JWT -> 401.
    missing = client.get(f"/api/v1/test-clinics/{clinic.id}/member")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"

    invalid = client.get(
        f"/api/v1/test-clinics/{clinic.id}/member",
        headers={"Authorization": "Bearer not.a.jwt"},
    )
    assert invalid.status_code == 401

    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": str(active_user.id),
            "type": "access",
            "iat": now - timedelta(minutes=10),
            "exp": now - timedelta(minutes=1),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    expired = client.get(
        f"/api/v1/test-clinics/{clinic.id}/member",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired.status_code == 401

    # Inactive global user with active owner membership -> 403 from get_current_user.
    inactive_resp = client.get(
        f"/api/v1/test-clinics/{clinic.id}/owner-only",
        headers=_auth_header_for(inactive_user),
    )
    assert inactive_resp.status_code == 403
    assert inactive_resp.json() == {"detail": "Inactive user account."}


def test_existing_auth_endpoints_remain_unchanged(isolated_env) -> None:
    _, client = isolated_env
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "unchanged@clinic.example",
            "full_name": "Unchanged Flow",
            "password": "StrongPassword123",
        },
    )
    assert reg.status_code == 201

    login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "unchanged@clinic.example",
            "password": "StrongPassword123",
        },
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "unchanged@clinic.example"

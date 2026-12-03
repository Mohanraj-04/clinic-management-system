from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import JWT_ALGORITHM, decode_access_token, hash_password
from app.db.session import get_db
from app.main import app
from app.models.user import User

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


@pytest.fixture
def db_session_factory(monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated in-memory SQLite database and synthetic JWT secret."""
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_access_token_expire_minutes", 30)

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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
    email: str = "user@clinic.example",
    password: str = "ClinicPass#2026",
    full_name: str = "Clinic User",
    is_active: bool = True,
) -> User:
    with db_session_factory() as db:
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


def test_login_success_normalizes_email_and_preserves_password_exactness(
    client: TestClient,
    db_session_factory,
) -> None:
    exact_password = "  ClinicPass#2026  "
    user = _create_user(
        db_session_factory,
        email="dr.alice@clinic.example",
        password=exact_password,
        full_name="Dr. Alice",
    )

    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "  DR.ALICE@CLINIC.EXAMPLE  ",
            "password": exact_password,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["expires_in"] == 1800
    assert isinstance(payload["access_token"], str)
    assert decode_access_token(payload["access_token"]) == user.id

    # Whitespace-stripped password must not match exact stored password.
    stripped_attempt = client.post(
        "/api/v1/auth/login",
        json={
            "email": "dr.alice@clinic.example",
            "password": exact_password.strip(),
        },
    )
    assert stripped_attempt.status_code == 401


def test_login_rejects_wrong_password_and_unknown_email_with_generic_401(
    client: TestClient,
    db_session_factory,
) -> None:
    _create_user(
        db_session_factory,
        email="known@clinic.example",
        password="CorrectPassword123",
    )

    wrong_password = client.post(
        "/api/v1/auth/login",
        json={"email": "known@clinic.example", "password": "WrongPassword123"},
    )
    unknown_email = client.post(
        "/api/v1/auth/login",
        json={"email": "missing@clinic.example", "password": "CorrectPassword123"},
    )

    assert wrong_password.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_password.json() == {"detail": "Invalid email or password."}
    assert unknown_email.json() == {"detail": "Invalid email or password."}
    assert wrong_password.headers["www-authenticate"] == "Bearer"
    assert unknown_email.headers["www-authenticate"] == "Bearer"


def test_login_inactive_user_behavior(
    client: TestClient,
    db_session_factory,
) -> None:
    _create_user(
        db_session_factory,
        email="inactive@clinic.example",
        password="ValidPassword123",
        is_active=False,
    )

    valid_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@clinic.example", "password": "ValidPassword123"},
    )
    assert valid_pw.status_code == 403
    assert valid_pw.json() == {"detail": "Inactive user account."}

    wrong_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@clinic.example", "password": "WrongPassword123"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json() == {"detail": "Invalid email or password."}


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "password": "Password123"},
        {"email": "user@clinic.example", "password": ""},
        {"email": "user@clinic.example"},
        {"password": "Password123"},
    ],
)
def test_login_rejects_invalid_payloads(client: TestClient, body: dict[str, str]) -> None:
    response = client.post("/api/v1/auth/login", json=body)
    assert response.status_code == 422


def test_register_then_login_then_me_flow(client: TestClient) -> None:
    reg_response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "  NewUser@Clinic.COM ",
            "full_name": "New User",
            "password": "MySecurePassword123",
        },
    )
    assert reg_response.status_code == 201
    registered = reg_response.json()

    login_response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "newuser@clinic.com",
            "password": "MySecurePassword123",
        },
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]

    me_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_response.status_code == 200
    me_payload = me_response.json()

    assert me_payload["id"] == registered["id"]
    assert me_payload["email"] == "newuser@clinic.com"
    assert me_payload["full_name"] == "New User"
    assert me_payload["is_active"] is True
    assert "password" not in me_payload
    assert "hashed_password" not in me_payload


def test_me_rejects_missing_malformed_tampered_and_expired_tokens(
    client: TestClient,
    db_session_factory,
) -> None:
    user = _create_user(db_session_factory, email="authme@clinic.example")

    missing_header = client.get("/api/v1/auth/me")
    assert missing_header.status_code == 401
    assert missing_header.headers["www-authenticate"] == "Bearer"

    non_bearer = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Basic abc123"},
    )
    assert non_bearer.status_code == 401

    malformed = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not.a.jwt"},
    )
    assert malformed.status_code == 401

    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": now - timedelta(minutes=10),
            "exp": now - timedelta(minutes=1),
        },
        TEST_JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    expired = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired.status_code == 401

    tampered_token = jwt.encode(
        {
            "sub": str(user.id),
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=10),
        },
        "wrong-synthetic-jwt-secret-key-at-least-32-bytes",
        algorithm=JWT_ALGORITHM,
    )
    tampered = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tampered_token}"},
    )
    assert tampered.status_code == 401


def test_me_rejects_deactivated_and_deleted_users(
    client: TestClient,
    db_session_factory,
) -> None:
    user = _create_user(
        db_session_factory,
        email="deactivated@clinic.example",
        password="UserPassword123",
    )
    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "deactivated@clinic.example", "password": "UserPassword123"},
    )
    token = login_response.json()["access_token"]

    # Deactivate user after token issuance -> 403 Forbidden.
    with db_session_factory() as db:
        db_user = db.scalar(select(User).where(User.id == user.id))
        assert db_user is not None
        db_user.is_active = False
        db.commit()

    inactive_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert inactive_response.status_code == 403
    assert inactive_response.json() == {"detail": "Inactive user account."}

    # Delete user after token issuance -> 401 Unauthorized.
    with db_session_factory() as db:
        db_user = db.scalar(select(User).where(User.id == user.id))
        assert db_user is not None
        db.delete(db_user)
        db.commit()

    deleted_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert deleted_response.status_code == 401

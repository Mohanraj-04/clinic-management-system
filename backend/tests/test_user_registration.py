from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.security import verify_password
from app.db.session import get_db
from app.main import app
from app.models.user import User
from app.schemas.user import UserRegisterRequest
from app.services import user_service
from app.services.user_service import DuplicateEmailError, register_user

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def db_session_factory():
    """Provide an isolated in-memory SQLite database migrated to Alembic head."""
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


def test_register_user_success_hashes_password_and_hides_sensitive_fields(
    client: TestClient,
    db_session_factory,
) -> None:
    raw_password = "  ClinicPass#2026  "
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "dr.jane@clinic.example",
            "full_name": "  Dr. Jane Doe  ",
            "password": raw_password,
        },
    )

    assert response.status_code == 201
    payload = response.json()

    assert set(payload.keys()) == {
        "id",
        "email",
        "full_name",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert isinstance(payload["id"], int)
    assert payload["email"] == "dr.jane@clinic.example"
    assert payload["full_name"] == "Dr. Jane Doe"
    assert payload["is_active"] is True
    assert "password" not in payload
    assert "hashed_password" not in payload

    with db_session_factory() as db:
        saved = db.scalar(select(User).where(User.id == payload["id"]))
        assert saved is not None
        assert saved.email == "dr.jane@clinic.example"
        assert saved.hashed_password != raw_password
        assert saved.hashed_password.startswith("$argon2id$")
        assert verify_password(raw_password, saved.hashed_password) is True
        assert verify_password(raw_password.strip(), saved.hashed_password) is False


def test_register_normalizes_email_and_rejects_case_whitespace_duplicates(
    client: TestClient,
) -> None:
    first = client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Alice.Smith+1@Clinic.COM  ",
            "full_name": "Alice Smith",
            "password": "StrongPassword123",
        },
    )
    assert first.status_code == 201
    assert first.json()["email"] == "alice.smith+1@clinic.com"

    exact_dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice.smith+1@clinic.com",
            "full_name": "Alice Duplicate",
            "password": "StrongPassword123",
        },
    )
    assert exact_dup.status_code == 409
    assert exact_dup.json()["detail"] == "An account with this email already exists."

    variant_dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "  ALICE.SMITH+1@CLINIC.COM ",
            "full_name": "Alice Variant",
            "password": "StrongPassword123",
        },
    )
    assert variant_dup.status_code == 409


def test_register_handles_duplicate_email_race_condition_gracefully(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_email_exists = user_service._email_exists
    call_count = 0

    def racing_email_exists(db: Session, email: str) -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Simulate a concurrent request committing the same email after pre-check.
            with db_session_factory() as concurrent_db:
                concurrent_db.add(
                    User(
                        email=email,
                        hashed_password="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",
                        full_name="Concurrent User",
                    )
                )
                concurrent_db.commit()
            return False
        return real_email_exists(db, email)

    monkeypatch.setattr(user_service, "_email_exists", racing_email_exists)

    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "race@clinic.example",
            "full_name": "Racing User",
            "password": "StrongPassword123",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "An account with this email already exists."
    assert call_count == 2


def test_register_reraises_non_duplicate_integrity_error_after_rollback(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with db_session_factory() as db:
        rollback_called = False
        real_rollback = db.rollback

        def tracked_rollback() -> None:
            nonlocal rollback_called
            rollback_called = True
            real_rollback()

        def failing_commit() -> None:
            raise IntegrityError("INSERT INTO users", {}, Exception("other constraint"))

        monkeypatch.setattr(db, "rollback", tracked_rollback)
        monkeypatch.setattr(db, "commit", failing_commit)

        payload = UserRegisterRequest(
            email="nondup@clinic.example",
            full_name="Test User",
            password="StrongPassword123",
        )
        with pytest.raises(IntegrityError):
            register_user(db, payload)

        assert rollback_called is True


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "full_name": "Valid Name", "password": "Password123"},
        {"email": "valid@clinic.example", "full_name": "   ", "password": "Password123"},
        {"email": "valid@clinic.example", "full_name": "", "password": "Password123"},
        {"email": "valid@clinic.example", "full_name": "Valid Name", "password": "short77"},
        {"email": "valid@clinic.example", "full_name": "Valid Name", "password": "a" * 129},
        {"email": "valid@clinic.example", "full_name": "Valid Name"},
        {"email": "valid@clinic.example", "password": "Password123"},
        {"full_name": "Valid Name", "password": "Password123"},
    ],
)
def test_register_rejects_invalid_input(client: TestClient, body: dict[str, str]) -> None:
    response = client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 422


def test_service_register_user_direct_usage_and_duplicate_exception(
    db_session_factory,
) -> None:
    with db_session_factory() as db:
        payload = UserRegisterRequest(
            email="  Service.User@Clinic.COM ",
            full_name="  Service User  ",
            password="ServicePassword123",
        )
        created = register_user(db, payload)
        assert created.id is not None
        assert created.email == "service.user@clinic.com"
        assert created.full_name == "Service User"
        assert created.is_active is True

        with pytest.raises(DuplicateEmailError):
            register_user(db, payload)

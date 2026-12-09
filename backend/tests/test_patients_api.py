from datetime import date, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Clinic, ClinicMembership, ClinicRole, Patient, User

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
TEST_JWT_SECRET = "synthetic-test-jwt-secret-key-at-least-32-bytes"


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
    """Provide an isolated SQLite DB at Alembic head with FK enforcement."""
    monkeypatch.setattr(settings, "jwt_secret_key", TEST_JWT_SECRET)
    monkeypatch.setattr(settings, "jwt_access_token_expire_minutes", 30)

    engine = _create_sqlite_engine_with_fk()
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
    full_name: str = "Staff User",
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


def test_patient_model_and_migration_metadata() -> None:
    assert "patients" in Base.metadata.tables
    table = Base.metadata.tables["patients"]

    expected_columns = {
        "id",
        "clinic_id",
        "full_name",
        "email",
        "phone",
        "phone_e164",
        "phone_digits",
        "date_of_birth",
        "shared_phone_authorized_by_user_id",
        "shared_phone_authorized_by_api_key_id",
        "shared_phone_authorized_at",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.c.keys()) == expected_columns
    assert table.c.id.primary_key is True
    assert table.c.clinic_id.nullable is False
    assert table.c.full_name.nullable is False
    assert table.c.email.nullable is True
    assert table.c.phone.nullable is True
    assert table.c.date_of_birth.nullable is True
    assert table.c.is_active.nullable is False
    assert str(table.c.is_active.server_default.arg) == "1"

    fk_map = {
        fk.parent.name: (fk.target_fullname, fk.ondelete)
        for fk in table.foreign_keys
    }
    assert fk_map == {
        "clinic_id": ("clinics.id", "RESTRICT"),
        "shared_phone_authorized_by_user_id": ("users.id", "SET NULL"),
        "shared_phone_authorized_by_api_key_id": ("api_keys.id", "SET NULL"),
    }
    assert {
        idx.name: [col.name for col in idx.columns]
        for idx in table.indexes
    } == {
        "ix_patients_clinic_id_is_active": ["clinic_id", "is_active"],
        "ix_patients_clinic_active_phone_e164": ["clinic_id", "is_active", "phone_e164"],
        "ix_patients_clinic_active_phone_digits": ["clinic_id", "is_active", "phone_digits"],
    }

    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    revisions = [rev.revision for rev in script.walk_revisions(base="base", head=heads[0])]
    assert "582609b0c9fe" in revisions
    rev = script.get_revision("582609b0c9fe")
    assert rev is not None
    assert rev.down_revision == "c9e2ad1c1f6f"


def test_patients_migration_upgrade_downgrade_and_fk_restrict() -> None:
    engine = _create_sqlite_engine_with_fk()
    cfg = Config(str(ALEMBIC_INI))

    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "c9e2ad1c1f6f")
        clinic_id = connection.execute(
            text(
                "INSERT INTO clinics (name, slug) VALUES ('Clinic One', 'clinic-one') RETURNING id"
            )
        ).scalar_one()
        connection.commit()

        command.upgrade(cfg, "head")
        inspector = inspect(connection)
        assert "patients" in inspector.get_table_names()

        with Session(bind=connection) as session:
            patient = Patient(clinic_id=clinic_id, full_name="John Patient")
            session.add(patient)
            session.commit()

            # ON DELETE RESTRICT prevents deleting a clinic with patient records.
            clinic_row = session.get(Clinic, clinic_id)
            assert clinic_row is not None
            session.delete(clinic_row)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        command.downgrade(cfg, "c9e2ad1c1f6f")
        inspector = inspect(connection)
        assert "patients" not in inspector.get_table_names()
        assert "clinics" in inspector.get_table_names()

    engine.dispose()


@pytest.mark.parametrize("role", [ClinicRole.OWNER, ClinicRole.ADMIN, ClinicRole.RECEPTIONIST])
def test_create_patient_allowed_roles_and_multi_clinic_isolation(
    client: TestClient,
    db_session_factory,
    role: ClinicRole,
) -> None:
    actor = _create_user(db_session_factory, email=f"create-{role.value}@clinic.example")
    clinic_a = _create_clinic(db_session_factory, name="Clinic A", slug="p-clinic-a")
    clinic_b = _create_clinic(db_session_factory, name="Clinic B", slug="p-clinic-b")

    _create_membership(
        db_session_factory, user_id=actor.id, clinic_id=clinic_a.id, role=role
    )
    _create_membership(
        db_session_factory, user_id=actor.id, clinic_id=clinic_b.id, role=ClinicRole.OWNER
    )

    resp_a = client.post(
        f"/api/v1/clinics/{clinic_a.id}/patients",
        headers=_auth_header(actor),
        json={
            "full_name": "  Maria Silva  ",
            "email": "  Maria.Silva@Example.COM  ",
            "phone": "  +1 (555) 234-5678  ",
            "date_of_birth": "1990-05-12",
        },
    )
    assert resp_a.status_code == 201
    data_a = resp_a.json()
    assert data_a["clinic_id"] == clinic_a.id
    assert data_a["full_name"] == "Maria Silva"
    assert data_a["email"] == "maria.silva@example.com"
    assert data_a["phone"] == "+1 (555) 234-5678"
    assert data_a["date_of_birth"] == "1990-05-12"
    assert data_a["is_active"] is True

    # Same real-world person can also be registered independently at Clinic B.
    resp_b = client.post(
        f"/api/v1/clinics/{clinic_b.id}/patients",
        headers=_auth_header(actor),
        json={
            "full_name": "Maria Silva",
            "email": "maria.silva@example.com",
            "phone": "   ",
        },
    )
    assert resp_b.status_code == 201
    data_b = resp_b.json()
    assert data_b["clinic_id"] == clinic_b.id
    assert data_b["id"] != data_a["id"]
    assert data_b["phone"] is None


def test_create_patient_rejects_doctor_non_member_inactive_and_invalid_inputs(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="p-owner@clinic.example")
    doctor = _create_user(db_session_factory, email="p-doctor@clinic.example")
    outsider = _create_user(db_session_factory, email="p-outsider@clinic.example")
    inactive_user = _create_user(
        db_session_factory, email="p-inactive-u@clinic.example", is_active=False
    )
    inactive_member = _create_user(
        db_session_factory, email="p-inactive-m@clinic.example"
    )

    clinic = _create_clinic(db_session_factory, name="Strict Clinic", slug="strict-p")
    inactive_clinic = _create_clinic(
        db_session_factory, name="Closed Clinic", slug="closed-p", is_active=False
    )

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=inactive_clinic.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )
    _create_membership(
        db_session_factory, user_id=inactive_user.id, clinic_id=clinic.id, role=ClinicRole.ADMIN
    )
    _create_membership(
        db_session_factory,
        user_id=inactive_member.id,
        clinic_id=clinic.id,
        role=ClinicRole.RECEPTIONIST,
        is_active=False,
    )

    valid_payload = {"full_name": "Test Patient"}
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/patients", json=valid_payload
        ).status_code
        == 401
    )
    for blocked in (doctor, outsider, inactive_user, inactive_member):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic.id}/patients",
                headers=_auth_header(blocked),
                json=valid_payload,
            ).status_code
            == 403
        )
    assert (
        client.post(
            f"/api/v1/clinics/{inactive_clinic.id}/patients",
            headers=_auth_header(owner),
            json=valid_payload,
        ).status_code
        == 403
    )

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    for bad_payload in (
        {"full_name": "   "},
        {"full_name": "Valid", "email": "not-an-email"},
        {"full_name": "Valid", "phone": "abc"},
        {"full_name": "Valid", "phone": "12345"},
        {"full_name": "Valid", "phone": "1234567890123456"},
        {"full_name": "Valid", "date_of_birth": tomorrow},
        {"full_name": "Valid", "date_of_birth": "1899-12-31"},
        {"full_name": "Valid", "clinic_id": 999},
        {"full_name": "Valid", "is_active": False},
        {"full_name": "Valid", "diagnosis": "Flu"},
    ):
        resp = client.post(
            f"/api/v1/clinics/{clinic.id}/patients",
            headers=_auth_header(owner),
            json=bad_payload,
        )
        assert resp.status_code == 422


def test_list_and_get_patients_enforce_clinic_isolation_and_roles(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="lg-owner@clinic.example")
    doctor = _create_user(db_session_factory, email="lg-doc@clinic.example")
    receptionist = _create_user(db_session_factory, email="lg-recep@clinic.example")
    other_owner = _create_user(db_session_factory, email="lg-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="LG A", slug="lg-a")
    clinic_b = _create_clinic(db_session_factory, name="LG B", slug="lg-b")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    _create_membership(
        db_session_factory,
        user_id=receptionist.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _create_membership(
        db_session_factory, user_id=other_owner.id, clinic_id=clinic_b.id, role=ClinicRole.OWNER
    )

    p_a = client.post(
        f"/api/v1/clinics/{clinic_a.id}/patients",
        headers=_auth_header(owner),
        json={"full_name": "Clinic A Patient"},
    ).json()
    p_b = client.post(
        f"/api/v1/clinics/{clinic_b.id}/patients",
        headers=_auth_header(other_owner),
        json={"full_name": "Clinic B Patient"},
    ).json()

    for member in (owner, doctor, receptionist):
        listed = client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients",
            headers=_auth_header(member),
        )
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [p_a["id"]]

        fetched = client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients/{p_a['id']}",
            headers=_auth_header(member),
        )
        assert fetched.status_code == 200
        assert fetched.json()["full_name"] == "Clinic A Patient"

        # Cross-clinic IDOR returns 404.
        idor = client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients/{p_b['id']}",
            headers=_auth_header(member),
        )
        assert idor.status_code == 404

    # Other clinic owner cannot access Clinic A's patients.
    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients",
            headers=_auth_header(other_owner),
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients/{p_a['id']}",
            headers=_auth_header(other_owner),
        ).status_code
        == 403
    )


def test_update_and_deactivate_patient_permissions_and_safeguards(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="ud-owner@clinic.example")
    admin = _create_user(db_session_factory, email="ud-admin@clinic.example")
    doctor = _create_user(db_session_factory, email="ud-doc@clinic.example")
    receptionist = _create_user(db_session_factory, email="ud-recep@clinic.example")
    other_owner = _create_user(db_session_factory, email="ud-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="UD A", slug="ud-a")
    clinic_b = _create_clinic(db_session_factory, name="UD B", slug="ud-b")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    _create_membership(
        db_session_factory, user_id=doctor.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    _create_membership(
        db_session_factory,
        user_id=receptionist.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _create_membership(
        db_session_factory, user_id=other_owner.id, clinic_id=clinic_b.id, role=ClinicRole.OWNER
    )

    patient_a = client.post(
        f"/api/v1/clinics/{clinic_a.id}/patients",
        headers=_auth_header(receptionist),
        json={
            "full_name": "Initial Name",
            "email": "initial@example.com",
            "phone": "555-010-1234",
            "date_of_birth": "1985-03-20",
        },
    ).json()
    patient_b = client.post(
        f"/api/v1/clinics/{clinic_b.id}/patients",
        headers=_auth_header(other_owner),
        json={"full_name": "Other Clinic Patient"},
    ).json()

    # Doctor and receptionist can update patient details.
    doc_patch = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}",
        headers=_auth_header(doctor),
        json={"phone": "+1 555 222 3333"},
    )
    assert doc_patch.status_code == 200
    assert doc_patch.json()["phone"] == "+1 555 222 3333"
    assert doc_patch.json()["full_name"] == "Initial Name"

    recep_patch = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}",
        headers=_auth_header(receptionist),
        json={"full_name": "  Updated Name  ", "email": "   ", "date_of_birth": None},
    )
    assert recep_patch.status_code == 200
    assert recep_patch.json()["full_name"] == "Updated Name"
    assert recep_patch.json()["email"] is None
    assert recep_patch.json()["date_of_birth"] is None

    # Invalid PATCH payloads return 422.
    for bad_patch in ({}, {"full_name": None}, {"is_active": False}, {"clinic_id": 2}):
        assert (
            client.patch(
                f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}",
                headers=_auth_header(owner),
                json=bad_patch,
            ).status_code
            == 422
        )

    # Cross-clinic IDOR on PATCH and deactivate returns 404.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/patients/{patient_b['id']}",
            headers=_auth_header(owner),
            json={"full_name": "Hijack"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/patients/{patient_b['id']}/deactivate",
            headers=_auth_header(owner),
        ).status_code
        == 404
    )

    # Doctor and receptionist cannot deactivate patients.
    for non_admin in (doctor, receptionist):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}/deactivate",
                headers=_auth_header(non_admin),
            ).status_code
            == 403
        )

    # Admin (and owner) can soft-deactivate patient; record remains in DB.
    deact = client.post(
        f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}/deactivate",
        headers=_auth_header(admin),
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    with db_session_factory() as db:
        persisted = db.scalar(select(Patient).where(Patient.id == patient_a["id"]))
        assert persisted is not None
        assert persisted.is_active is False

    # Inactive patient is excluded from active list, cannot be updated or deactivated again.
    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/patients",
            headers=_auth_header(owner),
        ).json()
        == []
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}",
            headers=_auth_header(owner),
            json={"full_name": "After Deactivate"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/patients/{patient_a['id']}/deactivate",
            headers=_auth_header(owner),
        ).status_code
        == 409
    )

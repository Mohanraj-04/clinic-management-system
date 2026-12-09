from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import UniqueConstraint, create_engine, event, inspect, select
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Clinic, ClinicMembership, ClinicRole, Doctor, User
from app.schemas.doctor import DoctorCreateRequest, DoctorUpdateRequest
from app.services import doctor_service
from app.services.clinic_membership_service import InactiveClinicError
from app.services.doctor_service import (
    DuplicateDoctorProfileError,
    InactiveDoctorError,
    InvalidDoctorMembershipError,
    create_doctor,
    get_usable_doctor,
    update_doctor,
)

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
    full_name: str = "Doctor User",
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
    return {"Authorization": f"Bearer {create_access_token(subject=user.id)}"}


def test_doctor_model_and_migration_metadata() -> None:
    assert "doctors" in Base.metadata.tables
    table = Base.metadata.tables["doctors"]

    expected_columns = {
        "id",
        "clinic_id",
        "clinic_membership_id",
        "specialty",
        "consultation_duration_minutes",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.c.keys()) == expected_columns

    unique_constraints = [
        (constraint.name, tuple(col.name for col in constraint.columns))
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert (
        "uq_doctors_clinic_membership_id",
        ("clinic_membership_id",),
    ) in unique_constraints

    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    revisions = [rev.revision for rev in script.walk_revisions(base="base", head=heads[0])]
    assert "859ad6124661" in revisions
    rev = script.get_revision("859ad6124661")
    assert rev is not None
    assert rev.down_revision == "582609b0c9fe"


def test_doctors_migration_upgrade_and_downgrade() -> None:
    engine = _create_sqlite_engine_with_fk()
    cfg = Config(str(ALEMBIC_INI))
    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "582609b0c9fe")
        command.upgrade(cfg, "859ad6124661")
        assert "doctors" in inspect(connection).get_table_names()

        command.downgrade(cfg, "582609b0c9fe")
        table_names = set(inspect(connection).get_table_names())
        assert "doctors" not in table_names
        assert {"clinics", "users", "clinic_memberships", "patients"}.issubset(
            table_names
        )
    engine.dispose()


def test_create_doctor_permissions_validations_and_duplicate_prevention(
    client: TestClient,
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="d-owner@clinic.example")
    admin = _create_user(db_session_factory, email="d-admin@clinic.example")
    doc1_user = _create_user(db_session_factory, email="d-doc1@clinic.example", full_name="Dr. One")
    doc2_user = _create_user(db_session_factory, email="d-doc2@clinic.example", full_name="Dr. Two")
    recep_user = _create_user(db_session_factory, email="d-recep@clinic.example")
    inactive_doc_user = _create_user(db_session_factory, email="d-inact@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Doc A", slug="doc-a")
    clinic_b = _create_clinic(db_session_factory, name="Doc B", slug="doc-b")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    admin_m = _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    doc1_m = _create_membership(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    doc2_m = _create_membership(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    recep_m = _create_membership(
        db_session_factory,
        user_id=recep_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    inact_m = _create_membership(
        db_session_factory,
        user_id=inactive_doc_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.DOCTOR,
        is_active=False,
    )
    other_clinic_doc_m = _create_membership(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic_b.id, role=ClinicRole.DOCTOR
    )

    # Doctor and receptionist cannot create doctor profiles.
    for blocked in (doc1_user, recep_user):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic_a.id}/doctors",
                headers=_auth_header(blocked),
                json={"clinic_membership_id": doc1_m.id},
            ).status_code
            == 403
        )

    # Cannot link non-doctor membership, inactive membership, or other clinic's membership.
    for bad_membership_id in (admin_m.id, recep_m.id, inact_m.id, other_clinic_doc_m.id):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic_a.id}/doctors",
                headers=_auth_header(owner),
                json={"clinic_membership_id": bad_membership_id},
            ).status_code
            == 409
        )

    # Invalid duration / extra fields -> 422.
    for bad_body in (
        {"clinic_membership_id": doc1_m.id, "consultation_duration_minutes": 4},
        {"clinic_membership_id": doc1_m.id, "consultation_duration_minutes": 481},
        {"clinic_membership_id": doc1_m.id, "clinic_id": clinic_b.id},
    ):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic_a.id}/doctors",
                headers=_auth_header(owner),
                json=bad_body,
            ).status_code
            == 422
        )

    # Admin creates doctor profile for doc1_m.
    created = client.post(
        f"/api/v1/clinics/{clinic_a.id}/doctors",
        headers=_auth_header(admin),
        json={
            "clinic_membership_id": doc1_m.id,
            "specialty": "  Cardiology  ",
            "consultation_duration_minutes": 20,
        },
    )
    assert created.status_code == 201
    payload = created.json()
    assert payload["clinic_id"] == clinic_a.id
    assert payload["clinic_membership_id"] == doc1_m.id
    assert payload["user_id"] == doc1_user.id
    assert payload["specialty"] == "Cardiology"
    assert payload["consultation_duration_minutes"] == 20
    assert payload["user"]["full_name"] == "Dr. One"
    assert "hashed_password" not in payload["user"]

    # Duplicate doctor profile for same membership -> 409.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/doctors",
            headers=_auth_header(owner),
            json={"clinic_membership_id": doc1_m.id},
        ).status_code
        == 409
    )

    # Simulated concurrent duplicate race -> 409.
    real_exists = doctor_service._doctor_exists_for_membership
    calls = 0

    def racing_exists(db: Session, *, clinic_membership_id: int) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            with db_session_factory() as concurrent_db:
                concurrent_db.add(
                    Doctor(clinic_id=clinic_a.id, clinic_membership_id=clinic_membership_id)
                )
                concurrent_db.commit()
            return False
        return real_exists(db, clinic_membership_id=clinic_membership_id)

    monkeypatch.setattr(doctor_service, "_doctor_exists_for_membership", racing_exists)
    race_resp = client.post(
        f"/api/v1/clinics/{clinic_a.id}/doctors",
        headers=_auth_header(owner),
        json={"clinic_membership_id": doc2_m.id, "specialty": "   "},
    )
    assert race_resp.status_code == 409
    assert calls == 2


def test_doctor_directory_update_deactivate_and_membership_deactivation_coupling(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="dd-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="dd-doc@clinic.example", full_name="Dr. Jane")
    recep_user = _create_user(db_session_factory, email="dd-recep@clinic.example")
    other_owner = _create_user(db_session_factory, email="dd-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Dir A", slug="dir-a")
    clinic_b = _create_clinic(db_session_factory, name="Dir B", slug="dir-b")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic_a.id, role=ClinicRole.DOCTOR
    )
    _create_membership(
        db_session_factory,
        user_id=recep_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    other_doc_m = _create_membership(
        db_session_factory, user_id=other_owner.id, clinic_id=clinic_b.id, role=ClinicRole.DOCTOR
    )

    doc_a = client.post(
        f"/api/v1/clinics/{clinic_a.id}/doctors",
        headers=_auth_header(owner),
        json={"clinic_membership_id": doc_m.id, "specialty": "Pediatrics"},
    ).json()
    with db_session_factory() as db:
        other_doc = Doctor(clinic_id=clinic_b.id, clinic_membership_id=other_doc_m.id)
        db.add(other_doc)
        db.commit()
        db.refresh(other_doc)
        other_doc_id = other_doc.id

    # Doctor and receptionist can view directory and profile; cross-clinic returns 404.
    for member in (owner, doc_user, recep_user):
        listed = client.get(
            f"/api/v1/clinics/{clinic_a.id}/doctors", headers=_auth_header(member)
        )
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [doc_a["id"]]

        fetched = client.get(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}",
            headers=_auth_header(member),
        )
        assert fetched.status_code == 200

        assert (
            client.get(
                f"/api/v1/clinics/{clinic_a.id}/doctors/{other_doc_id}",
                headers=_auth_header(member),
            ).status_code
            == 404
        )

    # Doctor cannot update or deactivate own profile via management endpoints.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}",
            headers=_auth_header(doc_user),
            json={"specialty": "Self Edit"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}/deactivate",
            headers=_auth_header(doc_user),
        ).status_code
        == 403
    )

    # Owner updates doctor profile.
    patched = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}",
        headers=_auth_header(owner),
        json={"specialty": "   ", "consultation_duration_minutes": 45},
    )
    assert patched.status_code == 200
    assert patched.json()["specialty"] is None
    assert patched.json()["consultation_duration_minutes"] == 45

    # Deactivating the linked ClinicMembership makes the doctor unusable and hides it from directory.
    deact_m = client.post(
        f"/api/v1/clinics/{clinic_a.id}/members/{doc_m.id}/deactivate",
        headers=_auth_header(owner),
    )
    assert deact_m.status_code == 200

    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/doctors", headers=_auth_header(owner)
        ).json()
        == []
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}",
            headers=_auth_header(owner),
            json={"specialty": "Should Fail"},
        ).status_code
        == 409
    )
    with db_session_factory() as db:
        with pytest.raises(InactiveDoctorError):
            get_usable_doctor(db, clinic_id=clinic_a.id, doctor_id=doc_a["id"])

    # Reactivate membership in test DB, change role away from doctor -> InvalidDoctorMembershipError.
    with db_session_factory() as db:
        m = db.get(ClinicMembership, doc_m.id)
        assert m is not None
        m.is_active = True
        m.role = ClinicRole.ADMIN
        db.commit()

    with db_session_factory() as db:
        with pytest.raises(InvalidDoctorMembershipError):
            get_usable_doctor(db, clinic_id=clinic_a.id, doctor_id=doc_a["id"])

    # Restore doctor role and soft-deactivate the doctor profile itself.
    with db_session_factory() as db:
        m = db.get(ClinicMembership, doc_m.id)
        assert m is not None
        m.role = ClinicRole.DOCTOR
        db.commit()

    deact_doc = client.post(
        f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}/deactivate",
        headers=_auth_header(owner),
    )
    assert deact_doc.status_code == 200
    assert deact_doc.json()["is_active"] is False

    # Already inactive -> 409, and record remains in DB.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a['id']}/deactivate",
            headers=_auth_header(owner),
        ).status_code
        == 409
    )
    with db_session_factory() as db:
        assert db.scalar(select(Doctor).where(Doctor.id == doc_a["id"])) is not None


def test_update_doctor_lock_order_and_inactive_clinic_handling(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="doclock-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="doclock-doc@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Doc Lock Clinic", slug="doc-lock")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )
    created = client.post(
        f"/api/v1/clinics/{clinic.id}/doctors",
        headers=_auth_header(owner),
        json={"clinic_membership_id": doc_m.id, "specialty": "Pediatrics"},
    )
    assert created.status_code == 201
    doc_id = created.json()["id"]

    with db_session_factory() as db:
        locked_tables: list[str] = []

        def _capture(execute_state) -> None:
            stmt = execute_state.statement
            if getattr(stmt, "_for_update_arg", None) is None:
                return
            sql_lower = str(stmt.compile(dialect=mysql.dialect())).lower()
            for candidate in ("clinic_memberships", "clinics", "doctors", "users"):
                if f"from {candidate}" in sql_lower:
                    locked_tables.append(candidate)
                    break

        event.listen(db, "do_orm_execute", _capture)
        updated = update_doctor(
            db,
            clinic_id=clinic.id,
            doctor_id=doc_id,
            payload=DoctorUpdateRequest(specialty="Neurology"),
        )
        assert updated.specialty == "Neurology"
        assert locked_tables == ["doctors", "clinics", "clinic_memberships", "users"]

    with db_session_factory() as db:
        c = db.get(Clinic, clinic.id)
        assert c is not None
        c.is_active = False
        db.commit()

    with db_session_factory() as db:
        with pytest.raises(InactiveClinicError):
            update_doctor(
                db,
                clinic_id=clinic.id,
                doctor_id=doc_id,
                payload=DoctorUpdateRequest(specialty="Closed"),
            )


def test_create_doctor_integrity_error_uses_scalar_membership_id_after_rollback(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc_user = _create_user(db_session_factory, email="docrace@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Race Clinic", slug="race-clinic")
    doc_m = _create_membership(
        db_session_factory,
        user_id=doc_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )

    with db_session_factory() as db:
        seen_ids: list[int] = []

        def fake_exists(session, *, clinic_membership_id: int) -> bool:
            assert isinstance(clinic_membership_id, int)
            seen_ids.append(clinic_membership_id)
            return len(seen_ids) > 1

        def fail_commit() -> None:
            raise IntegrityError("INSERT", {}, Exception("duplicate doctor"))

        monkeypatch.setattr(doctor_service, "_doctor_exists_for_membership", fake_exists)
        monkeypatch.setattr(db, "commit", fail_commit)

        with pytest.raises(DuplicateDoctorProfileError):
            create_doctor(
                db,
                clinic_id=clinic.id,
                payload=DoctorCreateRequest(
                    clinic_membership_id=doc_m.id,
                    specialty="Dermatology",
                ),
            )

        assert seen_ids == [doc_m.id, doc_m.id]


def test_create_doctor_locks_active_clinic_and_availability_rejects_excessive_periods(
    client: TestClient,
    db_session_factory,
) -> None:
    from app.services.clinic_membership_service import InactiveClinicError

    owner = _create_user(db_session_factory, email="doclock-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="doclock-doc@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Doc Lock", slug="doc-lock")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    doc_m = _create_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )

    created = client.post(
        f"/api/v1/clinics/{clinic.id}/doctors",
        headers=_auth_header(owner),
        json={"clinic_membership_id": doc_m.id, "specialty": "General"},
    )
    assert created.status_code == 201
    doc_id = created.json()["id"]

    # Availability batch > 100 periods is rejected cleanly with 422.
    too_many = client.put(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc_id}/availability",
        headers=_auth_header(owner),
        json={
            "periods": [
                {
                    "day_of_week": i % 7,
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "is_active": False,
                }
                for i in range(101)
            ]
        },
    )
    assert too_many.status_code == 422

    # Service-level create_doctor & deactivate_doctor reject inactive clinic cleanly.
    with db_session_factory() as db:
        c_row = db.get(Clinic, clinic.id)
        assert c_row is not None
        c_row.is_active = False
        db.commit()

    doc_user2 = _create_user(db_session_factory, email="doclock-doc2@clinic.example")
    doc_m2 = _create_membership(
        db_session_factory, user_id=doc_user2.id, clinic_id=clinic.id, role=ClinicRole.DOCTOR
    )
    with db_session_factory() as db:
        with pytest.raises(InactiveClinicError):
            create_doctor(
                db,
                clinic_id=clinic.id,
                payload=DoctorCreateRequest(clinic_membership_id=doc_m2.id),
            )
        with pytest.raises(InactiveClinicError):
            doctor_service.deactivate_doctor(db, clinic_id=clinic.id, doctor_id=doc_id)

from datetime import date, time
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    Clinic,
    ClinicMembership,
    ClinicRole,
    Doctor,
    DoctorAvailability,
    DoctorTimeOff,
    User,
)
from app.schemas.doctor_schedule import (
    DoctorAvailabilityPeriodInput,
    DoctorAvailabilityPutRequest,
    DoctorTimeOffCreateRequest,
)
from app.services import doctor_schedule_service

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


def _create_user(db_session_factory, *, email: str) -> User:
    with db_session_factory() as db:
        user = User(
            email=email,
            hashed_password=hash_password("ClinicPass#2026"),
            full_name="Schedule User",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _create_clinic(db_session_factory, *, name: str, slug: str) -> Clinic:
    with db_session_factory() as db:
        clinic = Clinic(name=name, slug=slug)
        db.add(clinic)
        db.commit()
        db.refresh(clinic)
        return clinic


def _create_doctor_with_membership(
    db_session_factory,
    *,
    user_id: int,
    clinic_id: int,
    is_active: bool = True,
) -> tuple[ClinicMembership, Doctor]:
    with db_session_factory() as db:
        membership = ClinicMembership(
            user_id=user_id,
            clinic_id=clinic_id,
            role=ClinicRole.DOCTOR,
        )
        db.add(membership)
        db.flush()
        doctor = Doctor(
            clinic_id=clinic_id,
            clinic_membership_id=membership.id,
            is_active=is_active,
        )
        db.add(doctor)
        db.commit()
        db.refresh(membership)
        db.refresh(doctor)
        return membership, doctor


def _create_membership(
    db_session_factory, *, user_id: int, clinic_id: int, role: ClinicRole
) -> ClinicMembership:
    with db_session_factory() as db:
        membership = ClinicMembership(
            user_id=user_id, clinic_id=clinic_id, role=role
        )
        db.add(membership)
        db.commit()
        db.refresh(membership)
        return membership


def _auth_header(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id)}"}


def test_doctor_schedule_models_and_migration() -> None:
    assert "doctor_availabilities" in Base.metadata.tables
    assert "doctor_time_off" in Base.metadata.tables

    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    rev = script.get_revision("39ec2ddcc9b3")
    assert rev is not None
    assert rev.down_revision == "859ad6124661"

    engine = _create_sqlite_engine_with_fk()
    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "859ad6124661")
        command.upgrade(cfg, "39ec2ddcc9b3")
        tables = set(inspect(connection).get_table_names())
        assert {"doctor_availabilities", "doctor_time_off"}.issubset(tables)

        command.downgrade(cfg, "859ad6124661")
        tables_after = set(inspect(connection).get_table_names())
        assert "doctor_availabilities" not in tables_after
        assert "doctor_time_off" not in tables_after
        assert "doctors" in tables_after
    engine.dispose()


def test_doctor_availability_permissions_multi_period_and_overlap_validation(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="sched-owner@clinic.example")
    admin = _create_user(db_session_factory, email="sched-admin@clinic.example")
    doc1_user = _create_user(db_session_factory, email="sched-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="sched-doc2@clinic.example")
    recep_user = _create_user(db_session_factory, email="sched-recep@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Sched A", slug="sched-a")
    clinic_b = _create_clinic(db_session_factory, name="Sched B", slug="sched-b")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=admin.id, clinic_id=clinic_a.id, role=ClinicRole.ADMIN
    )
    _create_membership(
        db_session_factory,
        user_id=recep_user.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _, doc1 = _create_doctor_with_membership(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic_a.id
    )
    _, doc2 = _create_doctor_with_membership(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic_a.id
    )
    _, doc_other_clinic = _create_doctor_with_membership(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic_b.id
    )

    valid_schedule = {
        "periods": [
            {"day_of_week": 0, "start_time": "09:00:00", "end_time": "12:00:00"},
            {"day_of_week": 0, "start_time": "13:00:00", "end_time": "17:00:00"},
            {"day_of_week": 6, "start_time": "10:00:00", "end_time": "14:00:00", "is_active": False},
        ]
    }

    # Another doctor and receptionist cannot modify doc1's schedule.
    for blocked in (doc2_user, recep_user):
        assert (
            client.put(
                f"/api/v1/clinics/{clinic_a.id}/doctors/{doc1.id}/availability",
                headers=_auth_header(blocked),
                json=valid_schedule,
            ).status_code
            == 403
        )

    # Invalid payloads rejected with 422.
    for bad_schedule in (
        {"periods": [{"day_of_week": 7, "start_time": "09:00:00", "end_time": "10:00:00"}]},
        {"periods": [{"day_of_week": 0, "start_time": "12:00:00", "end_time": "12:00:00"}]},
        {"periods": [{"day_of_week": 0, "start_time": "09:00:00Z", "end_time": "12:00:00Z"}]},
        {
            "periods": [
                {"day_of_week": 1, "start_time": "09:00:00", "end_time": "12:30:00"},
                {"day_of_week": 1, "start_time": "12:00:00", "end_time": "15:00:00"},
            ]
        },
    ):
        assert (
            client.put(
                f"/api/v1/clinics/{clinic_a.id}/doctors/{doc1.id}/availability",
                headers=_auth_header(owner),
                json=bad_schedule,
            ).status_code
            == 422
        )

    # Doctor themselves can set weekly schedule with multiple periods/day.
    put_resp = client.put(
        f"/api/v1/clinics/{clinic_a.id}/doctors/{doc1.id}/availability",
        headers=_auth_header(doc1_user),
        json=valid_schedule,
    )
    assert put_resp.status_code == 200
    assert len(put_resp.json()) == 3

    # Adjacent periods (12:00 end -> 12:00 start) are allowed when admin updates.
    adj_resp = client.put(
        f"/api/v1/clinics/{clinic_a.id}/doctors/{doc1.id}/availability",
        headers=_auth_header(admin),
        json={
            "periods": [
                {"day_of_week": 2, "start_time": "09:00:00", "end_time": "12:00:00"},
                {"day_of_week": 2, "start_time": "12:00:00", "end_time": "16:00:00"},
            ]
        },
    )
    assert adj_resp.status_code == 200
    assert len(adj_resp.json()) == 2

    # Any clinic member can read availability; cross-clinic IDOR returns 404.
    get_resp = client.get(
        f"/api/v1/clinics/{clinic_a.id}/doctors/{doc1.id}/availability",
        headers=_auth_header(recep_user),
    )
    assert get_resp.status_code == 200
    assert len(get_resp.json()) == 2

    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_other_clinic.id}/availability",
            headers=_auth_header(owner),
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_other_clinic.id}/availability",
            headers=_auth_header(owner),
            json=valid_schedule,
        ).status_code
        == 404
    )

    # Check inactive doc2 cannot have schedule edited.
    with db_session_factory() as db:
        d2 = db.get(Doctor, doc2.id)
        assert d2 is not None
        d2.is_active = False
        db.commit()
    assert (
        client.put(
            f"/api/v1/clinics/{clinic_a.id}/doctors/{doc2.id}/availability",
            headers=_auth_header(owner),
            json=valid_schedule,
        ).status_code
        == 409
    )


def test_doctor_time_off_crud_overlap_and_soft_deactivation(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="to-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="to-doc@clinic.example")
    other_doc_user = _create_user(db_session_factory, email="to-doc2@clinic.example")
    recep_user = _create_user(db_session_factory, email="to-recep@clinic.example")

    clinic = _create_clinic(db_session_factory, name="TimeOff Clinic", slug="to-clinic")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory,
        user_id=recep_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _, doc = _create_doctor_with_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id
    )
    _, _ = _create_doctor_with_membership(
        db_session_factory, user_id=other_doc_user.id, clinic_id=clinic.id
    )

    # Invalid date range rejected with 422.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
            headers=_auth_header(doc_user),
            json={"start_date": "2026-12-20", "end_date": "2026-12-18"},
        ).status_code
        == 422
    )

    # Receptionist and another doctor cannot add time-off.
    for blocked in (recep_user, other_doc_user):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
                headers=_auth_header(blocked),
                json={"start_date": "2026-12-20", "end_date": "2026-12-20"},
            ).status_code
            == 403
        )

    # Doctor creates single-day leave.
    single = client.post(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
        headers=_auth_header(doc_user),
        json={
            "start_date": "2026-12-24",
            "end_date": "2026-12-24",
            "reason": "  Holiday  ",
        },
    )
    assert single.status_code == 201
    single_id = single.json()["id"]
    assert single.json()["reason"] == "Holiday"

    # Overlapping range returns 409.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
            headers=_auth_header(owner),
            json={"start_date": "2026-12-23", "end_date": "2026-12-25"},
        ).status_code
        == 409
    )

    # Receptionist can read time-off list.
    listed = client.get(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
        headers=_auth_header(recep_user),
    )
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [single_id]

    # Soft-deactivate time-off via DELETE.
    deleted = client.delete(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off/{single_id}",
        headers=_auth_header(owner),
    )
    assert deleted.status_code == 200
    assert deleted.json()["is_active"] is False

    with db_session_factory() as db:
        row = db.scalar(select(DoctorTimeOff).where(DoctorTimeOff.id == single_id))
        assert row is not None
        assert row.is_active is False

    # Already inactive -> 409.
    assert (
        client.delete(
            f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off/{single_id}",
            headers=_auth_header(owner),
        ).status_code
        == 409
    )

    # Once deactivated, a new overlapping date range succeeds.
    recreated = client.post(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc.id}/time-off",
        headers=_auth_header(doc_user),
        json={"start_date": "2026-12-23", "end_date": "2026-12-25"},
    )
    assert recreated.status_code == 201


def test_doctor_schedule_lock_ordering_rollback_and_deadlock_retry(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="sched-lock-owner@clinic.example")
    recep = _create_user(db_session_factory, email="sched-lock-recep@clinic.example")
    doc_user = _create_user(db_session_factory, email="sched-lock-doc@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Sched Lock", slug="sched-lock")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    recep_m = _create_membership(
        db_session_factory,
        user_id=recep.id,
        clinic_id=clinic.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _, doc = _create_doctor_with_membership(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id
    )

    # 1. Verify Doctor -> Clinic(S) -> ClinicMembership(S) -> User(S) lock order and that
    # replace_doctor_availability returns committed entries directly (no post-commit list_doctor_availability).
    def _no_post_commit_requery(*args, **kwargs):
        raise AssertionError("list_doctor_availability should not be called post-commit")

    monkeypatch.setattr(
        doctor_schedule_service, "list_doctor_availability", _no_post_commit_requery
    )

    with db_session_factory() as db:
        locked_tables: list[str] = []

        def _capture(execute_state) -> None:
            stmt = execute_state.statement
            if getattr(stmt, "_for_update_arg", None) is None:
                return
            sql_lower = str(stmt.compile(dialect=mysql.dialect())).lower()
            for candidate in (
                "doctor_time_off",
                "doctor_availabilities",
                "clinic_memberships",
                "clinics",
                "doctors",
                "users",
            ):
                if f"from {candidate}" in sql_lower:
                    locked_tables.append(candidate)
                    break

        event.listen(db, "do_orm_execute", _capture)
        returned = doctor_schedule_service.replace_doctor_availability(
            db,
            actor_membership=owner_m,
            doctor_id=doc.id,
            payload=DoctorAvailabilityPutRequest(
                periods=[
                    DoctorAvailabilityPeriodInput(
                        day_of_week=2, start_time=time(9, 0), end_time=time(12, 0)
                    ),
                    DoctorAvailabilityPeriodInput(
                        day_of_week=0, start_time=time(10, 0), end_time=time(13, 0)
                    ),
                ]
            ),
        )
        assert locked_tables == ["doctors", "clinics", "clinic_memberships", "users"]
        assert [(e.day_of_week, e.start_time) for e in returned] == [
            (0, time(10, 0)),
            (2, time(9, 0)),
        ]

    # 2. Verify rollback on SchedulePermissionError and TimeOffConflictError / TimeOffNotFoundError.
    with db_session_factory() as db:
        rb_count = 0
        real_rb = db.rollback

        def _count_rb() -> None:
            nonlocal rb_count
            rb_count += 1
            real_rb()

        monkeypatch.setattr(db, "rollback", _count_rb)
        with pytest.raises(doctor_schedule_service.SchedulePermissionError):
            doctor_schedule_service.replace_doctor_availability(
                db,
                actor_membership=recep_m,
                doctor_id=doc.id,
                payload=DoctorAvailabilityPutRequest(periods=[]),
            )
        with pytest.raises(doctor_schedule_service.TimeOffNotFoundError):
            doctor_schedule_service.deactivate_doctor_time_off(
                db,
                actor_membership=owner_m,
                doctor_id=doc.id,
                time_off_id=999999,
            )
        assert rb_count == 2

    # 3. Bounded MySQL 1213 retry (max 3 attempts) succeeds on attempt 3; 1205 fails immediately.
    class _FakeMySQLException(Exception):
        def __init__(self, errno: int) -> None:
            super().__init__(f"MySQL error {errno}")
            self.args = (errno, "Deadlock")

    with db_session_factory() as db:
        commit_attempts = 0
        rb_count = 0
        real_commit = db.commit
        real_rb = db.rollback

        def _deadlock_twice() -> None:
            nonlocal commit_attempts
            commit_attempts += 1
            if commit_attempts < 3:
                raise OperationalError("INSERT INTO doctor_time_off", {}, _FakeMySQLException(1213))
            real_commit()

        def _count_rb_retry() -> None:
            nonlocal rb_count
            rb_count += 1
            real_rb()

        monkeypatch.setattr(db, "commit", _deadlock_twice)
        monkeypatch.setattr(db, "rollback", _count_rb_retry)
        created = doctor_schedule_service.create_doctor_time_off(
            db,
            actor_membership=owner_m,
            doctor_id=doc.id,
            payload=DoctorTimeOffCreateRequest(
                start_date=date(2027, 6, 1),
                end_date=date(2027, 6, 2),
                reason="Retry OK",
            ),
        )
        assert created.reason == "Retry OK"
        assert commit_attempts == 3
        assert rb_count == 2

    with db_session_factory() as db:
        commit_attempts = 0
        rb_count = 0
        real_rb = db.rollback

        def _timeout_commit() -> None:
            nonlocal commit_attempts
            commit_attempts += 1
            raise OperationalError("INSERT INTO doctor_time_off", {}, _FakeMySQLException(1205))

        def _count_rb_timeout() -> None:
            nonlocal rb_count
            rb_count += 1
            real_rb()

        monkeypatch.setattr(db, "commit", _timeout_commit)
        monkeypatch.setattr(db, "rollback", _count_rb_timeout)
        with pytest.raises(OperationalError):
            doctor_schedule_service.create_doctor_time_off(
                db,
                actor_membership=owner_m,
                doctor_id=doc.id,
                payload=DoctorTimeOffCreateRequest(
                    start_date=date(2027, 6, 10),
                    end_date=date(2027, 6, 10),
                ),
            )
        assert commit_attempts == 1
        assert rb_count == 1

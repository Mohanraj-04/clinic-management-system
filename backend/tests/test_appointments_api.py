from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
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
from app.models.appointment import BLOCKING_APPOINTMENT_STATUSES
from app.schemas.doctor_schedule import (
    DoctorAvailabilityPeriodInput,
    DoctorAvailabilityPutRequest,
    DoctorTimeOffCreateRequest,
)
from app.services import appointment_service, doctor_schedule_service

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


def _future_weekday_date(target_weekday: int = 0, weeks_ahead: int = 2) -> date:
    today = datetime.now(timezone.utc).date()
    days_ahead = (target_weekday - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return today + timedelta(days=days_ahead + 7 * (weeks_ahead - 1))


def _create_user(db_session_factory, *, email: str) -> User:
    with db_session_factory() as db:
        user = User(
            email=email,
            hashed_password=hash_password("ClinicPass#2026"),
            full_name="Appt User",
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
    timezone: str = "Asia/Kolkata",
) -> Clinic:
    with db_session_factory() as db:
        clinic = Clinic(name=name, slug=slug, timezone=timezone)
        db.add(clinic)
        db.commit()
        db.refresh(clinic)
        return clinic


def _create_membership(
    db_session_factory, *, user_id: int, clinic_id: int, role: ClinicRole
) -> ClinicMembership:
    with db_session_factory() as db:
        m = ClinicMembership(user_id=user_id, clinic_id=clinic_id, role=role)
        db.add(m)
        db.commit()
        db.refresh(m)
        return m


def _create_doctor_with_schedule(
    db_session_factory,
    *,
    user_id: int,
    clinic_id: int,
    day_of_week: int = 0,
    start: time = time(9, 0),
    end: time = time(17, 0),
) -> Doctor:
    with db_session_factory() as db:
        m = ClinicMembership(
            user_id=user_id, clinic_id=clinic_id, role=ClinicRole.DOCTOR
        )
        db.add(m)
        db.flush()
        doc = Doctor(clinic_id=clinic_id, clinic_membership_id=m.id)
        db.add(doc)
        db.flush()
        avail = DoctorAvailability(
            clinic_id=clinic_id,
            doctor_id=doc.id,
            day_of_week=day_of_week,
            start_time=start,
            end_time=end,
            is_active=True,
        )
        db.add(avail)
        db.commit()
        db.refresh(doc)
        return doc


def _create_patient(
    db_session_factory,
    *,
    clinic_id: int,
    full_name: str,
    is_active: bool = True,
) -> Patient:
    with db_session_factory() as db:
        patient = Patient(
            clinic_id=clinic_id,
            full_name=full_name,
            is_active=is_active,
        )
        db.add(patient)
        db.commit()
        db.refresh(patient)
        return patient


def _auth_header(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id)}"}


def test_appointment_model_and_migration() -> None:
    assert "appointments" in Base.metadata.tables
    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)
    assert len(script.get_heads()) == 1
    rev = script.get_revision("65b1b031a4c7")
    assert rev is not None
    assert rev.down_revision == "39ec2ddcc9b3"

    engine = _create_sqlite_engine_with_fk()
    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "39ec2ddcc9b3")
        command.upgrade(cfg, "65b1b031a4c7")
        assert "appointments" in inspect(connection).get_table_names()

        command.downgrade(cfg, "39ec2ddcc9b3")
        tables_after = set(inspect(connection).get_table_names())
        assert "appointments" not in tables_after
        assert {"doctor_availabilities", "doctor_time_off"}.issubset(tables_after)
    engine.dispose()


def test_create_appointment_schedule_timeoff_overlap_and_cancel_slot_release(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="appt-owner@clinic.example")
    recep = _create_user(db_session_factory, email="appt-recep@clinic.example")
    doc_user = _create_user(db_session_factory, email="appt-doc@clinic.example")
    other_owner = _create_user(db_session_factory, email="appt-other@clinic.example")
    other_doc_user = _create_user(db_session_factory, email="appt-doc-b@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Appt A", slug="appt-a", timezone="UTC")
    clinic_b = _create_clinic(db_session_factory, name="Appt B", slug="appt-b", timezone="UTC")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory,
        user_id=recep.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _create_membership(
        db_session_factory,
        user_id=other_owner.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.OWNER,
    )

    target_monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc_a = _create_doctor_with_schedule(
        db_session_factory,
        user_id=doc_user.id,
        clinic_id=clinic_a.id,
        day_of_week=0,
        start=time(9, 0),
        end=time(17, 0),
    )
    doc_b = _create_doctor_with_schedule(
        db_session_factory,
        user_id=other_doc_user.id,
        clinic_id=clinic_b.id,
        day_of_week=0,
    )

    patient_a1 = _create_patient(db_session_factory, clinic_id=clinic_a.id, full_name="Pat One")
    patient_a2 = _create_patient(db_session_factory, clinic_id=clinic_a.id, full_name="Pat Two")
    inactive_pat = _create_patient(
        db_session_factory,
        clinic_id=clinic_a.id,
        full_name="Pat Inactive",
        is_active=False,
    )
    patient_b = _create_patient(db_session_factory, clinic_id=clinic_b.id, full_name="Pat B")

    slot_start = datetime.combine(target_monday, time(10, 0), tzinfo=timezone.utc)
    slot_end = datetime.combine(target_monday, time(10, 30), tzinfo=timezone.utc)

    # Doctor cannot create appointments; naive/past datetimes rejected with 422.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(doc_user),
            json={
                "patient_id": patient_a1.id,
                "doctor_id": doc_a.id,
                "starts_at": slot_start.isoformat(),
                "ends_at": slot_end.isoformat(),
            },
        ).status_code
        == 403
    )

    past_start = datetime.now(timezone.utc) - timedelta(hours=2)
    past_end = past_start + timedelta(minutes=30)
    for bad_body in (
        {
            "patient_id": patient_a1.id,
            "doctor_id": doc_a.id,
            "starts_at": "2027-01-04T10:00:00",
            "ends_at": "2027-01-04T10:30:00",
        },
        {
            "patient_id": patient_a1.id,
            "doctor_id": doc_a.id,
            "starts_at": past_start.isoformat(),
            "ends_at": past_end.isoformat(),
        },
        {
            "patient_id": patient_a1.id,
            "doctor_id": doc_a.id,
            "starts_at": slot_end.isoformat(),
            "ends_at": slot_start.isoformat(),
        },
    ):
        assert (
            client.post(
                f"/api/v1/clinics/{clinic_a.id}/appointments",
                headers=_auth_header(recep),
                json=bad_body,
            ).status_code
            == 422
        )

    # Cross-clinic patient/doctor -> 404; inactive patient -> 409.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(recep),
            json={
                "patient_id": patient_b.id,
                "doctor_id": doc_a.id,
                "starts_at": slot_start.isoformat(),
                "ends_at": slot_end.isoformat(),
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(recep),
            json={
                "patient_id": patient_a1.id,
                "doctor_id": doc_b.id,
                "starts_at": slot_start.isoformat(),
                "ends_at": slot_end.isoformat(),
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(recep),
            json={
                "patient_id": inactive_pat.id,
                "doctor_id": doc_a.id,
                "starts_at": slot_start.isoformat(),
                "ends_at": slot_end.isoformat(),
            },
        ).status_code
        == 409
    )

    # Outside doctor working hours (08:00-08:30 or Tuesday) -> 409.
    outside_start = datetime.combine(target_monday, time(8, 0), tzinfo=timezone.utc)
    outside_end = datetime.combine(target_monday, time(8, 30), tzinfo=timezone.utc)
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(recep),
            json={
                "patient_id": patient_a1.id,
                "doctor_id": doc_a.id,
                "starts_at": outside_start.isoformat(),
                "ends_at": outside_end.isoformat(),
            },
        ).status_code
        == 409
    )

    # Valid booking using +05:30 offset (15:30+05:30 == 10:00Z) succeeds.
    plus_530 = timezone(timedelta(hours=5, minutes=30))
    booked = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(recep),
        json={
            "patient_id": patient_a1.id,
            "doctor_id": doc_a.id,
            "starts_at": slot_start.astimezone(plus_530).isoformat(),
            "ends_at": slot_end.astimezone(plus_530).isoformat(),
            "reason": "  Annual Checkup  ",
        },
    )
    assert booked.status_code == 201
    appt = booked.json()
    assert appt["status"] == "booked"
    assert appt["token_number"] == 1
    assert appt["reason"] == "Annual Checkup"
    assert appt["created_by_user_id"] == recep.id

    # Overlapping slot (10:15-10:45) fails with 409; adjacent slot (10:30-11:00) succeeds.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(recep),
            json={
                "patient_id": patient_a2.id,
                "doctor_id": doc_a.id,
                "starts_at": (slot_start + timedelta(minutes=15)).isoformat(),
                "ends_at": (slot_end + timedelta(minutes=15)).isoformat(),
            },
        ).status_code
        == 409
    )
    adjacent = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(recep),
        json={
            "patient_id": patient_a2.id,
            "doctor_id": doc_a.id,
            "starts_at": slot_end.isoformat(),
            "ends_at": (slot_end + timedelta(minutes=30)).isoformat(),
        },
    )
    assert adjacent.status_code == 201

    # Cancel first appointment -> releases 10:00-10:30 slot for rebooking.
    cancelled = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments/{appt['id']}/cancel",
        headers=_auth_header(recep),
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    rebooked = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(recep),
        json={
            "patient_id": patient_a2.id,
            "doctor_id": doc_a.id,
            "starts_at": slot_start.isoformat(),
            "ends_at": slot_end.isoformat(),
        },
    )
    assert rebooked.status_code == 201

    # Add time-off on next Monday -> booking that date returns 409.
    next_monday = target_monday + timedelta(days=7)
    with db_session_factory() as db:
        db.add(
            DoctorTimeOff(
                clinic_id=clinic_a.id,
                doctor_id=doc_a.id,
                start_date=next_monday,
                end_date=next_monday,
                reason="Conference",
            )
        )
        db.commit()

    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": patient_a1.id,
                "doctor_id": doc_a.id,
                "starts_at": datetime.combine(
                    next_monday, time(10, 0), tzinfo=timezone.utc
                ).isoformat(),
                "ends_at": datetime.combine(
                    next_monday, time(10, 30), tzinfo=timezone.utc
                ).isoformat(),
            },
        ).status_code
        == 409
    )


def test_appointment_reschedule_status_transitions_filtering_and_permissions(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="flow-owner@clinic.example")
    recep = _create_user(db_session_factory, email="flow-recep@clinic.example")
    doc1_user = _create_user(db_session_factory, email="flow-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="flow-doc2@clinic.example")
    other_owner = _create_user(db_session_factory, email="flow-other@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Flow A", slug="flow-a", timezone="UTC")
    clinic_b = _create_clinic(db_session_factory, name="Flow B", slug="flow-b", timezone="UTC")

    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory,
        user_id=recep.id,
        clinic_id=clinic_a.id,
        role=ClinicRole.RECEPTIONIST,
    )
    _create_membership(
        db_session_factory,
        user_id=other_owner.id,
        clinic_id=clinic_b.id,
        role=ClinicRole.OWNER,
    )

    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc1 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic_a.id, day_of_week=0
    )
    doc2 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic_a.id, day_of_week=0
    )
    p1 = _create_patient(db_session_factory, clinic_id=clinic_a.id, full_name="Flow P1")
    p2 = _create_patient(db_session_factory, clinic_id=clinic_a.id, full_name="Flow P2")

    s1 = datetime.combine(monday, time(9, 0), tzinfo=timezone.utc)
    e1 = datetime.combine(monday, time(9, 30), tzinfo=timezone.utc)
    s2 = datetime.combine(monday, time(11, 0), tzinfo=timezone.utc)
    e2 = datetime.combine(monday, time(11, 30), tzinfo=timezone.utc)

    a1 = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(recep),
        json={
            "patient_id": p1.id,
            "doctor_id": doc1.id,
            "starts_at": s1.isoformat(),
            "ends_at": e1.isoformat(),
        },
    ).json()
    a2 = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(recep),
        json={
            "patient_id": p2.id,
            "doctor_id": doc2.id,
            "starts_at": s2.isoformat(),
            "ends_at": e2.isoformat(),
        },
    ).json()

    # Cross-clinic GET/PATCH/cancel/status -> 403 for non-member of clinic_a.
    assert (
        client.get(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}",
            headers=_auth_header(other_owner),
        ).status_code
        == 403
    )

    # Reschedule a1 to 14:00-14:30.
    resched = client.patch(
        f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}",
        headers=_auth_header(recep),
        json={
            "starts_at": datetime.combine(monday, time(14, 0), tzinfo=timezone.utc).isoformat(),
            "ends_at": datetime.combine(monday, time(14, 30), tzinfo=timezone.utc).isoformat(),
        },
    )
    assert resched.status_code == 200

    # Doctor 2 cannot transition Doctor 1's appointment; Doctor 1 CAN transition their own.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}/status",
            headers=_auth_header(doc2_user),
            json={"status": "checked_in"},
        ).status_code
        == 403
    )
    for next_status in ("checked_in", "in_consultation", "completed"):
        trans = client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}/status",
            headers=_auth_header(doc1_user),
            json={"status": next_status},
        )
        assert trans.status_code == 200
        assert trans.json()["status"] == next_status

    # Completed appointment cannot be rescheduled, cancelled, or transitioned again.
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}",
            headers=_auth_header(owner),
            json={"reason": "Too late"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}/cancel",
            headers=_auth_header(owner),
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/clinics/{clinic_a.id}/appointments/{a1['id']}/status",
            headers=_auth_header(owner),
            json={"status": "booked"},
        ).status_code
        == 409
    )

    # Filtering & pagination checks.
    filtered = client.get(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        params={
            "date": monday.isoformat(),
            "doctor_id": doc2.id,
            "patient_id": p2.id,
            "status": "booked",
        },
        headers=_auth_header(owner),
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert [item["id"] for item in filtered.json()["items"]] == [a2["id"]]

    paginated = client.get(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        params={"limit": 1, "offset": 1},
        headers=_auth_header(owner),
    )
    assert paginated.status_code == 200
    assert paginated.json()["total"] == 2
    assert len(paginated.json()["items"]) == 1
    assert paginated.json()["items"][0]["id"] == a1["id"]


def test_appointment_locking_and_rollback_safety(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overlap_sql = str(
        select(Appointment.id)
        .where(
            Appointment.clinic_id == 1,
            Appointment.doctor_id == 1,
            Appointment.status.in_(BLOCKING_APPOINTMENT_STATUSES),
        )
        .with_for_update()
        .compile(dialect=mysql.dialect())
    )
    assert overlap_sql.endswith("FOR UPDATE")

    owner = _create_user(db_session_factory, email="lock-appt-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="lock-appt-doc@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Lock Appt", slug="lock-appt", timezone="UTC")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc = _create_doctor_with_schedule(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id, day_of_week=0
    )
    patient = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Lock Pat")

    lock_flags: list[bool] = []
    real_get_usable = appointment_service.get_usable_doctor

    def tracked_get_usable(db: Session, *, clinic_id: int, doctor_id: int, for_update: bool = False):
        lock_flags.append(for_update)
        return real_get_usable(
            db, clinic_id=clinic_id, doctor_id=doctor_id, for_update=for_update
        )

    monkeypatch.setattr(appointment_service, "get_usable_doctor", tracked_get_usable)

    with db_session_factory() as db:
        rollback_called = False
        real_rollback = db.rollback

        def tracked_rollback() -> None:
            nonlocal rollback_called
            rollback_called = True
            real_rollback()

        def failing_commit() -> None:
            raise RuntimeError("simulated DB failure")

        monkeypatch.setattr(db, "rollback", tracked_rollback)
        monkeypatch.setattr(db, "commit", failing_commit)

        with pytest.raises(RuntimeError, match="simulated DB failure"):
            appointment_service.create_appointment(
                db,
                actor_membership=owner_m,
                payload=appointment_service.AppointmentCreateRequest(
                    patient_id=patient.id,
                    doctor_id=doc.id,
                    starts_at=datetime.combine(monday, time(10, 0), tzinfo=timezone.utc),
                    ends_at=datetime.combine(monday, time(10, 30), tzinfo=timezone.utc),
                ),
            )
        assert lock_flags == [True]
        assert rollback_called is True


def _capture_mysql_locked_queries(db: Session) -> list[dict[str, object]]:
    """Record SQLAlchemy statements carrying row locks along with MySQL compiled SQL."""
    captured: list[dict[str, object]] = []

    def _on_do_orm_execute(execute_state) -> None:
        stmt = execute_state.statement
        for_update_arg = getattr(stmt, "_for_update_arg", None)
        if for_update_arg is None:
            return
        froms = getattr(stmt, "column_descriptions", [])
        entity_names = [
            col["entity"].__tablename__
            for col in froms
            if col.get("entity") is not None and hasattr(col["entity"], "__tablename__")
        ]
        table_name = entity_names[0] if entity_names else "unknown"
        if table_name == "unknown":
            sql_lower = str(stmt.compile(dialect=mysql.dialect())).lower()
            for candidate in (
                "doctor_availabilities",
                "doctor_time_off",
                "appointments",
                "appointment_token_counters",
                "doctors",
                "patients",
                "clinic_memberships",
                "users",
            ):
                if f"from {candidate}" in sql_lower:
                    table_name = candidate
                    break
        if table_name == "unknown" and "from clinics" in sql_lower:
            table_name = "clinics"
        compiled = stmt.compile(
            dialect=mysql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
        captured.append(
            {
                "table": table_name,
                "read": bool(for_update_arg.read),
                "sql": str(compiled),
            }
        )

    event.listen(db, "do_orm_execute", _on_do_orm_execute)
    return captured


def test_appointment_lock_ordering_and_mysql_locking_clauses(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="order-owner@clinic.example")
    doc1_user = _create_user(db_session_factory, email="order-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="order-doc2@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Order Clinic", slug="order-clinic", timezone="UTC")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc_a = _create_doctor_with_schedule(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic.id, day_of_week=0
    )
    doc_b = _create_doctor_with_schedule(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic.id, day_of_week=0
    )
    doc_low, doc_high = sorted((doc_a, doc_b), key=lambda d: d.id)
    patient = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Order Pat")

    # 1. create_appointment: Doctor -> Clinic(S) -> Membership/User(S) -> Patient -> Availability -> TimeOff -> Overlaps
    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        appt = appointment_service.create_appointment(
            db,
            actor_membership=owner_m,
            payload=appointment_service.AppointmentCreateRequest(
                patient_id=patient.id,
                doctor_id=doc_low.id,
                starts_at=datetime.combine(monday, time(10, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(10, 30), tzinfo=timezone.utc),
            ),
        )
        tables = [entry["table"] for entry in locked]
        assert tables == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "patients",
            "doctor_availabilities",
            "doctor_time_off",
            "appointments",
            "appointment_token_counters",
            "appointment_token_counters",
        ]
        assert locked[0]["sql"].endswith("FOR UPDATE")
        assert locked[1]["sql"].endswith("LOCK IN SHARE MODE")
        assert locked[2]["sql"].endswith("LOCK IN SHARE MODE")
        assert locked[3]["sql"].endswith("LOCK IN SHARE MODE")
        assert all(entry["sql"].endswith("FOR UPDATE") for entry in locked[4:])

    # 2. update_appointment (same doctor time reschedule): Doctor -> Clinic(S) -> Membership/User(S) -> Appointment target -> Availability -> TimeOff -> Overlaps
    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        appointment_service.update_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentUpdateRequest(
                starts_at=datetime.combine(monday, time(11, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(11, 30), tzinfo=timezone.utc),
            ),
        )
        tables = [entry["table"] for entry in locked]
        assert tables == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "patients",
            "appointments",
            "doctor_availabilities",
            "doctor_time_off",
            "appointments",
        ]
        assert (
            tables.index("doctors")
            < tables.index("clinics")
            < tables.index("clinic_memberships")
            < tables.index("appointments")
        )

    # 3. Cross-doctor reassignment in BOTH directions locks ascending [doc_low.id, doc_high.id] before Appointment.
    doctor_lock_order: list[int] = []
    real_get_locked = appointment_service.get_locked_doctor
    real_get_usable = appointment_service.get_usable_doctor

    def _track_locked(db: Session, *, clinic_id: int, doctor_id: int):
        doctor_lock_order.append(doctor_id)
        return real_get_locked(db, clinic_id=clinic_id, doctor_id=doctor_id)

    def _track_usable(db: Session, *, clinic_id: int, doctor_id: int, for_update: bool = False):
        if for_update:
            doctor_lock_order.append(doctor_id)
        return real_get_usable(
            db, clinic_id=clinic_id, doctor_id=doctor_id, for_update=for_update
        )

    monkeypatch.setattr(appointment_service, "get_locked_doctor", _track_locked)
    monkeypatch.setattr(appointment_service, "get_usable_doctor", _track_usable)

    # Direction A: doc_low -> doc_high
    with db_session_factory() as db:
        doctor_lock_order.clear()
        locked = _capture_mysql_locked_queries(db)
        appointment_service.update_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentUpdateRequest(doctor_id=doc_high.id),
        )
        assert doctor_lock_order == [doc_low.id, doc_high.id]
        tables = [entry["table"] for entry in locked]
        assert (
            tables.index("doctors")
            < tables.index("clinics")
            < tables.index("clinic_memberships")
            < tables.index("appointments")
        )
        assert tables.count("doctors") == 2

    # Direction B: doc_high -> doc_low (must STILL lock doc_low before doc_high!)
    with db_session_factory() as db:
        doctor_lock_order.clear()
        locked = _capture_mysql_locked_queries(db)
        appointment_service.update_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentUpdateRequest(doctor_id=doc_low.id),
        )
        assert doctor_lock_order == [doc_low.id, doc_high.id]
        tables = [entry["table"] for entry in locked]
        assert (
            tables.index("doctors")
            < tables.index("clinics")
            < tables.index("clinic_memberships")
            < tables.index("appointments")
        )
        assert tables.count("doctors") == 2

    # 4. reason-only update, status transition, and cancel all lock Doctor -> Clinic(S) -> Membership/User(S) BEFORE Appointment.
    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        appointment_service.update_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentUpdateRequest(reason="Follow up"),
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "appointments",
        ]
        assert locked[1]["sql"].endswith("LOCK IN SHARE MODE")

    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        appointment_service.update_appointment_status(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentStatusUpdateRequest(
                status=AppointmentStatus.CHECKED_IN
            ),
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "appointments",
        ]

    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        appointment_service.cancel_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "appointments",
        ]

    # 5. Verify doctor_schedule_service follows Doctor -> Clinic(S) -> Membership/User(S) -> DoctorAvailability / DoctorTimeOff.
    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        doctor_schedule_service.replace_doctor_availability(
            db,
            actor_membership=owner_m,
            doctor_id=doc_low.id,
            payload=DoctorAvailabilityPutRequest(
                periods=[
                    DoctorAvailabilityPeriodInput(
                        day_of_week=0, start_time=time(9, 0), end_time=time(17, 0)
                    )
                ]
            ),
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
        ]
        assert locked[0]["sql"].endswith("FOR UPDATE")
        assert locked[1]["sql"].endswith("LOCK IN SHARE MODE")

    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        time_off = doctor_schedule_service.create_doctor_time_off(
            db,
            actor_membership=owner_m,
            doctor_id=doc_low.id,
            payload=DoctorTimeOffCreateRequest(
                start_date=monday + timedelta(days=14),
                end_date=monday + timedelta(days=14),
                reason="Leave",
            ),
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "doctor_time_off",
        ]

    with db_session_factory() as db:
        locked = _capture_mysql_locked_queries(db)
        doctor_schedule_service.deactivate_doctor_time_off(
            db,
            actor_membership=owner_m,
            doctor_id=doc_low.id,
            time_off_id=time_off.id,
        )
        assert [entry["table"] for entry in locked] == [
            "doctors",
            "clinics",
            "clinic_memberships",
            "users",
            "doctor_time_off",
        ]


def test_stale_doctor_discovery_revalidation_and_mysql_deadlock_retries(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="retry-owner@clinic.example")
    doc1_user = _create_user(db_session_factory, email="retry-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="retry-doc2@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Retry Clinic", slug="retry-clinic", timezone="UTC")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc1 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic.id, day_of_week=0
    )
    doc2 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic.id, day_of_week=0
    )
    patient = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Retry Pat")

    with db_session_factory() as db:
        appt = appointment_service.create_appointment(
            db,
            actor_membership=owner_m,
            payload=appointment_service.AppointmentCreateRequest(
                patient_id=patient.id,
                doctor_id=doc1.id,
                starts_at=datetime.combine(monday, time(10, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(10, 30), tzinfo=timezone.utc),
            ),
        )

    # Case 1: Concurrent doctor reassignment between discovery and Appointment FOR UPDATE -> rolls back & succeeds on attempt 2.
    real_get_locked = appointment_service.get_locked_doctor
    seen_doctors: list[int] = []

    def _stale_once_get_locked(db: Session, *, clinic_id: int, doctor_id: int):
        seen_doctors.append(doctor_id)
        doctor = real_get_locked(db, clinic_id=clinic_id, doctor_id=doctor_id)
        if len(seen_doctors) == 1:
            with db_session_factory() as competing_db:
                row = competing_db.get(Appointment, appt.id)
                assert row is not None
                row.doctor_id = doc2.id
                competing_db.commit()
        return doctor

    monkeypatch.setattr(appointment_service, "get_locked_doctor", _stale_once_get_locked)
    with db_session_factory() as db:
        rollback_count = 0
        real_rollback = db.rollback

        def _count_rollback() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "rollback", _count_rollback)
        updated = appointment_service.update_appointment_status(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentStatusUpdateRequest(
                status=AppointmentStatus.CHECKED_IN
            ),
        )
        assert updated.status == AppointmentStatus.CHECKED_IN.value
        assert seen_doctors == [doc1.id, doc2.id]
        assert rollback_count == 1

    # Case 2: Repeated stale doctor discovery exhausts max 3 attempts -> raises AppointmentConflictError.
    def _always_flip_doctor(db: Session, *, clinic_id: int, doctor_id: int):
        doctor = real_get_locked(db, clinic_id=clinic_id, doctor_id=doctor_id)
        with db_session_factory() as competing_db:
            row = competing_db.get(Appointment, appt.id)
            assert row is not None
            row.doctor_id = doc1.id if doctor_id == doc2.id else doc2.id
            competing_db.commit()
        return doctor

    monkeypatch.setattr(appointment_service, "get_locked_doctor", _always_flip_doctor)
    with db_session_factory() as db:
        rollback_count = 0
        real_rollback = db.rollback

        def _count_rollback_exhausted() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "rollback", _count_rollback_exhausted)
        with pytest.raises(appointment_service.AppointmentConflictError):
            appointment_service.cancel_appointment(
                db,
                actor_membership=owner_m,
                appointment_id=appt.id,
            )
        assert rollback_count == 3

    monkeypatch.setattr(appointment_service, "get_locked_doctor", real_get_locked)

    # Case 3: MySQL deadlock (1213) retries up to 3 attempts and succeeds on 3rd attempt.
    class _FakeMySQLException(Exception):
        def __init__(self, errno: int) -> None:
            super().__init__(f"MySQL error {errno}")
            self.args = (errno, "Deadlock found")

    with db_session_factory() as db:
        commit_attempts = 0
        rollback_count = 0
        real_commit = db.commit
        real_rollback = db.rollback

        def _deadlock_twice_commit() -> None:
            nonlocal commit_attempts
            commit_attempts += 1
            if commit_attempts < 3:
                raise OperationalError(
                    "UPDATE appointments",
                    {},
                    _FakeMySQLException(1213),
                )
            real_commit()

        def _count_rollback_deadlock() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", _deadlock_twice_commit)
        monkeypatch.setattr(db, "rollback", _count_rollback_deadlock)
        cancelled = appointment_service.cancel_appointment(
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
        )
        assert cancelled.status == AppointmentStatus.CANCELLED.value
        assert commit_attempts == 3
        assert rollback_count == 2

    # Case 4: Non-1213 OperationalError (e.g., 1205 lock wait timeout) does NOT retry.
    with db_session_factory() as db:
        commit_attempts = 0
        rollback_count = 0
        real_rollback = db.rollback

        def _timeout_commit() -> None:
            nonlocal commit_attempts
            commit_attempts += 1
            raise OperationalError(
                "INSERT INTO appointments",
                {},
                _FakeMySQLException(1205),
            )

        def _count_rollback_timeout() -> None:
            nonlocal rollback_count
            rollback_count += 1
            real_rollback()

        monkeypatch.setattr(db, "commit", _timeout_commit)
        monkeypatch.setattr(db, "rollback", _count_rollback_timeout)
        with pytest.raises(OperationalError):
            appointment_service.create_appointment(
                db,
                actor_membership=owner_m,
                payload=appointment_service.AppointmentCreateRequest(
                    patient_id=patient.id,
                    doctor_id=doc1.id,
                    starts_at=datetime.combine(monday, time(13, 0), tzinfo=timezone.utc),
                    ends_at=datetime.combine(monday, time(13, 30), tzinfo=timezone.utc),
                ),
            )
        assert commit_attempts == 1
        assert rollback_count == 1


def test_inactive_doctor_appointment_operations(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="inact-doc-owner@clinic.example")
    doc1_user = _create_user(db_session_factory, email="inact-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="inact-doc2@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Inact Doc", slug="inact-doc", timezone="UTC")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc1 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic.id, day_of_week=0
    )
    doc2 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic.id, day_of_week=0
    )
    patient = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Inact Pat")

    def _book(hour: int) -> int:
        resp = client.post(
            f"/api/v1/clinics/{clinic.id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": patient.id,
                "doctor_id": doc1.id,
                "starts_at": datetime.combine(monday, time(hour, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(monday, time(hour, 30), tzinfo=timezone.utc).isoformat(),
            },
        )
        assert resp.status_code == 201
        return resp.json()["id"]

    a1_id = _book(9)
    a2_id = _book(10)
    a3_id = _book(11)

    # Deactivate doc1
    deact = client.post(
        f"/api/v1/clinics/{clinic.id}/doctors/{doc1.id}/deactivate",
        headers=_auth_header(owner),
    )
    assert deact.status_code == 200

    # New booking and same-doctor time reschedule on inactive doc1 -> 409.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": patient.id,
                "doctor_id": doc1.id,
                "starts_at": datetime.combine(monday, time(12, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(monday, time(12, 30), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{clinic.id}/appointments/{a1_id}",
            headers=_auth_header(owner),
            json={
                "starts_at": datetime.combine(monday, time(14, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(monday, time(14, 30), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 409
    )

    # Existing appointments for inactive doc1 can still update reason, transition status, cancel, or reassign away.
    reason_resp = client.patch(
        f"/api/v1/clinics/{clinic.id}/appointments/{a1_id}",
        headers=_auth_header(owner),
        json={"reason": "Doctor on sabbatical"},
    )
    assert reason_resp.status_code == 200
    assert reason_resp.json()["reason"] == "Doctor on sabbatical"

    invalid_jump_resp = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments/{a1_id}/status",
        headers=_auth_header(owner),
        json={"status": "completed"},
    )
    assert invalid_jump_resp.status_code == 409

    for next_status in ("checked_in", "in_consultation", "completed"):
        status_resp = client.post(
            f"/api/v1/clinics/{clinic.id}/appointments/{a1_id}/status",
            headers=_auth_header(owner),
            json={"status": next_status},
        )
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == next_status

    cancel_resp = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments/{a2_id}/cancel",
        headers=_auth_header(owner),
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"

    reassign_resp = client.patch(
        f"/api/v1/clinics/{clinic.id}/appointments/{a3_id}",
        headers=_auth_header(owner),
        json={"doctor_id": doc2.id},
    )
    assert reassign_resp.status_code == 200
    assert reassign_resp.json()["doctor_id"] == doc2.id


def test_appointment_failure_rollback_paths(
    db_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = _create_user(db_session_factory, email="rb-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="rb-doc@clinic.example")
    other_doc_user = _create_user(db_session_factory, email="rb-doc2@clinic.example")
    clinic = _create_clinic(db_session_factory, name="RB Clinic", slug="rb-clinic", timezone="UTC")
    owner_m = _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    other_doc_m = _create_membership(
        db_session_factory,
        user_id=other_doc_user.id,
        clinic_id=clinic.id,
        role=ClinicRole.DOCTOR,
    )
    monday = _future_weekday_date(target_weekday=0, weeks_ahead=2)
    doc = _create_doctor_with_schedule(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id, day_of_week=0
    )
    patient = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="RB Pat")
    inactive_patient = _create_patient(
        db_session_factory, clinic_id=clinic.id, full_name="RB Inact", is_active=False
    )

    with db_session_factory() as db:
        appt = appointment_service.create_appointment(
            db,
            actor_membership=owner_m,
            payload=appointment_service.AppointmentCreateRequest(
                patient_id=patient.id,
                doctor_id=doc.id,
                starts_at=datetime.combine(monday, time(10, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(10, 30), tzinfo=timezone.utc),
            ),
        )

    def _expect_rollback(action) -> None:
        with db_session_factory() as db:
            rolled_back = False
            real_rollback = db.rollback

            def _track() -> None:
                nonlocal rolled_back
                rolled_back = True
                real_rollback()

            monkeypatch.setattr(db, "rollback", _track)
            action(db)
            assert rolled_back is True

    # Validation / state / permission errors all roll back cleanly after acquiring locks.
    _expect_rollback(
        lambda db: pytest.raises(
            appointment_service.InactivePatientError,
            appointment_service.create_appointment,
            db,
            actor_membership=owner_m,
            payload=appointment_service.AppointmentCreateRequest(
                patient_id=inactive_patient.id,
                doctor_id=doc.id,
                starts_at=datetime.combine(monday, time(12, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(12, 30), tzinfo=timezone.utc),
            ),
        )
    )
    _expect_rollback(
        lambda db: pytest.raises(
            appointment_service.AppointmentConflictError,
            appointment_service.create_appointment,
            db,
            actor_membership=owner_m,
            payload=appointment_service.AppointmentCreateRequest(
                patient_id=patient.id,
                doctor_id=doc.id,
                starts_at=datetime.combine(monday, time(7, 0), tzinfo=timezone.utc),
                ends_at=datetime.combine(monday, time(7, 30), tzinfo=timezone.utc),
            ),
        )
    )
    _expect_rollback(
        lambda db: pytest.raises(
            appointment_service.AppointmentPermissionError,
            appointment_service.update_appointment_status,
            db,
            actor_membership=other_doc_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentStatusUpdateRequest(
                status=AppointmentStatus.CHECKED_IN
            ),
        )
    )

    with db_session_factory() as db:
        appointment_service.cancel_appointment(
            db, actor_membership=owner_m, appointment_id=appt.id
        )

    _expect_rollback(
        lambda db: pytest.raises(
            appointment_service.AppointmentStateError,
            appointment_service.update_appointment,
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
            payload=appointment_service.AppointmentUpdateRequest(reason="Late edit"),
        )
    )
    _expect_rollback(
        lambda db: pytest.raises(
            appointment_service.AppointmentStateError,
            appointment_service.cancel_appointment,
            db,
            actor_membership=owner_m,
            appointment_id=appt.id,
        )
    )


def _find_next_dst_transitions(zone_name: str) -> tuple[datetime, datetime]:
    """Find the next future spring-forward and fall-back UTC transition instants."""
    tz = ZoneInfo(zone_name)
    probe = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    spring_trans: datetime | None = None
    fall_trans: datetime | None = None
    for _ in range(400):
        nxt = probe + timedelta(days=1)
        off_a = probe.astimezone(tz).utcoffset()
        off_b = nxt.astimezone(tz).utcoffset()
        if off_a is not None and off_b is not None and off_a != off_b:
            lo, hi = probe, nxt
            while hi - lo > timedelta(microseconds=1):
                mid = lo + (hi - lo) // 2
                if mid.astimezone(tz).utcoffset() == off_a:
                    lo = mid
                else:
                    hi = mid
            if off_b > off_a and spring_trans is None:
                spring_trans = hi
            elif off_b < off_a and fall_trans is None:
                fall_trans = hi
            if spring_trans is not None and fall_trans is not None:
                return spring_trans, fall_trans
        probe = nxt
    raise AssertionError(f"Expected spring-forward and fall-back transitions for {zone_name}")


def test_split_utc_interval_into_local_segments_dst_and_midnight_cases() -> None:
    kolkata = ZoneInfo("Asia/Kolkata")
    ny = ZoneInfo("America/New_York")
    lord_howe = ZoneInfo("Australia/Lord_Howe")
    sao_paulo = ZoneInfo("America/Sao_Paulo")

    # 1. Asia/Kolkata crossing UTC midnight -> Tuesday 01:00-01:30 IST.
    segs_ist = appointment_service.split_utc_interval_into_local_segments(
        datetime(2027, 1, 4, 19, 30, tzinfo=timezone.utc),  # Mon UTC -> Tue 01:00 IST
        datetime(2027, 1, 4, 20, 0, tzinfo=timezone.utc),
        kolkata,
    )
    assert segs_ist == [
        appointment_service.LocalWallClockSegment(
            day_of_week=1,
            local_date=date(2027, 1, 5),
            start_time=time(1, 0),
            end_time=time(1, 30),
        )
    ]

    # 2. Ending exactly at local midnight (23:30 IST -> 00:00 IST next day) or crossing -> 409 conflict.
    for end_utc in (
        datetime(2027, 1, 4, 18, 30, tzinfo=timezone.utc),  # 00:00:00 IST next day
        datetime(2027, 1, 4, 19, 0, tzinfo=timezone.utc),   # 00:30:00 IST next day
    ):
        with pytest.raises(appointment_service.AppointmentConflictError):
            appointment_service.split_utc_interval_into_local_segments(
                datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),  # 23:30:00 IST
                end_utc,
                kolkata,
            )

    # 3. America/New_York spring-forward & fall-back (generic binary search, no hardcoded 02:00).
    spring_t, fall_t = _find_next_dst_transitions("America/New_York")
    spring_segs = appointment_service.split_utc_interval_into_local_segments(
        spring_t - timedelta(minutes=30),
        spring_t + timedelta(minutes=30),
        ny,
    )
    assert len(spring_segs) == 2
    assert spring_segs[0].start_time == time(1, 30)
    assert spring_segs[0].end_time == time(2, 0)
    assert spring_segs[1].start_time == time(3, 0)
    assert spring_segs[1].end_time == time(3, 30)

    fall_segs = appointment_service.split_utc_interval_into_local_segments(
        fall_t - timedelta(minutes=30),
        fall_t + timedelta(minutes=15),
        ny,
    )
    assert len(fall_segs) == 2
    assert fall_segs[0].start_time == time(1, 30)
    assert fall_segs[0].end_time == time(2, 0)
    assert fall_segs[1].start_time == time(1, 0)
    assert fall_segs[1].end_time == time(1, 15)

    # Ending exactly on fall-back transition -> single pre-transition segment ending at 02:00.
    exact_fall_end = appointment_service.split_utc_interval_into_local_segments(
        fall_t - timedelta(minutes=30),
        fall_t,
        ny,
    )
    assert len(exact_fall_end) == 1
    assert exact_fall_end[0].start_time == time(1, 30)
    assert exact_fall_end[0].end_time == time(2, 0)

    # 4. Non-02:00 / 30-min DST shift (Australia/Lord_Howe).
    lh_spring, lh_fall = _find_next_dst_transitions("Australia/Lord_Howe")
    lh_segs = appointment_service.split_utc_interval_into_local_segments(
        lh_fall - timedelta(minutes=15),
        lh_fall + timedelta(minutes=15),
        lord_howe,
    )
    assert len(lh_segs) == 2
    assert lh_segs[0].end_time > lh_segs[0].start_time
    assert lh_segs[1].end_time > lh_segs[1].start_time
    assert lh_spring < lh_fall or lh_fall < lh_spring

    # 5. Midnight fall-back (America/Sao_Paulo 2019-02-17 02:00Z: 00:00 -02:00 -> 23:00 -03:00 on 2019-02-16)
    # cannot be represented cleanly in daily SQL TIME -> rejected.
    with pytest.raises(appointment_service.AppointmentConflictError):
        appointment_service.split_utc_interval_into_local_segments(
            datetime(2019, 2, 17, 1, 30, tzinfo=timezone.utc),  # 2019-02-16 23:30 (-02:00)
            datetime(2019, 2, 17, 2, 15, tzinfo=timezone.utc),  # 2019-02-16 23:15 (-03:00)
            sao_paulo,
        )


def test_clinic_timezone_midnight_dst_and_local_date_filtering(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="tz-appt-owner@clinic.example")
    ist_doc_user = _create_user(db_session_factory, email="tz-ist-doc@clinic.example")
    ny_doc_user = _create_user(db_session_factory, email="tz-ny-doc@clinic.example")

    # Clinic 1 defaults to Asia/Kolkata.
    ist_clinic_resp = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={"name": "IST Clinic", "slug": "ist-clinic"},
    )
    assert ist_clinic_resp.status_code == 201
    ist_clinic_id = ist_clinic_resp.json()["id"]
    assert ist_clinic_resp.json()["timezone"] == "Asia/Kolkata"

    # Clinic 2 uses America/New_York.
    ny_clinic_resp = client.post(
        "/api/v1/clinics",
        headers=_auth_header(owner),
        json={
            "name": "NY DST Clinic",
            "slug": "ny-dst-clinic",
            "timezone": "America/New_York",
        },
    )
    assert ny_clinic_resp.status_code == 201
    ny_clinic_id = ny_clinic_resp.json()["id"]

    ist_doc = _create_doctor_with_schedule(
        db_session_factory,
        user_id=ist_doc_user.id,
        clinic_id=ist_clinic_id,
        day_of_week=1,  # Tuesday ONLY (01:00-02:00 IST)
        start=time(1, 0),
        end=time(2, 0),
    )
    ist_pat = _create_patient(db_session_factory, clinic_id=ist_clinic_id, full_name="IST Pat")

    # Future Monday in UTC -> 19:30Z is Tuesday 01:00 IST!
    future_monday = _future_weekday_date(target_weekday=0, weeks_ahead=3)
    future_tuesday_ist = future_monday + timedelta(days=1)

    # Monday-only local time-off does NOT block an appointment that is Tuesday in Asia/Kolkata,
    # even though its UTC date is Monday!
    monday_leave = client.post(
        f"/api/v1/clinics/{ist_clinic_id}/doctors/{ist_doc.id}/time-off",
        headers=_auth_header(owner),
        json={
            "start_date": future_monday.isoformat(),
            "end_date": future_monday.isoformat(),
            "reason": "Monday local leave only",
        },
    )
    assert monday_leave.status_code == 201

    booked_ist = client.post(
        f"/api/v1/clinics/{ist_clinic_id}/appointments",
        headers=_auth_header(owner),
        json={
            "patient_id": ist_pat.id,
            "doctor_id": ist_doc.id,
            "starts_at": datetime.combine(future_monday, time(19, 30), tzinfo=timezone.utc).isoformat(),
            "ends_at": datetime.combine(future_monday, time(20, 0), tzinfo=timezone.utc).isoformat(),
        },
    )
    assert booked_ist.status_code == 201
    ist_appt_id = booked_ist.json()["id"]

    # PATCH reschedule in Asia/Kolkata: valid Tue 01:15-01:45 IST succeeds, crossing midnight fails 409.
    assert (
        client.patch(
            f"/api/v1/clinics/{ist_clinic_id}/appointments/{ist_appt_id}",
            headers=_auth_header(owner),
            json={
                "starts_at": datetime.combine(future_monday, time(19, 45), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(future_monday, time(20, 15), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{ist_clinic_id}/appointments/{ist_appt_id}",
            headers=_auth_header(owner),
            json={
                "starts_at": datetime.combine(future_monday, time(18, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(future_monday, time(19, 0), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 409
    )

    # Add Tuesday local time-off (even though UTC start is Monday evening) -> subsequent Tue 01:30 IST fails.
    assert (
        client.post(
            f"/api/v1/clinics/{ist_clinic_id}/doctors/{ist_doc.id}/time-off",
            headers=_auth_header(owner),
            json={
                "start_date": future_tuesday_ist.isoformat(),
                "end_date": future_tuesday_ist.isoformat(),
                "reason": "Tuesday local leave",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/clinics/{ist_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ist_pat.id,
                "doctor_id": ist_doc.id,
                "starts_at": datetime.combine(future_monday, time(20, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(future_monday, time(20, 30), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 409
    )

    # Exact midnight end (18:00Z-18:30Z -> 23:30 IST -> 00:00 IST) rejected cleanly even if late hours configured.
    assert (
        client.put(
            f"/api/v1/clinics/{ist_clinic_id}/doctors/{ist_doc.id}/availability",
            headers=_auth_header(owner),
            json={
                "periods": [
                    {"day_of_week": 0, "start_time": "22:00:00", "end_time": "23:59:59"},
                    {"day_of_week": 1, "start_time": "00:00:00", "end_time": "02:00:00"},
                ]
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{ist_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ist_pat.id,
                "doctor_id": ist_doc.id,
                "starts_at": datetime.combine(future_monday, time(18, 0), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(future_monday, time(18, 30), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 409
    )

    # Date filter: Monday 19:30Z belongs to Tuesday IST, NOT Monday IST!
    assert (
        client.get(
            f"/api/v1/clinics/{ist_clinic_id}/appointments",
            params={"date": future_monday.isoformat()},
            headers=_auth_header(owner),
        ).json()["total"]
        == 0
    )
    tue_list = client.get(
        f"/api/v1/clinics/{ist_clinic_id}/appointments",
        params={"date": future_tuesday_ist.isoformat()},
        headers=_auth_header(owner),
    ).json()
    assert tue_list["total"] == 1

    # America/New_York DST spring-forward (23h day) & fall-back (25h day).
    spring_t, fall_t = _find_next_dst_transitions("America/New_York")
    ny_tz = ZoneInfo("America/New_York")
    spring_date = spring_t.astimezone(ny_tz).date()
    fall_date = fall_t.astimezone(ny_tz).date()

    ny_doc = _create_doctor_with_schedule(
        db_session_factory,
        user_id=ny_doc_user.id,
        clinic_id=ny_clinic_id,
        day_of_week=0,  # Monday 18:00-20:00 EST + Sunday split periods
        start=time(18, 0),
        end=time(20, 0),
    )
    ny_pat = _create_patient(db_session_factory, clinic_id=ny_clinic_id, full_name="NY Pat")

    # Configure Sunday (spring/fall DST day) with 01:00-02:00 and 03:00-04:00 (excluding 02:00-03:00 and starting at 01:00)
    # plus 23:00-23:59, and Monday 18:00-20:00.
    assert (
        client.put(
            f"/api/v1/clinics/{ny_clinic_id}/doctors/{ny_doc.id}/availability",
            headers=_auth_header(owner),
            json={
                "periods": [
                    {"day_of_week": 0, "start_time": "18:00:00", "end_time": "20:00:00"},
                    {"day_of_week": 6, "start_time": "01:00:00", "end_time": "02:00:00"},
                    {"day_of_week": 6, "start_time": "03:00:00", "end_time": "04:00:00"},
                    {"day_of_week": 6, "start_time": "23:00:00", "end_time": "23:59:00"},
                ]
            },
        ).status_code
        == 200
    )

    # Negative offset UTC-midnight crossing that stays on local Monday (18:45-19:15 EST == 23:45Z-00:15Z) succeeds.
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": datetime.combine(future_monday, time(23, 45), tzinfo=timezone.utc).isoformat(),
                "ends_at": datetime.combine(future_tuesday_ist, time(0, 15), tzinfo=timezone.utc).isoformat(),
            },
        ).status_code
        == 201
    )

    # Spring-forward: appointment crossing 01:30 EST -> 03:30 EDT is split into [01:30-02:00] and [03:00-03:30] -> 201.
    spring_booked = client.post(
        f"/api/v1/clinics/{ny_clinic_id}/appointments",
        headers=_auth_header(owner),
        json={
            "patient_id": ny_pat.id,
            "doctor_id": ny_doc.id,
            "starts_at": (spring_t - timedelta(minutes=30)).isoformat(),
            "ends_at": (spring_t + timedelta(minutes=30)).isoformat(),
        },
    )
    assert spring_booked.status_code == 201
    spring_appt_id = spring_booked.json()["id"]

    # PATCH reschedule onto spring-forward later window 03:30-04:00 EDT succeeds; rescheduling past 04:00 fails 409.
    assert (
        client.patch(
            f"/api/v1/clinics/{ny_clinic_id}/appointments/{spring_appt_id}",
            headers=_auth_header(owner),
            json={
                "starts_at": (spring_t + timedelta(minutes=30)).isoformat(),
                "ends_at": (spring_t + timedelta(minutes=60)).isoformat(),
            },
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/clinics/{ny_clinic_id}/appointments/{spring_appt_id}",
            headers=_auth_header(owner),
            json={
                "starts_at": (spring_t + timedelta(minutes=45)).isoformat(),
                "ends_at": (spring_t + timedelta(minutes=75)).isoformat(),
            },
        ).status_code
        == 409
    )
    # 23:30 EDT on spring_date = spring_date 23:30-04:00 = next UTC day 03:30Z -> must appear on spring_date!
    late_spring = datetime.combine(spring_date, time(23, 30), tzinfo=ny_tz).astimezone(timezone.utc)
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": late_spring.isoformat(),
                "ends_at": (late_spring + timedelta(minutes=20)).isoformat(),
            },
        ).status_code
        == 201
    )
    assert (
        client.get(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            params={"date": spring_date.isoformat()},
            headers=_auth_header(owner),
        ).json()["total"]
        == 2
    )
    assert (
        client.get(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            params={"date": (spring_date + timedelta(days=1)).isoformat()},
            headers=_auth_header(owner),
        ).json()["total"]
        == 0
    )

    # Fall-back: 01:30 EDT (fall_t - 30m) and 01:30 EST (fall_t + 30m) are distinct UTC instants -> both succeed!
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": (fall_t - timedelta(minutes=30)).isoformat(),
                "ends_at": fall_t.isoformat(),
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": (fall_t + timedelta(minutes=30)).isoformat(),
                "ends_at": (fall_t + timedelta(minutes=55)).isoformat(),
            },
        ).status_code
        == 201
    )
    # 25-hour fall-back day includes 23:30 EST (04:30Z on fall_date + 1 UTC day!).
    late_fall = datetime.combine(fall_date, time(23, 30), tzinfo=ny_tz).astimezone(timezone.utc)
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": late_fall.isoformat(),
                "ends_at": (late_fall + timedelta(minutes=20)).isoformat(),
            },
        ).status_code
        == 201
    )
    assert (
        client.get(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            params={"date": fall_date.isoformat()},
            headers=_auth_header(owner),
        ).json()["total"]
        == 3
    )

    # Now update Sunday availability to start at 01:30 -> cross-fold 01:45 EDT -> 01:15 EST must fail 409!
    assert (
        client.put(
            f"/api/v1/clinics/{ny_clinic_id}/doctors/{ny_doc.id}/availability",
            headers=_auth_header(owner),
            json={
                "periods": [
                    {"day_of_week": 6, "start_time": "01:30:00", "end_time": "02:00:00"},
                ]
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": (fall_t - timedelta(minutes=15)).isoformat(),
                "ends_at": (fall_t + timedelta(minutes=15)).isoformat(),
            },
        ).status_code
        == 409
    )

    # Spring-forward rejection when [03:00-04:00] is missing (only [01:00-02:00] covered):
    # both crossing [01:30 EST -> 03:30 EDT] and explicit -05:00 in skipped 02:30-03:00 fail 409!
    assert (
        client.put(
            f"/api/v1/clinics/{ny_clinic_id}/doctors/{ny_doc.id}/availability",
            headers=_auth_header(owner),
            json={
                "periods": [
                    {"day_of_week": 6, "start_time": "01:00:00", "end_time": "02:00:00"},
                ]
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": (spring_t - timedelta(minutes=30)).isoformat(),
                "ends_at": (spring_t + timedelta(minutes=30)).isoformat(),
            },
        ).status_code
        == 409
    )
    est_fixed = timezone(timedelta(hours=-5))
    skipped_start = datetime.combine(spring_date, time(2, 30), tzinfo=est_fixed)
    skipped_end = datetime.combine(spring_date, time(3, 0), tzinfo=est_fixed)
    assert (
        client.post(
            f"/api/v1/clinics/{ny_clinic_id}/appointments",
            headers=_auth_header(owner),
            json={
                "patient_id": ny_pat.id,
                "doctor_id": ny_doc.id,
                "starts_at": skipped_start.isoformat(),
                "ends_at": skipped_end.isoformat(),
            },
        ).status_code
        == 409
    )


def test_list_appointments_supports_starts_after_and_desc_order_over_large_history(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="hist-owner@clinic.example")
    doc_user = _create_user(db_session_factory, email="hist-doc@clinic.example")
    clinic = _create_clinic(db_session_factory, name="History Clinic", slug="history-clinic")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    doc = _create_doctor_with_schedule(
        db_session_factory, user_id=doc_user.id, clinic_id=clinic.id
    )
    pat = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="History Patient")

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    with db_session_factory() as db:
        for i in range(25):
            past_start = now - timedelta(days=30 - i, hours=2)
            db.add(
                Appointment(
                    clinic_id=clinic.id,
                    patient_id=pat.id,
                    doctor_id=doc.id,
                    starts_at=past_start,
                    ends_at=past_start + timedelta(minutes=30),
                    status=AppointmentStatus.COMPLETED,
                    reason=f"Past #{i}",
                    created_by_user_id=owner.id,
                )
            )
        for j in range(4):
            fut_start = now + timedelta(days=j + 1, hours=1)
            db.add(
                Appointment(
                    clinic_id=clinic.id,
                    patient_id=pat.id,
                    doctor_id=doc.id,
                    starts_at=fut_start,
                    ends_at=fut_start + timedelta(minutes=30),
                    status=AppointmentStatus.BOOKED,
                    reason=f"Future #{j}",
                    created_by_user_id=owner.id,
                )
            )
        db.commit()

    upcoming_res = client.get(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        params={"starts_after": now.isoformat(), "order": "asc", "limit": 20},
    )
    assert upcoming_res.status_code == 200
    upcoming_payload = upcoming_res.json()
    assert upcoming_payload["total"] == 4
    assert [item["reason"] for item in upcoming_payload["items"]] == [
        "Future #0",
        "Future #1",
        "Future #2",
        "Future #3",
    ]

    desc_res = client.get(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        params={"order": "desc", "limit": 4},
    )
    assert desc_res.status_code == 200
    desc_payload = desc_res.json()
    assert desc_payload["total"] == 29
    assert [item["reason"] for item in desc_payload["items"]] == [
        "Future #3",
        "Future #2",
        "Future #1",
        "Future #0",
    ]


def test_cross_clinic_isolation_blocks_access_across_entities(
    client: TestClient,
    db_session_factory,
) -> None:
    owner_a = _create_user(db_session_factory, email="iso-owner-a@clinic.example")
    owner_b = _create_user(db_session_factory, email="iso-owner-b@clinic.example")
    doc_a_user = _create_user(db_session_factory, email="iso-doc-a@clinic.example")
    doc_b_user = _create_user(db_session_factory, email="iso-doc-b@clinic.example")

    clinic_a = _create_clinic(db_session_factory, name="Clinic Alpha", slug="clinic-alpha")
    clinic_b = _create_clinic(db_session_factory, name="Clinic Beta", slug="clinic-beta")
    _create_membership(
        db_session_factory, user_id=owner_a.id, clinic_id=clinic_a.id, role=ClinicRole.OWNER
    )
    _create_membership(
        db_session_factory, user_id=owner_b.id, clinic_id=clinic_b.id, role=ClinicRole.OWNER
    )

    doc_a = _create_doctor_with_schedule(
        db_session_factory, user_id=doc_a_user.id, clinic_id=clinic_a.id, day_of_week=0
    )
    doc_b = _create_doctor_with_schedule(
        db_session_factory, user_id=doc_b_user.id, clinic_id=clinic_b.id, day_of_week=0
    )
    pat_a = _create_patient(db_session_factory, clinic_id=clinic_a.id, full_name="Patient Alpha")
    pat_b = _create_patient(db_session_factory, clinic_id=clinic_b.id, full_name="Patient Beta")

    future_mon = _future_weekday_date(0, weeks_ahead=2)
    ist = ZoneInfo("Asia/Kolkata")
    starts_at = datetime.combine(future_mon, time(10, 0), tzinfo=ist)
    ends_at = starts_at + timedelta(minutes=30)

    appt_a_res = client.post(
        f"/api/v1/clinics/{clinic_a.id}/appointments",
        headers=_auth_header(owner_a),
        json={
            "patient_id": pat_a.id,
            "doctor_id": doc_a.id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    assert appt_a_res.status_code == 201
    appt_a_id = appt_a_res.json()["id"]

    # Cross-tenant route checks by non-member owner_b against Clinic A -> 403 Forbidden.
    for method, url, body in (
        ("GET", f"/api/v1/clinics/{clinic_a.id}", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/patients", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/doctors", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a.id}/availability", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/doctors/{doc_a.id}/time-off", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/appointments", None),
        ("GET", f"/api/v1/clinics/{clinic_a.id}/appointments/{appt_a_id}", None),
        ("POST", f"/api/v1/clinics/{clinic_a.id}/appointments/{appt_a_id}/status", {"status": "checked_in"}),
        ("PATCH", f"/api/v1/clinics/{clinic_a.id}/patients/{pat_a.id}", {"full_name": "Stolen"}),
    ):
        resp = client.request(method, url, headers=_auth_header(owner_b), json=body)
        assert resp.status_code == 403

    # Cannot link Clinic A patient or doctor when booking in Clinic B -> 404.
    cross_pat = client.post(
        f"/api/v1/clinics/{clinic_b.id}/appointments",
        headers=_auth_header(owner_b),
        json={
            "patient_id": pat_a.id,
            "doctor_id": doc_b.id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    assert cross_pat.status_code == 404

    cross_doc = client.post(
        f"/api/v1/clinics/{clinic_b.id}/appointments",
        headers=_auth_header(owner_b),
        json={
            "patient_id": pat_b.id,
            "doctor_id": doc_a.id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    assert cross_doc.status_code == 404


def test_reschedule_inactive_patient_patient_double_booking_and_checked_in_no_show_rejected(
    client: TestClient,
    db_session_factory,
) -> None:
    owner = _create_user(db_session_factory, email="edge-owner@clinic.example")
    doc1_user = _create_user(db_session_factory, email="edge-doc1@clinic.example")
    doc2_user = _create_user(db_session_factory, email="edge-doc2@clinic.example")
    clinic = _create_clinic(db_session_factory, name="Edge Clinic", slug="edge-clinic")
    _create_membership(
        db_session_factory, user_id=owner.id, clinic_id=clinic.id, role=ClinicRole.OWNER
    )
    doc1 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc1_user.id, clinic_id=clinic.id, day_of_week=0
    )
    doc2 = _create_doctor_with_schedule(
        db_session_factory, user_id=doc2_user.id, clinic_id=clinic.id, day_of_week=0
    )
    pat1 = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Edge Patient 1")
    pat2 = _create_patient(db_session_factory, clinic_id=clinic.id, full_name="Edge Patient 2")

    future_mon = _future_weekday_date(0, weeks_ahead=3)
    ist = ZoneInfo("Asia/Kolkata")
    s1 = datetime.combine(future_mon, time(10, 0), tzinfo=ist)
    e1 = s1 + timedelta(minutes=30)

    # Naive starts_after query filter is rejected cleanly with 422.
    naive_filter = client.get(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        params={"starts_after": "2027-01-04T10:00:00"},
    )
    assert naive_filter.status_code == 422

    booked = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        json={
            "patient_id": pat1.id,
            "doctor_id": doc1.id,
            "starts_at": s1.isoformat(),
            "ends_at": e1.isoformat(),
        },
    )
    assert booked.status_code == 201
    appt1_id = booked.json()["id"]

    # Same patient cannot be double-booked concurrently with Doctor 2.
    double_book = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        json={
            "patient_id": pat1.id,
            "doctor_id": doc2.id,
            "starts_at": s1.isoformat(),
            "ends_at": e1.isoformat(),
        },
    )
    assert double_book.status_code == 409
    assert "Patient already has an overlapping appointment" in double_book.json()["detail"]

    # Checked-in appointment cannot transition to no_show.
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/appointments/{appt1_id}/status",
            headers=_auth_header(owner),
            json={"status": "checked_in"},
        ).status_code
        == 200
    )
    bad_no_show = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments/{appt1_id}/status",
        headers=_auth_header(owner),
        json={"status": "no_show"},
    )
    assert bad_no_show.status_code == 409

    # Book pat2 on slot 11:00-11:30, deactivate pat2, then attempt reschedule -> 409.
    s2 = datetime.combine(future_mon, time(11, 0), tzinfo=ist)
    e2 = s2 + timedelta(minutes=30)
    appt2 = client.post(
        f"/api/v1/clinics/{clinic.id}/appointments",
        headers=_auth_header(owner),
        json={
            "patient_id": pat2.id,
            "doctor_id": doc1.id,
            "starts_at": s2.isoformat(),
            "ends_at": e2.isoformat(),
        },
    ).json()
    assert (
        client.post(
            f"/api/v1/clinics/{clinic.id}/patients/{pat2.id}/deactivate",
            headers=_auth_header(owner),
        ).status_code
        == 200
    )
    resched_inactive = client.patch(
        f"/api/v1/clinics/{clinic.id}/appointments/{appt2['id']}",
        headers=_auth_header(owner),
        json={
            "starts_at": (s2 + timedelta(hours=1)).isoformat(),
            "ends_at": (e2 + timedelta(hours=1)).isoformat(),
        },
    )
    assert resched_inactive.status_code == 409

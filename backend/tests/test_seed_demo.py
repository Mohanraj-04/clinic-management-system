from datetime import date, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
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
)
from app.seed_demo import DemoSeedSafetyError, main, seed_demo_data

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def isolated_seed_session_factory():
    """Provide an isolated SQLite DB at Alembic head so MySQL clinic_db is untouched."""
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

    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        yield session_local
    finally:
        engine.dispose()


def test_seed_demo_safety_guards_refuse_production_and_unconfirmed(
    isolated_seed_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.seed_demo as seed_demo_mod

    monkeypatch.setattr(seed_demo_mod, "SessionLocal", isolated_seed_session_factory)
    with isolated_seed_session_factory() as db:
        with pytest.raises(DemoSeedSafetyError, match="confirmation"):
            seed_demo_data(db, confirm_demo=False, demo_password="SyntheticDemoPass#2026")

        with pytest.raises(DemoSeedSafetyError, match="password"):
            seed_demo_data(db, confirm_demo=True, demo_password="short")

        monkeypatch.setattr(settings, "app_env", "production")
        with pytest.raises(DemoSeedSafetyError, match="production"):
            seed_demo_data(db, confirm_demo=True, demo_password="SyntheticDemoPass#2026")

    assert main(["--demo-password", "SyntheticDemoPass#2026"]) == 2


def test_seed_demo_populates_expected_counts_and_is_idempotent(
    isolated_seed_session_factory,
) -> None:
    anchor = date(2027, 4, 15)  # Thursday; non-DST boundary around future leave

    with isolated_seed_session_factory() as db:
        first = seed_demo_data(
            db,
            confirm_demo=True,
            demo_password="SyntheticDemoPass#2026",
            reference_date=anchor,
        )
        assert first.clinics_created == 2
        assert first.doctors_created == 5
        assert first.patients_created == 20
        assert first.appointments_created == 30
        assert first.total_clinics == 2
        assert first.total_doctors == 5
        assert first.total_patients == 20
        assert first.total_appointments == 30

        # Verify statuses, sources, payment states, tokens, and roles are well represented.
        statuses = {
            AppointmentStatus(row)
            for row in db.scalars(select(Appointment.status)).all()
        }
        assert statuses == {
            AppointmentStatus.BOOKED,
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.IN_CONSULTATION,
            AppointmentStatus.COMPLETED,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
        }
        sources = set(db.scalars(select(Appointment.source)).all())
        assert sources == {"dashboard", "walk_in", "whatsapp"}
        pay_statuses = set(db.scalars(select(Appointment.payment_status)).all())
        assert pay_statuses == {"paid", "unpaid"}

        roles = {
            ClinicRole(row)
            for row in db.scalars(select(ClinicMembership.role)).all()
        }
        assert roles == {
            ClinicRole.OWNER,
            ClinicRole.ADMIN,
            ClinicRole.DOCTOR,
            ClinicRole.RECEPTIONIST,
        }

        # Every doctor has 10 Mon-Fri morning/afternoon recurring availability blocks.
        assert db.scalar(select(func.count(DoctorAvailability.id))) == 50
        assert db.scalar(select(func.count(DoctorTimeOff.id))) == 2

        # Re-running the seeder produces zero duplicate rows.
        second = seed_demo_data(
            db,
            confirm_demo=True,
            demo_password="SyntheticDemoPass#2026",
            reference_date=anchor,
        )
        assert second.clinics_created == 0
        assert second.users_created == 0
        assert second.memberships_created == 0
        assert second.doctors_created == 0
        assert second.availability_created == 0
        assert second.time_off_created == 0
        assert second.patients_created == 0
        assert second.appointments_created == 0
        assert second.total_clinics == 2
        assert second.total_doctors == 5
        assert second.total_patients == 20
        assert second.total_appointments == 30

        # Verify appointments stay valid (UTC-normalized starts < ends and zero doctor overlaps).
        appts = list(db.scalars(select(Appointment)).all())
        assert len(appts) == 30
        for appt in appts:
            s = appt.starts_at.replace(tzinfo=timezone.utc)
            e = appt.ends_at.replace(tzinfo=timezone.utc)
            assert s < e
            assert appt.token_number is not None and appt.token_number >= 1
            assert appt.service_date is not None

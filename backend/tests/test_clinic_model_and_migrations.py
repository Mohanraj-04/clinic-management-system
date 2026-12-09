from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import UniqueConstraint, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Clinic

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _create_sqlite_session_via_alembic():
    engine = create_engine("sqlite:///:memory:")
    connection = engine.connect()
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["connection"] = connection
    command.upgrade(cfg, "head")
    return engine, connection, cfg


def test_clinic_model_registered_on_base_metadata() -> None:
    assert "clinics" in Base.metadata.tables
    table = Base.metadata.tables["clinics"]

    expected_columns = {
        "id",
        "name",
        "slug",
        "email",
        "phone",
        "address",
        "timezone",
        "default_country_code",
        "webhook_url",
        "webhook_secret_encrypted",
        "webhook_enabled",
        "webhook_last_status_code",
        "webhook_last_error",
        "webhook_last_attempted_at",
        "webhook_last_succeeded_at",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.c.keys()) == expected_columns

    assert table.c.id.primary_key is True
    assert table.c.name.nullable is False
    assert table.c.slug.nullable is False
    assert table.c.email.nullable is True
    assert table.c.phone.nullable is True
    assert table.c.address.nullable is True
    assert table.c.timezone.nullable is False
    assert table.c.timezone.server_default is not None
    assert "Asia/Kolkata" in str(table.c.timezone.server_default.arg)
    assert table.c.is_active.nullable is False
    assert table.c.is_active.server_default is not None
    assert str(table.c.is_active.server_default.arg) == "1"
    assert table.c.created_at.nullable is False
    assert table.c.updated_at.nullable is False

    unique_columns = [
        tuple(col.name for col in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert ("slug",) in unique_columns
    # No redundant separate index alongside the unique constraint on slug.
    assert len(table.indexes) == 0


def test_alembic_config_has_no_hardcoded_url_and_single_head() -> None:
    cfg = Config(str(ALEMBIC_INI))
    configured_url = cfg.get_main_option("sqlalchemy.url")
    assert configured_url in (None, "")

    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1


def test_alembic_upgrade_and_downgrade_on_sqlite() -> None:
    engine = create_engine("sqlite:///:memory:")
    cfg = Config(str(ALEMBIC_INI))

    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")

        inspector = inspect(connection)
        assert "clinics" in inspector.get_table_names()
        assert inspector.get_indexes("clinics") == []

        command.downgrade(cfg, "base")
        inspector = inspect(connection)
        assert "clinics" not in inspector.get_table_names()

    engine.dispose()


def test_clinic_defaults_and_unique_slug_behavior() -> None:
    engine, connection, _ = _create_sqlite_session_via_alembic()
    try:
        with Session(bind=connection) as session:
            clinic = Clinic(name="Sunrise Health Clinic", slug="sunrise-health")
            session.add(clinic)
            session.commit()
            session.refresh(clinic)

            assert clinic.id is not None
            assert clinic.timezone == "Asia/Kolkata"
            assert clinic.is_active is True
            assert clinic.email is None
            assert clinic.phone is None
            assert clinic.address is None
            assert isinstance(clinic.created_at, datetime)
            assert isinstance(clinic.updated_at, datetime)

            duplicate = Clinic(name="Duplicate Sunrise", slug="sunrise-health")
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        connection.close()
        engine.dispose()


def test_clinic_updated_at_changes_on_update() -> None:
    engine, connection, _ = _create_sqlite_session_via_alembic()
    try:
        older_time = datetime.now(timezone.utc) - timedelta(minutes=5)
        with Session(bind=connection) as session:
            clinic = Clinic(
                name="Downtown Clinic",
                slug="downtown-clinic",
                created_at=older_time,
                updated_at=older_time,
            )
            session.add(clinic)
            session.commit()
            session.refresh(clinic)

            initial_created_at = clinic.created_at
            initial_updated_at = clinic.updated_at

            clinic.name = "Downtown Medical Center"
            session.commit()
            session.refresh(clinic)

            assert clinic.created_at == initial_created_at
            assert clinic.updated_at > initial_updated_at
    finally:
        connection.close()
        engine.dispose()


def test_clinic_timezone_migration_backfills_existing_clinics_to_asia_kolkata() -> None:
    engine = create_engine("sqlite:///:memory:")
    cfg = Config(str(ALEMBIC_INI))

    with engine.connect() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "65b1b031a4c7")
        connection.execute(
            text(
                "INSERT INTO clinics (name, slug, is_active) "
                "VALUES ('Legacy Clinic', 'legacy-clinic', 1)"
            )
        )
        connection.commit()

        command.upgrade(cfg, "c9558a20b425")
        row = connection.execute(
            text("SELECT timezone FROM clinics WHERE slug = 'legacy-clinic'")
        ).fetchone()
        assert row is not None
        assert row[0] == "Asia/Kolkata"

        command.downgrade(cfg, "65b1b031a4c7")
        cols = {col["name"] for col in inspect(connection).get_columns("clinics")}
        assert "timezone" not in cols

    engine.dispose()

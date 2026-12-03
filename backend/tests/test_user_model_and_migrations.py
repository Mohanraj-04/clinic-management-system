from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import UniqueConstraint, create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Clinic, User

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _setup_sqlite_at_head():
    engine = create_engine("sqlite:///:memory:")
    connection = engine.connect()
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["connection"] = connection
    command.upgrade(cfg, "head")
    return engine, connection, cfg


def test_user_model_registered_on_base_metadata() -> None:
    assert "users" in Base.metadata.tables
    table = Base.metadata.tables["users"]

    expected_columns = {
        "id",
        "email",
        "hashed_password",
        "full_name",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.c.keys()) == expected_columns

    assert table.c.id.primary_key is True
    assert table.c.email.nullable is False
    assert table.c.hashed_password.nullable is False
    assert table.c.full_name.nullable is False
    assert table.c.is_active.nullable is False
    assert table.c.is_active.server_default is not None
    assert str(table.c.is_active.server_default.arg) == "1"
    assert table.c.created_at.nullable is False
    assert table.c.updated_at.nullable is False

    email_indexes = [
        idx
        for idx in table.indexes
        if [col.name for col in idx.columns] == ["email"]
    ]
    assert len(email_indexes) == 1
    assert email_indexes[0].name == "ix_users_email"
    assert email_indexes[0].unique is True

    unique_constraints = [
        tuple(col.name for col in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert ("email",) not in unique_constraints


def test_users_migration_revision_chain_and_single_head() -> None:
    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)

    heads = script.get_heads()
    assert len(heads) == 1

    revisions = [rev.revision for rev in script.walk_revisions(base="base", head=heads[0])]
    assert "2642eb2ce60a" in revisions

    users_revision = script.get_revision("2642eb2ce60a")
    assert users_revision is not None
    assert users_revision.down_revision == "cd325fac6036"


def test_users_migration_upgrade_and_downgrade_preserves_clinics_and_data() -> None:
    engine = create_engine("sqlite:///:memory:")
    cfg = Config(str(ALEMBIC_INI))

    with engine.connect() as connection:
        cfg.attributes["connection"] = connection

        # Upgrade to clinics revision and insert existing clinic data.
        command.upgrade(cfg, "cd325fac6036")
        with Session(bind=connection) as session:
            existing_clinic = Clinic(
                name="Northside Clinic",
                slug="northside-clinic",
                email="info@northside.example",
            )
            session.add(existing_clinic)
            session.commit()
            clinic_id = existing_clinic.id

        # Upgrade to users head and verify users table + unique index.
        command.upgrade(cfg, "head")
        inspector = inspect(connection)
        assert {"clinics", "users"}.issubset(set(inspector.get_table_names()))
        users_indexes = inspector.get_indexes("users")
        assert any(
            idx["name"] == "ix_users_email"
            and idx["column_names"] == ["email"]
            and bool(idx["unique"]) is True
            for idx in users_indexes
        )

        # Downgrade only the users migration and verify clinics table + data remain intact.
        command.downgrade(cfg, "cd325fac6036")
        inspector = inspect(connection)
        table_names = set(inspector.get_table_names())
        assert "users" not in table_names
        assert "clinics" in table_names

        with Session(bind=connection) as session:
            preserved = session.scalar(
                select(Clinic).where(Clinic.id == clinic_id)
            )
            assert preserved is not None
            assert preserved.name == "Northside Clinic"
            assert preserved.slug == "northside-clinic"
            assert preserved.email == "info@northside.example"

        # Verify full downgrade to base cleans up clinics as well.
        command.downgrade(cfg, "base")
        inspector = inspect(connection)
        assert "clinics" not in inspector.get_table_names()

    engine.dispose()


def test_user_defaults_and_unique_email_enforcement() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user = User(
                email="alice@clinic.example",
                hashed_password="placeholder_hash_value",
                full_name="Alice Patel",
            )
            session.add(user)
            session.commit()
            session.refresh(user)

            assert user.id is not None
            assert user.is_active is True
            assert isinstance(user.created_at, datetime)
            assert isinstance(user.updated_at, datetime)

            duplicate = User(
                email="alice@clinic.example",
                hashed_password="another_hash_value",
                full_name="Alice Duplicate",
            )
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        connection.close()
        engine.dispose()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"hashed_password": "hash", "full_name": "Missing Email"},
        {"email": "no-pass@clinic.example", "full_name": "Missing Password"},
        {"email": "no-name@clinic.example", "hashed_password": "hash"},
    ],
)
def test_user_required_fields_cannot_be_null(kwargs: dict[str, str]) -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user = User(**kwargs)
            session.add(user)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        connection.close()
        engine.dispose()


def test_user_updated_at_changes_on_update_and_repr_hides_password() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        older_time = datetime.now(timezone.utc) - timedelta(minutes=5)
        secret_hash = "super_sensitive_hashed_password_placeholder"
        with Session(bind=connection) as session:
            user = User(
                email="bob@clinic.example",
                hashed_password=secret_hash,
                full_name="Bob Rao",
                created_at=older_time,
                updated_at=older_time,
            )
            session.add(user)
            session.commit()
            session.refresh(user)

            rendered = repr(user)
            assert "bob@clinic.example" in rendered
            assert secret_hash not in rendered

            initial_created_at = user.created_at
            initial_updated_at = user.updated_at

            user.full_name = "Dr. Bob Rao"
            session.commit()
            session.refresh(user)

            assert user.created_at == initial_created_at
            assert user.updated_at > initial_updated_at
    finally:
        connection.close()
        engine.dispose()

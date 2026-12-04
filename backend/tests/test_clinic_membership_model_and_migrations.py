from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import (
    CheckConstraint,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Clinic, ClinicMembership, ClinicRole, User

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _create_sqlite_engine_with_fk():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def _setup_sqlite_at_head():
    engine = _create_sqlite_engine_with_fk()
    connection = engine.connect()
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["connection"] = connection
    command.upgrade(cfg, "head")
    return engine, connection, cfg


def _seed_user_and_clinic(
    session: Session,
    *,
    email: str = "doctor@clinic.example",
    slug: str = "main-clinic",
) -> tuple[User, Clinic]:
    user = User(
        email=email,
        hashed_password="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",
        full_name="Test User",
    )
    clinic = Clinic(name="Main Clinic", slug=slug)
    session.add_all([user, clinic])
    session.commit()
    session.refresh(user)
    session.refresh(clinic)
    return user, clinic


def test_clinic_membership_model_registered_on_base_metadata() -> None:
    assert "clinic_memberships" in Base.metadata.tables
    table = Base.metadata.tables["clinic_memberships"]

    expected_columns = {
        "id",
        "user_id",
        "clinic_id",
        "role",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert set(table.c.keys()) == expected_columns

    assert table.c.id.primary_key is True
    assert table.c.user_id.nullable is False
    assert table.c.clinic_id.nullable is False
    assert table.c.role.nullable is False
    assert table.c.is_active.nullable is False
    assert table.c.is_active.server_default is not None
    assert str(table.c.is_active.server_default.arg) == "1"
    assert table.c.created_at.nullable is False
    assert table.c.updated_at.nullable is False

    fk_map = {
        fk.parent.name: (fk.target_fullname, fk.ondelete)
        for fk in table.foreign_keys
    }
    assert fk_map == {
        "user_id": ("users.id", "CASCADE"),
        "clinic_id": ("clinics.id", "CASCADE"),
    }

    unique_constraints = [
        (constraint.name, tuple(col.name for col in constraint.columns))
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    assert ("uq_clinic_memberships_user_clinic", ("user_id", "clinic_id")) in unique_constraints

    check_constraints = [
        constraint.name
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    ]
    assert "ck_clinic_memberships_role" in check_constraints

    index_map = {
        idx.name: [col.name for col in idx.columns]
        for idx in table.indexes
    }
    assert index_map == {"ix_clinic_memberships_clinic_id": ["clinic_id"]}


def test_clinic_memberships_migration_chain_and_single_head() -> None:
    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)

    heads = script.get_heads()
    assert len(heads) == 1

    revisions = [rev.revision for rev in script.walk_revisions(base="base", head=heads[0])]
    assert "c9e2ad1c1f6f" in revisions

    membership_revision = script.get_revision("c9e2ad1c1f6f")
    assert membership_revision is not None
    assert membership_revision.down_revision == "2642eb2ce60a"


def test_clinic_memberships_upgrade_and_downgrade_preserves_users_and_clinics() -> None:
    engine = _create_sqlite_engine_with_fk()
    cfg = Config(str(ALEMBIC_INI))

    with engine.connect() as connection:
        cfg.attributes["connection"] = connection

        command.upgrade(cfg, "2642eb2ce60a")
        with Session(bind=connection) as session:
            user = User(
                email="doctor@clinic.example",
                hashed_password="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",
                full_name="Test User",
            )
            session.add(user)
            session.commit()
            user_id = user.id
        clinic_id = connection.execute(
            text(
                "INSERT INTO clinics (name, slug) VALUES ('Main Clinic', 'main-clinic') RETURNING id"
            )
        ).scalar_one()
        connection.commit()

        command.upgrade(cfg, "head")
        inspector = inspect(connection)
        assert {"clinics", "users", "clinic_memberships"}.issubset(
            set(inspector.get_table_names())
        )
        indexes = inspector.get_indexes("clinic_memberships")
        assert any(
            idx["name"] == "ix_clinic_memberships_clinic_id"
            and idx["column_names"] == ["clinic_id"]
            for idx in indexes
        )

        command.downgrade(cfg, "2642eb2ce60a")
        inspector = inspect(connection)
        table_names = set(inspector.get_table_names())
        assert "clinic_memberships" not in table_names
        assert {"users", "clinics"}.issubset(table_names)

        with Session(bind=connection) as session:
            assert session.scalar(select(User).where(User.id == user_id)) is not None
        assert (
            connection.execute(
                text("SELECT id FROM clinics WHERE id = :id"), {"id": clinic_id}
            ).scalar_one_or_none()
            is not None
        )

    engine.dispose()


@pytest.mark.parametrize(
    "role",
    [
        ClinicRole.OWNER,
        ClinicRole.ADMIN,
        ClinicRole.DOCTOR,
        ClinicRole.RECEPTIONIST,
    ],
)
def test_clinic_membership_valid_roles_defaults_and_relationships(
    role: ClinicRole,
) -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user, clinic = _seed_user_and_clinic(session)
            membership = ClinicMembership(
                user_id=user.id,
                clinic_id=clinic.id,
                role=role,
            )
            session.add(membership)
            session.commit()
            session.refresh(membership)

            assert membership.id is not None
            assert membership.role == role.value
            assert membership.is_active is True
            assert isinstance(membership.created_at, datetime)
            assert isinstance(membership.updated_at, datetime)
            assert membership.user.id == user.id
            assert membership.clinic.id == clinic.id
    finally:
        connection.close()
        engine.dispose()


def test_clinic_membership_updated_at_changes_on_update() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        older_time = datetime.now(timezone.utc) - timedelta(minutes=5)
        with Session(bind=connection) as session:
            user, clinic = _seed_user_and_clinic(session)
            membership = ClinicMembership(
                user_id=user.id,
                clinic_id=clinic.id,
                role=ClinicRole.DOCTOR,
                created_at=older_time,
                updated_at=older_time,
            )
            session.add(membership)
            session.commit()
            session.refresh(membership)

            initial_created_at = membership.created_at
            initial_updated_at = membership.updated_at

            membership.role = ClinicRole.ADMIN
            session.commit()
            session.refresh(membership)

            assert membership.created_at == initial_created_at
            assert membership.updated_at > initial_updated_at
    finally:
        connection.close()
        engine.dispose()


@pytest.mark.parametrize("bad_role", ["patient", "OWNER", "superadmin", "", None, 123])
def test_clinic_membership_rejects_invalid_role_at_model_level(bad_role) -> None:
    with pytest.raises(ValueError):
        ClinicMembership(user_id=1, clinic_id=1, role=bad_role)


def test_clinic_membership_rejects_invalid_role_at_db_level() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user, clinic = _seed_user_and_clinic(session)
            with pytest.raises(IntegrityError):
                session.execute(
                    text(
                        "INSERT INTO clinic_memberships (user_id, clinic_id, role) "
                        "VALUES (:user_id, :clinic_id, :role)"
                    ),
                    {"user_id": user.id, "clinic_id": clinic.id, "role": "patient"},
                )
                session.commit()
            session.rollback()
    finally:
        connection.close()
        engine.dispose()


def test_clinic_membership_prevents_duplicates_and_allows_multi_clinic() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user1, clinic1 = _seed_user_and_clinic(
                session,
                email="multi@clinic.example",
                slug="clinic-one",
            )
            clinic2 = Clinic(name="Second Clinic", slug="clinic-two")
            user2 = User(
                email="second@clinic.example",
                hashed_password="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",
                full_name="Second User",
            )
            session.add_all([clinic2, user2])
            session.commit()
            session.refresh(clinic2)
            session.refresh(user2)

            m1 = ClinicMembership(user_id=user1.id, clinic_id=clinic1.id, role="owner")
            m2 = ClinicMembership(user_id=user1.id, clinic_id=clinic2.id, role="doctor")
            m3 = ClinicMembership(user_id=user2.id, clinic_id=clinic1.id, role="receptionist")
            session.add_all([m1, m2, m3])
            session.commit()

            duplicate = ClinicMembership(
                user_id=user1.id,
                clinic_id=clinic1.id,
                role="admin",
            )
            session.add(duplicate)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    finally:
        connection.close()
        engine.dispose()


def test_clinic_membership_foreign_keys_and_cascade_deletion() -> None:
    engine, connection, _ = _setup_sqlite_at_head()
    try:
        with Session(bind=connection) as session:
            user1, clinic1 = _seed_user_and_clinic(
                session,
                email="fk1@clinic.example",
                slug="fk-clinic-1",
            )
            user2 = User(
                email="fk2@clinic.example",
                hashed_password="$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA",
                full_name="FK User 2",
            )
            clinic2 = Clinic(name="FK Clinic 2", slug="fk-clinic-2")
            session.add_all([user2, clinic2])
            session.commit()
            session.refresh(user2)
            session.refresh(clinic2)

            # Non-existent user_id fails FK constraint.
            session.add(
                ClinicMembership(user_id=999999, clinic_id=clinic1.id, role="admin")
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # Non-existent clinic_id fails FK constraint.
            session.add(
                ClinicMembership(user_id=user1.id, clinic_id=999999, role="admin")
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # Deleting a membership leaves user and clinic intact.
            m_temp = ClinicMembership(user_id=user1.id, clinic_id=clinic1.id, role="owner")
            session.add(m_temp)
            session.commit()
            session.delete(m_temp)
            session.commit()
            assert session.get(User, user1.id) is not None
            assert session.get(Clinic, clinic1.id) is not None

            # Deleting a user cascades to its memberships while preserving the clinic.
            m_user_del = ClinicMembership(
                user_id=user1.id,
                clinic_id=clinic1.id,
                role="doctor",
            )
            session.add(m_user_del)
            session.commit()
            m_user_del_id = m_user_del.id

            session.delete(user1)
            session.commit()
            assert session.get(ClinicMembership, m_user_del_id) is None
            assert session.get(Clinic, clinic1.id) is not None

            # Deleting a clinic cascades to its memberships while preserving the user.
            m_clinic_del = ClinicMembership(
                user_id=user2.id,
                clinic_id=clinic2.id,
                role="receptionist",
            )
            session.add(m_clinic_del)
            session.commit()
            m_clinic_del_id = m_clinic_del.id

            session.delete(clinic2)
            session.commit()
            assert session.get(ClinicMembership, m_clinic_del_id) is None
            assert session.get(User, user2.id) is not None
    finally:
        connection.close()
        engine.dispose()

import logging
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.db import session as db_session


class _FakeConnection:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.executed_sql: list[str] = []

    def __enter__(self) -> "_FakeConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, statement) -> None:
        self.executed_sql.append(str(statement))
        if self.should_fail:
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("synthetic failure containing test_secret_value"),
            )


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def connect(self) -> _FakeConnection:
        return self._connection


class _FakeSession:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_check_db_connection_success(monkeypatch) -> None:
    fake_conn = _FakeConnection(should_fail=False)
    monkeypatch.setattr(
        db_session,
        "settings",
        SimpleNamespace(db_user="test_user", db_name="test_db"),
    )
    monkeypatch.setattr(db_session, "engine", _FakeEngine(fake_conn))

    ok, message = db_session.check_db_connection()

    assert ok is True
    assert message == "Database connection succeeded."
    assert fake_conn.executed_sql == ["SELECT 1"]


def test_check_db_connection_incomplete_config(monkeypatch, caplog) -> None:
    monkeypatch.setattr(
        db_session,
        "settings",
        SimpleNamespace(db_user="", db_name=""),
    )

    with caplog.at_level(logging.WARNING):
        ok, message = db_session.check_db_connection()

    assert ok is False
    assert message == "Database configuration is incomplete."
    assert "incomplete configuration" in caplog.text


def test_check_db_connection_failure_logs_safely(monkeypatch, caplog) -> None:
    fake_conn = _FakeConnection(should_fail=True)
    monkeypatch.setattr(
        db_session,
        "settings",
        SimpleNamespace(db_user="test_user", db_name="test_db"),
    )
    monkeypatch.setattr(db_session, "engine", _FakeEngine(fake_conn))

    with caplog.at_level(logging.WARNING):
        ok, message = db_session.check_db_connection()

    assert ok is False
    assert message == "Database connection failed."
    assert "OperationalError" in caplog.text
    assert "test_secret_value" not in caplog.text
    assert "test_secret_value" not in message


def test_get_db_closes_session_after_normal_use(monkeypatch) -> None:
    fake_session = _FakeSession()
    monkeypatch.setattr(db_session, "SessionLocal", lambda: fake_session)

    gen = db_session.get_db()
    yielded = next(gen)

    assert yielded is fake_session
    assert fake_session.closed is False

    assert next(gen, None) is None
    assert fake_session.closed is True


def test_get_db_closes_session_on_exception(monkeypatch) -> None:
    fake_session = _FakeSession()
    monkeypatch.setattr(db_session, "SessionLocal", lambda: fake_session)

    gen = db_session.get_db()
    yielded = next(gen)
    assert yielded is fake_session

    with pytest.raises(RuntimeError, match="handler error"):
        gen.throw(RuntimeError("handler error"))

    assert fake_session.closed is True


def test_settings_defaults_and_database_url_with_special_password() -> None:
    synthetic_password = "p@ss:w0rd/#1?%"
    cfg = Settings(
        _env_file=None,
        db_host="127.0.0.1",
        db_port=3306,
        db_user="clinic_user",
        db_password=synthetic_password,
        db_name="clinic_db",
    )

    assert cfg.app_debug is False

    url = cfg.database_url
    assert url.drivername == "mysql+pymysql"
    assert url.username == "clinic_user"
    assert url.password == synthetic_password
    assert url.host == "127.0.0.1"
    assert url.port == 3306
    assert url.database == "clinic_db"

    rendered = url.render_as_string(hide_password=False)
    assert "p%40ss%3Aw0rd%2F%231%3F%25" in rendered


def test_settings_supports_database_url_and_normalizes_mysql_driver() -> None:
    cfg = Settings(
        _env_file=None,
        raw_database_url="mysql://railway_user:railway_pass@mysql.railway.internal:3306/railway",
    )

    assert cfg.has_database_config is True
    url = cfg.database_url
    assert url.drivername == "mysql+pymysql"
    assert url.host == "mysql.railway.internal"
    assert url.port == 3306
    assert url.database == "railway"


def test_production_settings_reject_unsafe_defaults() -> None:
    valid_prod_kwargs = {
        "_env_file": None,
        "app_env": "production",
        "app_debug": False,
        "raw_database_url": "mysql://prod_user:prod_pass@mysql.railway.internal:3306/railway",
        "jwt_secret_key": "a9f8c7d6e5b4a39281706f5e4d3c2b1a9f8c7d6e5b4",
        "cors_allowed_origins": "https://valoxis-clinic.vercel.app",
    }

    assert Settings(**valid_prod_kwargs).is_production is True

    with pytest.raises(ValueError, match="APP_DEBUG"):
        Settings(**{**valid_prod_kwargs, "app_debug": True})

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(**{**valid_prod_kwargs, "jwt_secret_key": "replace-with-a-strong-random-32-plus-character-secret"})

    with pytest.raises(ValueError, match="Database connection configuration"):
        Settings(**{**valid_prod_kwargs, "raw_database_url": ""})

    with pytest.raises(ValueError, match="wildcard"):
        Settings(**{**valid_prod_kwargs, "cors_allowed_origins": "*"})

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            **{
                **valid_prod_kwargs,
                "jwt_secret_key": "generate-a-cryptographically-random-secret-at-least-48-chars",
            }
        )

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            **{
                **valid_prod_kwargs,
                "jwt_secret_key": "placeholder-secret-value-at-least-32-bytes-long",
            }
        )

    with pytest.raises(ValueError, match="INTEGRATION_ENCRYPTION_KEY"):
        Settings(
            **{
                **valid_prod_kwargs,
                "webhook_encryption_enabled": True,
                "integration_encryption_key": "",
            }
        )

    with pytest.raises(ValueError, match="INTEGRATION_ENCRYPTION_KEY"):
        Settings(
            **{
                **valid_prod_kwargs,
                "integration_encryption_key": "generate-a-cryptographically-random-encryption-key",
            }
        )

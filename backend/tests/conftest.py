"""Test fixtures.

Unit tests need nothing external. Database tests (anything using the `db`/`client` fixtures)
run against a real PostgreSQL given by TEST_DATABASE_URL (from the environment, or from the
git-ignored backend/.env.test; there is no built-in default). The schema is built by running the real
Alembic migrations (upgrade -> downgrade -> upgrade), and every test runs inside a
transaction that is rolled back afterwards.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, select, text
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import Settings, get_settings
from app.core.ratelimit import limiter
from app.core.security import hash_password
from app.db.session import get_db, get_engine, get_sessionmaker
from app.models.identity import Role, User
from app.models.warehouse import Warehouse


def _test_database_url() -> str:
    """TEST_DATABASE_URL from the environment; otherwise from backend/.env.test (git-ignored,
    holds only TEST_DATABASE_URL, e.g. the native PostgreSQL 17 test database on port 5433);
    otherwise "" (unset). There is deliberately no hardcoded default: credentials never live in
    the repository, and the database fixtures fail with setup instructions instead. Only this
    one key is read from the file: the application's backend/.env is never read by the tests."""
    if os.environ.get("TEST_DATABASE_URL"):
        return os.environ["TEST_DATABASE_URL"]
    env_test = Path(__file__).resolve().parents[1] / ".env.test"
    if env_test.is_file():
        for line in env_test.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "TEST_DATABASE_URL" and value.strip():
                return value.strip().strip('"').strip("'")
    return ""


TEST_DATABASE_URL = _test_database_url()

#: Shown when no test database is configured (only tests that need the database fail).
MISSING_TEST_DATABASE_URL = (
    "TEST_DATABASE_URL is not set. Database tests need a disposable local PostgreSQL test "
    "database (its name must contain 'test'; the suite drops and rebuilds the invtrack schema). "
    "Either create backend/.env.test (git-ignored) with one line: "
    "TEST_DATABASE_URL=postgresql+psycopg://<user>:<password>@127.0.0.1:<port>/<name>_test, "
    "or set the TEST_DATABASE_URL environment variable. Never point it at a production database."
)
TEST_JWT_SECRET = "test-secret-" + "x" * 52

#: Opt-in for a REMOTE test database (e.g. a separate Supabase project used only for tests):
#: set to "<host>/<database>" of TEST_DATABASE_URL exactly. Never the production project.
DISPOSABLE_ENV = "INVTRACK_TEST_DB_DISPOSABLE"


def disposable_problem(url: str, declared: str | None) -> str | None:
    """The suite DROPS and rebuilds the whole invtrack schema. Refuse any database that is not
    clearly a throwaway test database (returns the reason, or None when it is safe)."""
    from sqlalchemy.engine import make_url

    u = make_url(url)
    host, name = (u.host or "").lower(), (u.database or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") and "test" in name:
        return None
    if declared and declared.strip().lower() == f"{host}/{name}":
        return None
    return (
        f"TEST_DATABASE_URL points at {host}/{name}, which is not a local *test* database. "
        "The test suite deletes and rebuilds the whole invtrack schema there. If (and only if) "
        f"that database is a disposable test database, set {DISPOSABLE_ENV}={host}/{name}."
    )


PASSWORD = "Str0ng-Test-Passw0rd"
BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Tests never read a developer's backend/.env. The app's own engine is unconfigured;
    DB tests inject their session through the get_db dependency override instead."""
    # Never read backend/.env in tests (it may point at a developer's real database).
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.setenv("BUSINESS_TIMEZONE", "Asia/Karachi")
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))  # uploaded files: per-test folder
    for cached in (get_settings, get_engine, get_sessionmaker):
        cached.cache_clear()
    limiter.reset()  # rate-limit windows never carry over between tests
    yield
    for cached in (get_settings, get_engine, get_sessionmaker):
        cached.cache_clear()


# --------------------------------------------------------------------------- database


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    return cfg


@pytest.fixture(scope="session")
def migrated_engine() -> Iterator[Engine]:
    if not TEST_DATABASE_URL:
        pytest.fail(MISSING_TEST_DATABASE_URL, pytrace=False)
    problem = disposable_problem(TEST_DATABASE_URL, os.environ.get(DISPOSABLE_ENV))
    if problem:
        pytest.exit(f"REFUSING TO RUN: {problem}", returncode=4)
    # Same connect-time search_path as alembic/env.py (see comment there).
    engine = create_engine(
        TEST_DATABASE_URL,
        connect_args={"connect_timeout": 5, "options": "-c search_path=public -c timezone=UTC"},
    )
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment problem, fail loudly
        pytest.fail(
            f"Test database unreachable at TEST_DATABASE_URL ({type(exc).__name__}). "
            "Native PostgreSQL 17 (backend/.env.test): start the Windows service "
            "postgresql-x64-17 (needs administrator rights), then check the URL.",
            pytrace=False,
        )
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS invtrack CASCADE"))
    cfg = _alembic_config()
    # Exercise the full migration chain in both directions.
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def connection(migrated_engine: Engine) -> Iterator[Connection]:
    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        yield conn
    finally:
        trans.rollback()
        conn.close()


@pytest.fixture
def db(connection: Connection) -> Iterator[Session]:
    # Service-level commit() only releases a SAVEPOINT; the outer transaction is rolled back.
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    # LOCAL: scoped to the outer transaction, so it cannot leak into pooled connections.
    session.execute(text("SET LOCAL search_path TO invtrack, public"))
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c


# --------------------------------------------------------------------------- helpers


def role(db: Session, code: str) -> Role:
    r = db.scalar(select(Role).where(Role.code == code))
    assert r is not None, code
    return r


@pytest.fixture
def make_user(db: Session) -> Any:
    def _make(
        role_code: str,
        *,
        email: str | None = None,
        warehouses: list[Warehouse] | None = None,
        all_warehouses: bool = False,
        is_active: bool = True,
        password: str = PASSWORD,
    ) -> User:
        user = User(
            email=email or f"{role_code.lower()}-{uuid.uuid4().hex[:8]}@test.local",
            full_name=f"Test {role_code.title()}",
            password_hash=hash_password(password),
            role=role(db, role_code),
            all_warehouses=all_warehouses,
            is_active=is_active,
            warehouses=warehouses or [],
        )
        db.add(user)
        db.commit()  # releases a SAVEPOINT only; survives request-level rollbacks
        return user

    return _make


@pytest.fixture
def make_warehouse(db: Session) -> Any:
    def _make(code: str | None = None, **kw: Any) -> Warehouse:
        wh = Warehouse(
            code=code or f"WH{uuid.uuid4().hex[:6].upper()}", name=kw.pop("name", "Test WH"), **kw
        )
        db.add(wh)
        db.commit()
        return wh

    return _make


def login(client: TestClient, user: User, password: str = PASSWORD) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": user.email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def as_role(client: TestClient, make_user: Any) -> Any:
    """Create a user with the given role and return auth headers for them."""

    def _as(role_code: str, **kw: Any) -> dict[str, str]:
        if role_code == "SUPER_ADMIN":
            kw.setdefault("all_warehouses", True)
        return login(client, make_user(role_code, **kw))

    return _as


def write_headers(headers: dict[str, str], key: str | None = None) -> dict[str, str]:
    return {**headers, "Idempotency-Key": key or str(uuid.uuid4())}

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.time import business_day_bounds_utc
from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def test_versioned_health(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["business_timezone"] == "Asia/Karachi"
    assert body["environment"] == "test"


def test_root_health_alias(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_readiness_reports_unconfigured_database_without_error(client: TestClient) -> None:
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "degraded", "database": "not_configured"}


def test_readiness_reports_unreachable_database(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Port 1 on localhost: nothing listens, connection is refused immediately.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/db")
    monkeypatch.setenv("DB_CONNECT_TIMEOUT_SECONDS", "2")
    get_settings.cache_clear()
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "degraded", "database": "unavailable"}


def test_request_id_is_generated_and_echoed(client: TestClient) -> None:
    generated = client.get("/api/v1/health").headers["X-Request-ID"]
    assert len(generated) == 32
    echoed = client.get("/api/v1/health", headers={"X-Request-ID": "scan-42"})
    assert echoed.headers["X-Request-ID"] == "scan-42"


def test_cors_allows_configured_origin(client: TestClient) -> None:
    r = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Idempotency-Key",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_origins_parse_from_comma_separated_env() -> None:
    s = Settings(cors_origins="http://a.test, http://b.test")
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_business_day_bounds_are_karachi_midnight_in_utc() -> None:
    start, end = business_day_bounds_utc(date(2026, 11, 18))
    # PKT is UTC+05:00 with no DST: local midnight = 19:00 UTC previous day.
    assert start.isoformat() == "2026-11-17T19:00:00+00:00"
    assert end.isoformat() == "2026-11-18T19:00:00+00:00"


def test_healthz_and_readyz_for_hosting_platforms(client: TestClient) -> None:
    # /healthz never touches the database (a database outage must not restart the server).
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    # /readyz answers 503 while the database is not usable, so the platform can see it.
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "database": "not_configured"}


def test_readyz_ok_with_a_working_database(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, migrated_engine: object
) -> None:
    from tests.conftest import TEST_DATABASE_URL

    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    get_settings.cache_clear()
    from app.db.session import get_engine

    get_engine.cache_clear()
    r = client.get("/readyz")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ready", "database": "ok"}
    get_engine.cache_clear()


def test_readyz_detects_lost_session_settings(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, migrated_engine: object
) -> None:
    """A connection pooler that drops the startup options (search_path / UTC) is reported."""
    from sqlalchemy import create_engine

    from app.api.v1.routers import health
    from tests.conftest import TEST_DATABASE_URL

    plain = create_engine(TEST_DATABASE_URL, connect_args={"options": "-c TimeZone=Asia/Karachi"})
    monkeypatch.setattr(health, "get_engine", lambda: plain)
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json() == {"status": "degraded", "database": "misconfigured"}
    plain.dispose()


@pytest.mark.parametrize(
    ("url", "declared", "safe"),
    [
        ("postgresql+psycopg://u:p@127.0.0.1:54329/invtrack_test", None, True),
        ("postgresql+psycopg://u:p@localhost/my_test_db", None, True),
        # Local but not named as a test database: could be the developer's real data.
        ("postgresql+psycopg://u:p@127.0.0.1:54330/invtrack", None, False),
        # Supabase (database is always "postgres"): only with the exact opt-in.
        ("postgresql+psycopg://u:p@aws-0-x.pooler.supabase.com:5432/postgres", None, False),
        ("postgresql+psycopg://u:p@aws-0-x.pooler.supabase.com:5432/postgres", "yes", False),
        (
            "postgresql+psycopg://u:p@aws-0-x.pooler.supabase.com:5432/postgres",
            "aws-0-x.pooler.supabase.com/postgres",
            True,
        ),  # fmt: skip
    ],
)
def test_suite_refuses_non_disposable_databases(url: str, declared: str | None, safe: bool) -> None:
    from tests.conftest import disposable_problem

    assert (disposable_problem(url, declared) is None) is safe

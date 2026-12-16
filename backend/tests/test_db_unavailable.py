"""D1: a database that cannot be reached answers 503 `database_unavailable`, not 500.

The frontend keeps the session on 502/503/504 from /auth/refresh, so a short connectivity loss
to the (remote) database no longer signs users out. Only genuine connection failures and pool
timeouts are mapped; deadlocks, cancelled queries and constraint violations keep their
existing behaviour.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import psycopg.errors as pg_errors
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import exc as sa_exc
from sqlalchemy.orm import Session

from app.core.handlers import DATABASE_UNAVAILABLE_DETAIL, _is_connection_failure
from app.db.session import get_db
from tests.conftest import PASSWORD, TEST_DATABASE_URL, write_headers

API = "/api/v1"
#: Nothing listens on port 1: connecting fails at once, exactly like an unreachable host.
UNREACHABLE_URL = "postgresql+psycopg://nobody:nopass@127.0.0.1:1/unreachable"
LEAK_MARKERS = ("psycopg", "127.0.0.1", "unreachable", "nobody", "sqlalchemy", "SELECT")


def _assert_database_unavailable(r: Any) -> None:
    assert r.status_code == 503, r.text
    assert r.json() == {"detail": DATABASE_UNAVAILABLE_DETAIL, "code": "database_unavailable"}
    assert int(r.headers["Retry-After"]) > 0
    assert r.headers.get("X-Request-ID")
    for marker in LEAK_MARKERS:
        assert marker not in r.text


def _use_session_on(client: TestClient, session: Session) -> None:
    def _db() -> Iterator[Session]:
        try:
            yield session
        finally:
            session.close()

    client.app.dependency_overrides[get_db] = _db  # type: ignore[attr-defined]


@pytest.fixture
def unreachable_session() -> Iterator[Session]:
    engine = create_engine(UNREACHABLE_URL, connect_args={"connect_timeout": 2})
    try:
        yield Session(bind=engine)
    finally:
        engine.dispose()


def _login_with_refresh_cookie(client: TestClient, make_user: Any) -> tuple[dict[str, str], str]:
    user = make_user("ADMIN")
    r = client.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    cookie = r.cookies.get("invtrack_refresh")
    assert cookie
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, cookie


# ------------------------------------------------------------- real connection failures


def test_signed_in_request_with_unreachable_database_returns_503(
    client: TestClient, make_user: Any, unreachable_session: Session
) -> None:
    headers, _ = _login_with_refresh_cookie(client, make_user)
    _use_session_on(client, unreachable_session)
    _assert_database_unavailable(client.get(f"{API}/suppliers", headers=headers))


def test_refresh_with_unreachable_database_returns_503_not_401_or_500(
    client: TestClient, make_user: Any, unreachable_session: Session
) -> None:
    """The 15 Dec incident: POST /auth/refresh answered 500, so the frontend signed out."""
    _, cookie = _login_with_refresh_cookie(client, make_user)
    _use_session_on(client, unreachable_session)
    r = client.post(f"{API}/auth/refresh", headers={"Cookie": f"invtrack_refresh={cookie}"})
    _assert_database_unavailable(r)
    # The refresh cookie must not be cleared: the session is still valid once the DB is back.
    assert "invtrack_refresh" not in r.headers.get("set-cookie", "")


def test_pool_timeout_returns_503(
    client: TestClient, make_user: Any, migrated_engine: object
) -> None:
    headers, _ = _login_with_refresh_cookie(client, make_user)
    # A real pool with its single connection checked out: the request cannot get one.
    engine = create_engine(TEST_DATABASE_URL, pool_size=1, max_overflow=0, pool_timeout=0.2)
    held = engine.connect()
    try:
        _use_session_on(client, Session(bind=engine))
        _assert_database_unavailable(client.get(f"{API}/suppliers", headers=headers))
    finally:
        held.close()
        engine.dispose()


# ---------------------------------------------- errors that must keep their old behaviour


def _get_raising(client: TestClient, exc: Exception) -> Any:
    """GET a test-only route, added to this test's app instance, that raises `exc`."""
    path = f"{API}/_test_raise_{uuid.uuid4().hex}"

    async def boom() -> None:
        raise exc

    client.app.add_api_route(path, boom, methods=["GET"])  # type: ignore[attr-defined]
    return client.get(path)


def _wrapped_operational(orig: Exception) -> sa_exc.OperationalError:
    return sa_exc.OperationalError("SELECT 1", {}, orig)


@pytest.mark.parametrize(
    "orig",
    [
        pg_errors.DeadlockDetected("deadlock detected"),  # 40P01
        pg_errors.SerializationFailure("could not serialize access"),  # 40001
        pg_errors.QueryCanceled("canceling statement due to statement timeout"),  # 57014
    ],
    ids=["deadlock", "serialization_failure", "query_canceled"],
)
def test_non_connection_operational_errors_keep_generic_500(
    client: TestClient, orig: Exception
) -> None:
    r = _get_raising(client, _wrapped_operational(orig))
    assert r.status_code == 500, r.text
    assert r.json()["detail"] == "Internal server error"
    assert "database_unavailable" not in r.text
    assert "Retry-After" not in r.headers


def test_integrity_error_keeps_its_409(client: TestClient) -> None:
    err = sa_exc.IntegrityError("INSERT", {}, pg_errors.UniqueViolation("duplicate key"))
    r = _get_raising(client, err)
    assert r.status_code == 409, r.text
    assert r.json()["code"] != "database_unavailable"


def test_duplicate_supplier_code_still_returns_409(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    body = {"code": f"D1{uuid.uuid4().hex[:6].upper()}", "name": "Dup"}
    assert client.post(f"{API}/suppliers", json=body, headers=write_headers(h)).status_code == 201
    r = client.post(f"{API}/suppliers", json=body, headers=write_headers(h))
    assert r.status_code == 409, r.text


@pytest.mark.parametrize(
    "exc",
    [
        _wrapped_operational(psycopg.OperationalError("failed to resolve host")),
        _wrapped_operational(pg_errors.AdminShutdown("terminating connection")),  # 57P01
        _wrapped_operational(pg_errors.CannotConnectNow("the database system is starting up")),
        _wrapped_operational(pg_errors.TooManyConnections("too many clients")),  # 53300
        _wrapped_operational(pg_errors.ConnectionFailure("connection failure")),  # 08006
        sa_exc.InterfaceError("SELECT 1", {}, psycopg.InterfaceError("the connection is closed")),
        sa_exc.TimeoutError("QueuePool limit of size 3 overflow 2 reached"),
    ],
    ids=[
        "dns_failure",
        "admin_shutdown",
        "cannot_connect_now",
        "too_many_connections",
        "connection_failure_08",
        "interface_error",
        "pool_timeout",
    ],
)
def test_connection_failures_are_classified_and_answer_503(
    client: TestClient, exc: Exception
) -> None:
    assert _is_connection_failure(exc)
    _assert_database_unavailable(_get_raising(client, exc))


def test_invalidated_connection_is_a_connection_failure() -> None:
    exc = sa_exc.OperationalError(
        "SELECT 1", {}, pg_errors.QueryCanceled("x"), connection_invalidated=True
    )
    assert _is_connection_failure(exc)


@pytest.mark.parametrize(
    "exc",
    [
        _wrapped_operational(pg_errors.DeadlockDetected("x")),
        _wrapped_operational(pg_errors.SerializationFailure("x")),
        _wrapped_operational(pg_errors.QueryCanceled("x")),
        sa_exc.IntegrityError("INSERT", {}, pg_errors.UniqueViolation("x")),
        sa_exc.ProgrammingError("SELECT", {}, pg_errors.UndefinedTable("x")),
        RuntimeError("not a database error"),
    ],
    ids=["deadlock", "serialization", "query_canceled", "integrity", "programming", "runtime"],
)
def test_other_errors_are_not_connection_failures(exc: Exception) -> None:
    assert not _is_connection_failure(exc)

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.security import AuthNotConfiguredError
from app.services.errors import (
    DomainError,
    Forbidden,
    TooManyRequests,
    Unauthorized,
    from_integrity_error,
)

log = logging.getLogger("invtrack.errors")

DATABASE_UNAVAILABLE_DETAIL = "The database cannot be reached right now. Try again in a moment."
DATABASE_RETRY_AFTER_SECONDS = 5

#: SQLSTATEs the server sends when it cannot serve the connection at all: admin / crash
#: shutdown, "cannot connect now" (starting up or recovering) and too many connections.
#: Class 08 (connection exception) is matched by prefix.
_UNAVAILABLE_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300"})


def _is_connection_failure(exc: Exception) -> bool:
    """True only when the database could not be reached or the connection was lost.

    psycopg also raises OperationalError for deadlocks (40P01), serialization failures (40001)
    and cancelled queries (57014): those are NOT outages and keep the generic 500 behaviour.
    """
    if isinstance(exc, PoolTimeoutError):  # no free pooled connection within pool_timeout
        return True
    if isinstance(exc, InterfaceError):  # e.g. "the connection is closed"
        return True
    if not isinstance(exc, OperationalError):
        return False
    if exc.connection_invalidated:  # SQLAlchemy's dialect recognised a disconnect
        return True
    sqlstate = getattr(exc.orig, "sqlstate", None)
    if sqlstate is None:
        # Raised by the client library without a server response: DNS failure, refused or
        # timed-out connect, connection dropped mid-query.
        return True
    return sqlstate.startswith("08") or sqlstate in _UNAVAILABLE_SQLSTATES


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        headers: dict[str, str] = {}
        where = f"{request.method} {request.url.path}"
        # Security-relevant refusals are logged for administrators (no tokens, bodies or
        # passwords: the request id links the line to the audit log entry, if any).
        if isinstance(exc, Unauthorized):
            headers["WWW-Authenticate"] = "Bearer"
            log.warning("auth_failed %s: %s", where, exc.message)
        elif isinstance(exc, Forbidden):
            log.warning("permission_denied %s: %s", where, exc.message)
        elif isinstance(exc, TooManyRequests):
            headers["Retry-After"] = str(exc.retry_after)
            client = request.client.host if request.client else "unknown"
            log.warning("rate_limited %s from %s", where, client)
        elif exc.status_code >= 409:
            log.info("refused %s %s: %s", where, exc.status_code, exc.code)
        return JSONResponse(exc.body(), status_code=exc.status_code, headers=headers or None)

    @app.exception_handler(AuthNotConfiguredError)
    async def auth_not_configured(_: Request, exc: AuthNotConfiguredError) -> JSONResponse:
        log.error("Authentication requested but JWT_SECRET is not configured")
        return JSONResponse(
            {"detail": "Authentication is not configured on the server.", "code": "unavailable"},
            status_code=503,
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        # Safety net: services normally translate these. Never leak SQL to clients.
        log.info("Integrity error mapped to client error: %s", type(exc.orig).__name__)
        err = from_integrity_error(exc)
        return JSONResponse(err.body(), status_code=err.status_code)

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    @app.exception_handler(PoolTimeoutError)
    async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
        if not _is_connection_failure(exc):
            # Not an outage (deadlock, cancelled query, ...): unchanged behaviour, i.e. the
            # request middleware logs the traceback and answers a generic 500.
            raise exc
        # Class name and SQLSTATE only: the driver message can name the database host.
        orig = getattr(exc, "orig", None)
        log.warning(
            "database_unavailable %s %s: %s (sqlstate=%s)",
            request.method,
            request.url.path,
            type(orig if orig is not None else exc).__name__,
            getattr(orig, "sqlstate", None),
        )
        return JSONResponse(
            {"detail": DATABASE_UNAVAILABLE_DETAIL, "code": "database_unavailable"},
            status_code=503,
            headers={"Retry-After": str(DATABASE_RETRY_AFTER_SECONDS)},
        )

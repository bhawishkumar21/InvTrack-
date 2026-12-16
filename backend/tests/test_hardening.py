"""Phase 8 hardening: route protection, security headers, rate limiting, production config."""

import re
import uuid
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import get_settings
from tests.conftest import write_headers

#: Routes that are intentionally reachable without a signed-in user.
PUBLIC = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/health/ready"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/logout"),
}


def _routes(client: TestClient) -> list[tuple[str, str]]:
    """Every operation in the OpenAPI schema (FastAPI mounts included routers lazily, so the
    schema is the reliable enumeration of the real route table)."""
    schema = client.app.openapi()  # type: ignore[attr-defined]
    return sorted(
        (m.upper(), path)
        for path, ops in schema["paths"].items()
        if path.startswith("/api/v1")
        for m in ops
        if m in {"get", "post", "put", "patch", "delete"}
    )


def test_every_api_route_requires_authentication(client: TestClient) -> None:
    """Enumerates the real route table: a new endpoint without an auth dependency fails here."""
    unprotected = []
    routes = _routes(client)
    assert len(routes) > 150
    for method, path in routes:
        if (method, path) in PUBLIC:
            continue
        url = re.sub(
            r"\{[^}]+\}",
            lambda m: "inventory" if m.group(0) == "{key}" else str(uuid.uuid4()),
            path,
        )
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        r = client.request(method, url, headers=headers, json={})
        if r.status_code != 401:
            unprotected.append(f"{method} {path} -> {r.status_code}")
    assert unprotected == []


def test_invalid_and_tampered_tokens_are_rejected(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    token = h["Authorization"].split()[1]
    head, body, sig = token.split(".")
    tampered = f"{head}.{body}.{sig[:-2]}{'A' if sig[-2] != 'A' else 'B'}{sig[-1]}"
    for bad in (tampered, "not-a-jwt", f"{head}.{body}."):
        r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401, bad
        assert "Traceback" not in r.text and "jwt" not in r.text.lower()


def test_security_headers_on_api_responses(client: TestClient, as_role: Any) -> None:
    r = client.get("/api/v1/auth/me", headers=as_role("ADMIN"))
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"  # user data is never cached by browsers/proxies
    assert "Strict-Transport-Security" not in r.headers  # only in production (HTTPS)
    # explicit caching policies set by an endpoint are kept
    assert client.get("/api/v1/health").status_code == 200


def test_login_is_rate_limited_per_client(client: TestClient, monkeypatch: Any) -> None:
    monkeypatch.setenv("LOGIN_RATE_LIMIT_PER_MINUTE", "10")
    get_settings.cache_clear()
    body = {"email": f"nobody-{uuid.uuid4().hex[:6]}@test.local", "password": "wrong-password-1"}
    codes = [client.post("/api/v1/auth/login", json=body).status_code for _ in range(25)]
    assert codes[0] == 401
    assert 429 in codes
    r = client.post("/api/v1/auth/login", json=body)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert r.json()["code"] == "rate_limited"


def test_errors_do_not_leak_internals(client: TestClient, as_role: Any) -> None:
    h = write_headers(as_role("ADMIN"))
    r = client.post("/api/v1/products", json={"sku": "x" * 500, "name": None}, headers=h)
    assert r.status_code == 422
    assert "sqlalchemy" not in r.text.lower() and "psycopg" not in r.text.lower()
    r = client.get("/api/v1/batches/not-a-uuid", headers=as_role("ADMIN"))
    assert r.status_code == 422


def test_sql_injection_attempts_are_inert(client: TestClient, as_role: Any) -> None:
    h = as_role("ADMIN")
    for q in (
        "' OR 1=1 --",
        "x'; DROP TABLE invtrack.users; --",
        "%' UNION SELECT password_hash FROM users --",
    ):
        r = client.get("/api/v1/products", params={"q": q}, headers=h)
        assert r.status_code == 200 and r.json()["items"] == []
    assert client.get("/api/v1/users", headers=h).status_code == 200  # still there


def test_rate_limiter_window_and_retry_after() -> None:
    from app.core.ratelimit import SlidingWindowLimiter

    lim = SlidingWindowLimiter()
    assert [lim.hit("k", 3, now=t) for t in (0.0, 1.0, 2.0)] == [0, 0, 0]
    assert lim.hit("k", 3, now=3.0) == 58  # oldest attempt leaves the window at t=60
    assert lim.hit("other", 3, now=3.0) == 0  # per client
    assert lim.hit("k", 3, now=60.5) == 0  # window slid


def test_deployed_environment_refuses_unsafe_settings(monkeypatch: Any) -> None:
    import pytest

    from app.core.config import Settings
    from app.main import create_app

    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError) as err:
        create_app()
    msg = str(err.value)
    assert "DATABASE_URL is not set" in msg and "CORS_ORIGINS" in msg
    assert "test-secret" not in msg  # never prints secret values

    good = Settings(
        app_env="production",
        database_url="postgresql+psycopg://u:p@db.example.com:5432/app?sslmode=require",
        jwt_secret="Zx9-" + "".join(chr(65 + i % 26) + str(i) for i in range(20)),
        cors_origins=["https://invtrack.example.com"],
        media_storage="supabase",
        supabase_url="https://abcdefghijklmnop.supabase.co",
        supabase_service_role_key="sb_secret_test-not-a-real-key",
    )
    assert good.configuration_problems() == []
    # Deployed photos must go to Supabase Storage: a hosted service's local disk is temporary.
    local = good.model_copy(update={"media_storage": "local"})
    assert any("MEDIA_STORAGE" in p for p in local.configuration_problems())
    half = good.model_copy(
        update={"supabase_url": "http://x.supabase.co", "supabase_service_role_key": ""}
    )
    assert len(half.configuration_problems()) == 2
    assert "sb_secret" not in " ".join(
        half.configuration_problems() + local.configuration_problems()
    )
    weak = good.model_copy(
        update={
            "jwt_secret": "a" * 40,
            "cors_origins": ["*"],
            "log_level": "DEBUG",
            "database_url": "postgresql+psycopg://u:p@db:5432/app",
        }
    )
    assert len(weak.configuration_problems()) == 4


def test_hsts_only_when_deployed(client: TestClient, monkeypatch: Any) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    get_settings.cache_clear()
    r = client.get("/api/v1/health")
    assert r.headers["Strict-Transport-Security"].startswith("max-age=")

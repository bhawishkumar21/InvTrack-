"""Read-only pre-migration checks of the Supabase database (nothing is created or changed).

    python -m uv run python scripts/supabase_preflight.py

Reads SUPABASE_DB_URL and SUPABASE_URL from backend/.env (or the environment). Prints only
non-secret facts (host, port, user name, versions, role attributes); never the password or the
connection string. Every transaction on the connection is READ ONLY.

Exit code: 0 = target is the expected, empty project; 1 = stop (mismatch or not empty);
2 = configuration / connection problem.
"""

import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import create_engine, make_url, text

SCHEMA = "invtrack"


def env_value(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    path = Path(__file__).resolve().parents[1] / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].split(" #")[0].strip().strip('"').strip("'")
    return ""


def main() -> int:
    db_url, project_url = env_value("SUPABASE_DB_URL"), env_value("SUPABASE_URL")
    if not db_url or not project_url:
        print("SUPABASE_DB_URL and SUPABASE_URL must both be set (backend/.env).")
        return 2
    stop: list[str] = []

    # --- identity from the configuration (no secrets) --------------------------------------
    ref = urlsplit(project_url).hostname.split(".")[0]  # type: ignore[union-attr]
    u = urlsplit(db_url)
    user, host, port = u.username or "", (u.hostname or "").lower(), u.port or 5432
    sslmode = parse_qs(u.query).get("sslmode", [""])[0]
    m = re.fullmatch(r"aws-\d+-([a-z0-9-]+)\.pooler\.supabase\.com", host)
    region = m.group(1) if m else ("(direct connection)" if host.startswith("db.") else "unknown")
    print("Configuration (from backend/.env, secrets hidden)")
    print(f"  project ref (SUPABASE_URL)   {ref}")
    print(f"  database user                {user}")
    print(f"  host / port                  {host} / {port}")
    print(f"  region (from pooler host)    {region}")
    print(f"  sslmode                      {sslmode or '(not set; require is enforced)'}")
    print(f"  password                     {'set' if u.password else 'MISSING'}")
    if u.scheme not in ("postgresql", "postgres", "postgresql+psycopg"):
        stop.append(f"URL scheme is {u.scheme!r}; expected postgresql")
    if host.endswith(".pooler.supabase.com"):
        if user != f"postgres.{ref}":
            stop.append("pooler user does not belong to the project in SUPABASE_URL")
        mode = {5432: "SESSION pooler", 6543: "TRANSACTION pooler"}.get(port, "unknown")
        print(f"  pooler mode (by port)        {mode}")
        if port != 5432:
            stop.append("not the session pooler (port 5432): the app needs session connections")
    elif host != f"db.{ref}.supabase.co":
        stop.append("database host does not belong to the project in SUPABASE_URL")
    if sslmode and sslmode not in ("require", "verify-ca", "verify-full"):
        stop.append(f"sslmode={sslmode} is weaker than require")
    if not u.password:
        stop.append("password missing from SUPABASE_DB_URL")
    if stop:
        print("\nSTOP (configuration):")
        print("\n".join(f"  - {s}" for s in stop))
        return 1

    # --- live, read-only checks -------------------------------------------------------------
    # The same session settings the API uses, to prove the pooler keeps them.
    # In memory only (backend/.env is not changed): the psycopg driver, and TLS REQUIRED even when
    # the dashboard string has no sslmode. The live check below confirms SSL is really on.
    url = make_url(db_url).set(drivername="postgresql+psycopg")
    url = url.update_query_dict({"sslmode": sslmode or "require"})
    engine = create_engine(
        url,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": 15,
            "prepare_threshold": None,
            "options": f"-c search_path={SCHEMA},public -c timezone=UTC"
            " -c default_transaction_read_only=on",
        },
    )
    try:
        conn = engine.connect()
    except Exception as exc:
        # Never echo the driver message: it can contain the host and user, not the password,
        # but keep output minimal.
        print(f"\nCannot connect: {type(exc).__name__}")
        return 2

    def q(sql: str, **params: object) -> Any:
        return conn.execute(text(sql), params)

    # Were the connect-time options (the same mechanism the API uses) honoured by the pooler?
    start_ro, start_sp, start_tz = q(
        "SELECT current_setting('default_transaction_read_only'),"
        " current_setting('search_path'), current_setting('TimeZone')"
    ).one()
    conn.rollback()
    options_kept = start_ro == "on"
    if not options_kept:
        # The pooler dropped the startup options: make the session read only explicitly
        # (session state only; nothing is stored in the database), then verify it.
        conn.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"))
        conn.commit()

    print("\nDatabase (live, read only)")
    print(f"  server                       {q('SELECT version()').scalar()}")
    version_num = int(q("SHOW server_version_num").scalar())
    print(f"  server_version_num           {version_num}")
    if version_num < 170000:
        stop.append(
            "server is older than PostgreSQL 17 (the backup's version): the restore plan must "
            "be adjusted before any import"
        )
    dbname, current = q("SELECT current_database(), current_user").one()
    print(f"  database / current_user      {dbname} / {current}")
    ro = q("SHOW transaction_read_only").scalar()
    print(f"  connect-time options kept    {'yes' if options_kept else 'NO (pooler dropped them)'}")
    print(f"    at connect: read_only={start_ro} search_path={start_sp} TimeZone={start_tz}")
    print(f"  this session read only       {ro}")
    if ro != "on":
        print("STOP: could not make the session read only.")
        return 2
    ssl = q("SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid()").first()
    # TLS of THIS client's connection (to the pooler), as seen by the driver. pg_stat_ssl on the
    # server only describes the pooler -> database hop inside Supabase.
    pg = conn.connection.driver_connection.pgconn  # type: ignore[union-attr]
    client_tls = bool(pg.ssl_in_use)
    print(f"  TLS this PC -> Supabase      {'ON' if client_tls else 'OFF'}")
    inner = f"{ssl[0]} ({ssl[1]} {ssl[2]})" if ssl else "unknown"
    print(f"  (pooler -> database hop      {inner}; internal to Supabase)")
    if not client_tls:
        stop.append("the connection from this PC is not encrypted (TLS off)")
    sp, tz = q("SELECT current_setting('search_path'), current_setting('TimeZone')").one()
    print(f"  session search_path / tz     {sp} / {tz}  (API requests {SCHEMA}, public / UTC)")
    pid1 = q("SELECT pg_backend_pid()").scalar()
    conn.commit()
    pid2 = q("SELECT pg_backend_pid()").scalar()
    conn.commit()
    same = "yes (session mode)" if pid1 == pid2 else "NO (transaction mode)"
    print(f"  same server session across transactions  {same}")

    r = q(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolinherit"
        " FROM pg_roles WHERE rolname = current_user"
    ).one()
    print(f"  role {r[0]}: superuser={r[1]} bypassrls={r[2]} createdb={r[3]} createrole={r[4]}")
    member_of = q(
        "SELECT string_agg(b.rolname, ', ' ORDER BY b.rolname) FROM pg_auth_members m"
        " JOIN pg_roles b ON b.oid = m.roleid JOIN pg_roles r ON r.oid = m.member"
        " WHERE r.rolname = current_user"
    ).scalar()
    print(f"  member of                    {member_of or '-'}")
    can_create = q(
        "SELECT has_database_privilege(current_user, current_database(), 'CREATE')"
    ).scalar()  # noqa: E501
    print(f"  may create schemas           {can_create}")
    api_roles = q(
        "SELECT string_agg(rolname, ', ') FROM pg_roles WHERE rolname IN"
        " ('anon', 'authenticated', 'service_role', 'supabase_admin')"
    ).scalar()
    print(f"  Supabase roles present       {api_roles}")
    exposed = q(
        "SELECT coalesce((SELECT array_to_string(setconfig, ' ') FROM pg_db_role_setting"
        " s JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = 'authenticator' LIMIT 1),"
        " '(not readable)')"
    ).scalar()
    print(f"  Data API settings            {exposed}")
    print(f"  max_connections              {q('SHOW max_connections').scalar()}")
    ext = q(
        "SELECT string_agg(extname || ' ' || extversion, ', ' ORDER BY extname) FROM pg_extension"
    ).scalar()  # noqa: E501
    print(f"  extensions                   {ext}")

    print("\nTarget emptiness")
    schemas = q(
        "SELECT string_agg(nspname, ', ' ORDER BY nspname) FROM pg_namespace WHERE nspname"
        " NOT LIKE 'pg\\_%' AND nspname <> 'information_schema'"
    ).scalar()
    print(f"  schemas                      {schemas}")
    exists = q("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = :s)", s=SCHEMA).scalar()
    print(f"  schema '{SCHEMA}' exists      {exists}")
    public_tables = q(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')"
    ).scalar()
    print(f"  tables/views in 'public'     {public_tables}")
    conn.close()
    engine.dispose()

    if exists:
        stop.append(f"schema '{SCHEMA}' already exists in the target: not an empty database")
    if stop:
        print("\nSTOP:")
        print("\n".join(f"  - {s}" for s in stop))
        return 1
    print(
        "\nRESULT: expected project, schema 'invtrack' absent (empty target). Nothing was changed."
    )  # noqa: E501
    return 0


if __name__ == "__main__":
    sys.exit(main())

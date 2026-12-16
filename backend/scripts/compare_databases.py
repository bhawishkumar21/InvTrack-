"""Compare the InvTrack schema of two PostgreSQL databases (READ ONLY on both).

Used to prove a copy (e.g. the Docker database restored into Supabase Cloud) is complete
before anything else is done with it.

    set SOURCE_DATABASE_URL=postgresql+psycopg://...   (the original database)
    set TARGET_DATABASE_URL=postgresql+psycopg://...   (the copy)
    python -m uv run python scripts/compare_databases.py            # full comparison
    python -m uv run python scripts/compare_databases.py --counts   # row counts only

URLs come from environment variables (never command-line arguments) so passwords do not end up
in shell history or process lists; they are never printed.

Full comparison: tables and columns, exact row counts, a content checksum of every table,
constraints (primary / foreign / unique / check), indexes, triggers, functions, sequences,
row-level-security flags and the Alembic revision. On the target it also checks that Supabase's
public API roles (anon, authenticated) have no access to the schema.

`--counts` is for AFTER the copy was migrated to a newer revision (columns were added, so row
contents and schema legitimately differ): every table of the source must exist in the target
with the same number of rows.

Exit code 0 = identical (as checked), 1 = differences found (listed), 2 = cannot connect.
"""

import argparse
import os
import re
import sys
from typing import Any

from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import Connection

SCHEMA = "invtrack"
# Both sides use the SAME search_path: PostgreSQL leaves the schema name out of constraint and
# trigger definitions only for schemas on the path, so differing login defaults (role "invtrack"
# gets it via "$user", Supabase's "postgres" does not) would make identical objects print
# differently.
SEARCH_PATH = "invtrack, public"

QUERIES: dict[str, str] = {
    "columns": """
        SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '')
        FROM information_schema.columns WHERE table_schema = :s""",
    "constraints": """
        SELECT cl.relname, co.conname, co.contype, pg_get_constraintdef(co.oid)
        FROM pg_constraint co JOIN pg_class cl ON cl.oid = co.conrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace WHERE n.nspname = :s""",
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = :s",
    "triggers": """
        SELECT cl.relname, t.tgname, pg_get_triggerdef(t.oid)
        FROM pg_trigger t JOIN pg_class cl ON cl.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        WHERE n.nspname = :s AND NOT t.tgisinternal""",
    "functions": """
        SELECT p.proname, md5(pg_get_functiondef(p.oid))
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = :s""",
    "rls": """
        SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :s AND c.relkind = 'r'""",
}


def tables(conn: Connection) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = :s AND c.relkind = 'r' ORDER BY 1"
            ),
            {"s": SCHEMA},
        ).scalars()
    )


def count(conn: Connection, table: str) -> int:
    return int(conn.execute(text(f'SELECT count(*) FROM {SCHEMA}."{table}"')).scalar_one())


def checksum(conn: Connection, table: str) -> str:
    # Order-independent content hash: every row as text, sorted by bytes (COLLATE "C"), so the
    # result does not depend on each server's locale/collation library.
    return str(
        conn.execute(
            text(
                "SELECT coalesce(md5(string_agg(t::text, E'\\n'"
                " ORDER BY t::text COLLATE \"C\")), 'empty')"
                f' FROM {SCHEMA}."{table}" t'
            )
        ).scalar_one()
    )


def sequences(conn: Connection) -> set[tuple[Any, ...]]:
    rows = conn.execute(
        text("SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = :s"),
        {"s": SCHEMA},
    )
    return {tuple(r) for r in rows}


def revision(conn: Connection) -> str | None:
    try:
        return conn.execute(text(f"SELECT version_num FROM {SCHEMA}.alembic_version")).scalar()
    except Exception:
        conn.rollback()
        return None


def api_role_access(conn: Connection) -> list[str]:
    """Supabase API roles must have no access to the schema or its tables."""
    problems = []
    for role in ("anon", "authenticated"):
        exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role})
        if not exists.scalar():
            continue
        usage = conn.execute(
            text("SELECT has_schema_privilege(:r, :s, 'USAGE')"), {"r": role, "s": SCHEMA}
        ).scalar()
        if usage:
            problems.append(f"role {role} has USAGE on schema {SCHEMA}")
        granted = conn.execute(
            text(
                "SELECT count(*) FROM information_schema.role_table_grants"
                " WHERE grantee = :r AND table_schema = :s"
            ),
            {"r": role, "s": SCHEMA},
        ).scalar()
        if granted:
            problems.append(f"role {role} has {granted} table privileges in {SCHEMA}")
    return problems


def connect(var: str) -> Connection:
    url = os.environ.get(var, "").strip()
    if not url:
        print(f"{var} is not set.")
        raise SystemExit(2)
    u = make_url(url).set(drivername="postgresql+psycopg")
    if u.host and u.host.endswith(".supabase.com") or (u.host or "").endswith(".supabase.co"):
        # Cloud: TLS required even if the dashboard string has no sslmode.
        u = u.update_query_dict({"sslmode": u.query.get("sslmode") or "require"})
    try:
        engine = create_engine(
            u,
            connect_args={
                "connect_timeout": 15,
                "prepare_threshold": None,
                # Every transaction on this connection is read only: this script cannot write.
                "options": "-c default_transaction_read_only=on",
            },
        )
        conn = engine.connect()
        # Connection poolers (Supabase) may drop the startup option above: set it explicitly
        # (session state only) and refuse to continue unless the session is really read only.
        conn.execute(text(f"SET search_path TO {SEARCH_PATH}"))
        conn.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"))
        conn.commit()
        if conn.execute(text("SHOW transaction_read_only")).scalar() != "on":
            print(f"{var}: could not make the session read only; stopping.")
            raise SystemExit(2)
        if conn.execute(text("SHOW search_path")).scalar() != SEARCH_PATH:
            print(f"{var}: could not set search_path; stopping.")
            raise SystemExit(2)
        conn.rollback()
        return conn
    except SystemExit:
        raise
    except Exception as exc:
        print(f"Cannot connect using {var}: {type(exc).__name__}")
        raise SystemExit(2) from None


_CASTS = re.compile(r"::(character varying|text|varchar)(\[\])?")


def normalise(row: tuple[Any, ...]) -> tuple[Any, ...]:
    """PostgreSQL re-renders some definitions when a dump is restored, e.g.
    `ANY ((ARRAY['A'::character varying])::text[])` becomes
    `ANY (ARRAY[('A'::character varying)::text])`: the same rule, written differently. For the
    comparison, drop the redundant text casts, parentheses and spaces from the LAST column (the
    definition); every other column must still match exactly."""
    *head, definition = row
    flat = re.sub(r"[()\s]", "", _CASTS.sub("", str(definition)))
    return (*head, flat)


def diff(label: str, a: set[tuple[Any, ...]], b: set[tuple[Any, ...]], out: list[str]) -> None:
    for item in sorted(a - b, key=str):
        out.append(f"{label}: only in SOURCE: {item}")
    for item in sorted(b - a, key=str):
        out.append(f"{label}: only in TARGET: {item}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", action="store_true", help="row counts only (after an upgrade)")
    args = ap.parse_args()
    src, dst = connect("SOURCE_DATABASE_URL"), connect("TARGET_DATABASE_URL")
    problems: list[str] = []

    src_tables, dst_tables = tables(src), tables(dst)
    if not src_tables:
        print(f"SOURCE has no tables in schema {SCHEMA}.")
        return 1
    missing = sorted(set(src_tables) - set(dst_tables))
    problems += [f"table missing in TARGET: {t}" for t in missing]

    print(f"{'table':<34} {'source':>9} {'target':>9}  content")
    total = 0
    for t in src_tables:
        n_src = count(src, t)
        total += n_src
        if t in missing:
            print(f"{t:<34} {n_src:>9} {'-':>9}  MISSING")
            continue
        n_dst = count(dst, t)
        same = "-"
        if not args.counts:
            same = "same" if checksum(src, t) == checksum(dst, t) else "DIFFERENT"
            if same == "DIFFERENT":
                problems.append(f"content differs: {t}")
        if n_src != n_dst:
            problems.append(f"row count differs: {t}: source {n_src}, target {n_dst}")
        print(f"{t:<34} {n_src:>9} {n_dst:>9}  {same}")
    print(f"{'TOTAL rows (source)':<34} {total:>9}")

    if not args.counts:
        diff("table", set((t,) for t in src_tables), set((t,) for t in dst_tables), problems)
        for name, sql in QUERIES.items():
            a = {tuple(r) for r in src.execute(text(sql), {"s": SCHEMA})}
            b = {tuple(r) for r in dst.execute(text(sql), {"s": SCHEMA})}
            verdict = "same"
            if a != b and name in ("constraints", "indexes"):
                na, nb = {normalise(r) for r in a}, {normalise(r) for r in b}
                rendered = len(a - b)
                diff(name, na, nb, problems)
                if na == nb and len(na) == len(a) and len(nb) == len(b):
                    verdict = f"same ({rendered} re-rendered by PostgreSQL, equivalent)"
                else:
                    verdict = "DIFFERENT"
            elif a != b:
                diff(name, a, b, problems)
                verdict = "DIFFERENT"
            print(f"{name:<12} source {len(a):>5}  target {len(b):>5}  {verdict}")
        a_seq, b_seq = sequences(src), sequences(dst)
        diff("sequence", a_seq, b_seq, problems)
        print(f"{'sequences':<12} source {len(a_seq):>5}  target {len(b_seq):>5}")
        r_src, r_dst = revision(src), revision(dst)
        print(f"alembic      source {r_src}  target {r_dst}")
        if r_src != r_dst:
            problems.append(f"alembic revision differs: source {r_src}, target {r_dst}")
    else:
        print(f"alembic      source {revision(src)}  target {revision(dst)}")

    access = api_role_access(dst)
    problems += access
    print("api roles    " + ("NO access to the schema (ok)" if not access else "HAVE ACCESS"))

    if problems:
        print(f"\n{len(problems)} DIFFERENCE(S):")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("\nRESULT: IDENTICAL (as checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

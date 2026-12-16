"""Migrations vs code: seeded catalog matches app/core/permissions.py; models match schema."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.core.config import DB_SCHEMA
from app.core.permissions import DEFAULT_ROLES, PERMISSION_CATALOG, SUPER_ADMIN
from app.models import Base
from app.models.identity import Permission, Role
from app.models.master import ProductGrade


def test_permission_catalog_matches_database(db: Session) -> None:
    rows = {p.code: (p.category, p.description) for p in db.scalars(select(Permission))}
    assert rows == {p.value: v for p, v in PERMISSION_CATALOG.items()}


def test_default_roles_seeded_with_expected_permissions(db: Session) -> None:
    roles = {r.code: r for r in db.scalars(select(Role))}
    assert set(roles) == set(DEFAULT_ROLES)
    for code, (name, _, perms) in DEFAULT_ROLES.items():
        assert roles[code].name == name
        assert roles[code].is_system
        assert {p.code for p in roles[code].permissions} == {p.value for p in perms}, code
    assert {p.code for p in roles[SUPER_ADMIN].permissions} == {p.value for p in PERMISSION_CATALOG}


def test_initial_grades_seeded(db: Session) -> None:
    grades = {g.code: g for g in db.scalars(select(ProductGrade))}
    assert set(grades) == {"A", "B", "C", "REJECTED"}
    assert grades["REJECTED"].is_rejection and not grades["A"].is_rejection


def test_models_and_migrations_are_in_sync(migrated_engine: Engine) -> None:
    """If this fails, a model changed without a matching Alembic migration."""
    with migrated_engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn,
            opts={
                "include_schemas": True,
                "include_object": lambda obj, name, type_, *_: (
                    type_ != "table"
                    or (getattr(obj, "schema", None) == DB_SCHEMA and name != "alembic_version")
                ),
                "compare_type": True,
            },
        )
        diffs = compare_metadata(ctx, Base.metadata)
    assert diffs == []


def test_every_table_has_row_level_security(migrated_engine: Engine) -> None:
    """ADR-013: on Supabase, data is reachable only through FastAPI. Every application table
    keeps RLS on (with no policies), so Supabase's Data API roles can never read or change it
    even if the schema were exposed by mistake. Migration 0013 covered the 0009-0012 tables."""
    with migrated_engine.connect() as conn:
        missing = (
            conn.execute(
                text(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = :s AND c.relkind = 'r' AND NOT c.relrowsecurity"
                    " AND c.relname <> 'alembic_version' ORDER BY 1"
                ),
                {"s": DB_SCHEMA},
            )
            .scalars()
            .all()
        )
    assert missing == [], f"tables without ROW LEVEL SECURITY: {missing}"

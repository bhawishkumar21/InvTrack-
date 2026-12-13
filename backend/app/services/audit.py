"""Centralized audit logging. Call inside the same transaction as the change being audited."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.services.context import RequestMeta


class AuditAction(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DEACTIVATE = "DEACTIVATE"
    ACTIVATE = "ACTIVATE"
    DELETE = "DELETE"
    LOGIN = "LOGIN"
    LOGIN_FAILED = "LOGIN_FAILED"
    LOGOUT = "LOGOUT"
    TOKEN_REUSE_DETECTED = "TOKEN_REUSE_DETECTED"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    PASSWORD_RESET = "PASSWORD_RESET"
    # Document workflow (Phase 2+)
    SUBMIT = "SUBMIT"
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    #: Phase 7: a purchase order line priced above the last accepted dealer price after the
    #: increase was rejected (explicitly confirmed by the user).
    PRICE_OVERRIDE = "PRICE_OVERRIDE"
    REOPEN = "REOPEN"
    CANCEL = "CANCEL"
    VERIFY = "VERIFY"
    RETURN = "RETURN"
    REVERSE = "REVERSE"
    OVER_RECEIPT_APPROVED = "OVER_RECEIPT_APPROVED"
    # Quality & inventory (Phase 3+)
    COMPLETE = "COMPLETE"
    PUTAWAY = "PUTAWAY"
    DISPATCH = "DISPATCH"
    RECEIVE = "RECEIVE"
    APPLY = "APPLY"
    # Sales & outbound (Phase 5+)
    ALLOCATE = "ALLOCATE"
    RELEASE = "RELEASE"
    ASSIGN = "ASSIGN"
    PICK = "PICK"
    SCAN = "SCAN"
    EXCEPTION = "EXCEPTION"
    RESOLVE = "RESOLVE"
    SHORT_CLOSE = "SHORT_CLOSE"
    # Alerts (Phase 6)
    ACKNOWLEDGE = "ACKNOWLEDGE"
    DISMISS = "DISMISS"
    # Simplified stock system, Phase 5 (Stock In uses RECEIVE)
    ISSUE = "ISSUE"


# Never written to the audit log, whatever the entity.
_SENSITIVE = ("password", "token", "secret", "hash")
_SKIP = {"created_at", "updated_at", "version", "created_by", "updated_by"}


def _is_sensitive(key: str) -> bool:
    k = key.lower()
    return any(s in k for s in _SENSITIVE)


def to_jsonable(value: Any) -> Any:
    """JSON-safe copy. Decimals become strings so weights keep exact precision."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items() if not _is_sensitive(str(k))}
    if isinstance(value, list | tuple | set | frozenset):
        items = [to_jsonable(v) for v in value]
        return sorted(items, key=str) if isinstance(value, set | frozenset) else items
    return str(value)


def snapshot(entity: object) -> dict[str, Any]:
    """Column values of an ORM entity, minus sensitive and bookkeeping columns."""
    mapper = inspect(entity).mapper
    out: dict[str, Any] = {}
    for attr in mapper.column_attrs:
        key = attr.key
        if key in _SKIP or _is_sensitive(key):
            continue
        out[key] = to_jsonable(getattr(entity, key))
    return out


def diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Only the keys whose values changed."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}


def record(
    db: Session,
    *,
    action: AuditAction | str,
    entity_type: str,
    entity_id: object | None,
    actor_id: uuid.UUID | None,
    meta: RequestMeta,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditLog:
    log = AuditLog(
        action=str(action),
        entity_type=entity_type,
        entity_id=None if entity_id is None else str(entity_id),
        actor_user_id=actor_id,
        before=to_jsonable(before) if before else None,
        after=to_jsonable(after) if after else None,
        request_id=meta.request_id,
        ip=meta.ip,
        user_agent=(meta.user_agent or "")[:400] or None,
    )
    db.add(log)
    return log

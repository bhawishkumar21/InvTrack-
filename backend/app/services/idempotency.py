"""Idempotent execution of write requests.

Flow for a write with Idempotency-Key K:
  1. If a record for K exists: same user + same request -> replay stored response;
     different request body -> 422; different user -> 409.
  2. Otherwise run the service function (which flushes but does not commit), store the
     response under K, and commit both in ONE transaction.
  3. If two identical requests race, the loser hits the unique constraint on K, rolls back,
     and replays the winner's stored response.
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.idempotency import IdempotencyRecord
from app.services.context import Actor, RequestMeta
from app.services.errors import Conflict, Unprocessable, from_integrity_error


def request_fingerprint(method: str, path: str, body: bytes) -> str:
    try:
        canonical = json.dumps(json.loads(body or b"null"), sort_keys=True, separators=(",", ":"))
    except ValueError:
        canonical = body.decode("utf-8", "replace")
    return hashlib.sha256(f"{method} {path}\n{canonical}".encode()).hexdigest()


@dataclass
class WriteContext:
    db: Session
    actor: Actor
    meta: RequestMeta
    idempotency_key: uuid.UUID
    method: str
    path: str
    request_hash: str

    def _replay(self) -> Response | None:
        rec = self.db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.idempotency_key == self.idempotency_key
            )
        )
        if rec is None:
            return None
        if rec.user_id != self.actor.id:
            raise Conflict("This Idempotency-Key was already used by another user.")
        if rec.request_hash != self.request_hash:
            raise Unprocessable("This Idempotency-Key was already used for a different request.")
        if rec.response_status == 204:
            return Response(status_code=204, headers={"Idempotent-Replay": "true"})
        return JSONResponse(
            rec.response_body,
            status_code=rec.response_status,
            headers={"Idempotent-Replay": "true"},
        )

    def run(self, status_code: int, fn: Callable[[], BaseModel | None]) -> Response:
        replay = self._replay()
        if replay is not None:
            return replay
        try:
            result = fn()
            body: Any = None if result is None else jsonable_encoder(result)
            self.db.add(
                IdempotencyRecord(
                    idempotency_key=self.idempotency_key,
                    user_id=self.actor.id,
                    method=self.method,
                    path=self.path[:300],
                    request_hash=self.request_hash,
                    response_status=status_code,
                    response_body=body,
                )
            )
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None) or ""
            # The idempotency record itself, or a document that stores the request's key as
            # UNIQUE (e.g. uq_stock_issues_idempotency_key): an identical request won the race.
            if name.endswith("_idempotency_key"):
                replay = self._replay()
                if replay is not None:
                    return replay
            raise from_integrity_error(exc) from exc
        except Conflict:
            self.db.rollback()
            # An identical request (same key) may have committed while this one waited (e.g. on
            # a lock) and then found the work already done: answer with that request's result.
            replay = self._replay()
            if replay is not None:
                return replay
            raise
        except Exception:
            self.db.rollback()
            raise
        if status_code == 204:
            return Response(status_code=204)
        return JSONResponse(body, status_code=status_code)

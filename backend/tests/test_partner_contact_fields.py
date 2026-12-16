"""D-01 regression: optional Phone / Email on dealers (suppliers) and customers.

Omitted, null or blank values must be stored as empty (never a server error); a present value
keeps its format rules and a malformed one is rejected with a 422 that names the field.
"""

import re
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.schemas.common import PHONE_PATTERN
from tests.conftest import write_headers

API = "/api/v1"
PATHS = ["suppliers", "customers"]
EMPTY_VALUES = [None, "", "   "]


def _code() -> str:
    return f"C{uuid.uuid4().hex[:8].upper()}"


def _create(client: TestClient, h: dict[str, str], path: str, **kw: Any) -> Any:
    body = {"code": _code(), "name": f"Partner {uuid.uuid4().hex[:6]}", **kw}
    return client.post(f"{API}/{path}", json=body, headers=write_headers(h))


def _patch(client: TestClient, h: dict[str, str], path: str, item: dict[str, Any], **kw: Any) -> Any:  # fmt: skip
    body = {"version": item["version"], **kw}
    return client.patch(f"{API}/{path}/{item['id']}", json=body, headers=write_headers(h))


def _invalid_field(r: Any) -> set[str]:
    detail = r.json()["detail"]
    assert isinstance(detail, list), r.text
    return {str(e["loc"][-1]) for e in detail}


@pytest.mark.parametrize("path", PATHS)
def test_create_with_phone_and_email_omitted(client: TestClient, as_role: Any, path: str) -> None:
    r = _create(client, as_role("ADMIN"), path)
    assert r.status_code == 201, r.text
    assert r.json()["phone"] is None and r.json()["email"] is None


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("empty", EMPTY_VALUES)
def test_create_with_phone_and_email_empty(client: TestClient, as_role: Any, path: str, empty: str | None) -> None:  # fmt: skip
    # The dealer form sends null for an empty box; other clients may send "" or spaces.
    r = _create(client, as_role("ADMIN"), path, contact_person=empty, phone=empty, email=empty, address=empty)  # fmt: skip
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["phone"] is None and body["email"] is None and body["contact_person"] is None


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("empty", EMPTY_VALUES)
def test_patch_with_blank_values_clears_them(client: TestClient, as_role: Any, path: str, empty: str | None) -> None:  # fmt: skip
    h = as_role("ADMIN")
    item = _create(client, h, path, phone="+92 300 1234567", email="ops@farm.pk").json()
    r = _patch(client, h, path, item, name="Renamed partner", phone=empty, email=empty)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Renamed partner"
    assert body["phone"] is None and body["email"] is None
    got = client.get(f"{API}/{path}/{item['id']}", headers=h).json()
    assert got["phone"] is None and got["email"] is None


@pytest.mark.parametrize("path", PATHS)
def test_patch_without_contact_fields_keeps_them(client: TestClient, as_role: Any, path: str) -> None:  # fmt: skip
    h = as_role("ADMIN")
    item = _create(client, h, path, phone="021-111-222", email="sales@dealer.pk").json()
    r = _patch(client, h, path, item, name="Only the name")
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == "021-111-222" and r.json()["email"] == "sales@dealer.pk"


@pytest.mark.parametrize("path", PATHS)
def test_valid_phone_and_email_accepted_and_normalized(client: TestClient, as_role: Any, path: str) -> None:  # fmt: skip
    h = as_role("ADMIN")
    r = _create(client, h, path, phone="  +92 (300) 123-4567  ", email="  Ops@Farm.PK ")
    assert r.status_code == 201, r.text
    assert r.json()["phone"] == "+92 (300) 123-4567"
    assert r.json()["email"] == "ops@farm.pk"
    r = _patch(client, h, path, r.json(), phone="042.111.222", email="new@farm.pk")
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == "042.111.222" and r.json()["email"] == "new@farm.pk"


BAD_PHONES = ["abc", "12", "1" * 41, "+92 300 123456#"]
BAD_EMAILS = ["nope", "a@b", "two words@x.pk", f"{'a' * 250}@b.pk"]


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("phone", BAD_PHONES)
def test_invalid_phone_rejected(client: TestClient, as_role: Any, path: str, phone: str) -> None:
    h = as_role("ADMIN")
    r = _create(client, h, path, phone=phone)
    assert r.status_code == 422, r.text
    assert "phone" in _invalid_field(r)
    item = _create(client, h, path).json()
    r = _patch(client, h, path, item, phone=phone)
    assert r.status_code == 422, r.text
    assert "phone" in _invalid_field(r)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("email", BAD_EMAILS)
def test_invalid_email_rejected(client: TestClient, as_role: Any, path: str, email: str) -> None:
    h = as_role("ADMIN")
    r = _create(client, h, path, email=email)
    assert r.status_code == 422, r.text
    assert "email" in _invalid_field(r)
    item = _create(client, h, path).json()
    r = _patch(client, h, path, item, email=email)
    assert r.status_code == 422, r.text
    assert "email" in _invalid_field(r)


# ----------------------------------------------------------------------------- OpenAPI contract
@pytest.mark.parametrize("schema", ["PartnerCreate", "PartnerUpdate"])
def test_openapi_documents_phone_and_email_constraints(client: TestClient, schema: str) -> None:
    props = client.app.openapi()["components"]["schemas"][schema]["properties"]  # type: ignore[attr-defined]
    phone, email = props["phone"]["anyOf"], props["email"]["anyOf"]
    # The constraints are documented on the string branch, and null stays allowed.
    assert {"type": "string", "maxLength": 40, "pattern": PHONE_PATTERN} in phone
    assert {"type": "null"} in phone
    assert {"type": "string", "maxLength": 254} in email
    assert {"type": "null"} in email
    # Never on the field as a whole (that placement is what made None fail with a 500).
    assert "maxLength" not in props["phone"] and "pattern" not in props["phone"]
    assert "maxLength" not in props["email"]


@pytest.mark.parametrize("phone", ["+92 300 1234567", "042.111.222", "(021) 111-222", "123"])
def test_documented_phone_pattern_matches_accepted_values(client: TestClient, as_role: Any, phone: str) -> None:  # fmt: skip
    """The pattern a client reads from OpenAPI agrees with what the API accepts."""
    assert re.fullmatch(PHONE_PATTERN, phone)
    r = _create(client, as_role("ADMIN"), "suppliers", phone=phone)
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("phone", BAD_PHONES)
def test_documented_phone_pattern_rejects_bad_values(phone: str) -> None:
    assert len(phone) > 40 or not re.fullmatch(PHONE_PATTERN, phone)

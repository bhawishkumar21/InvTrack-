"""Product photo storage: the local folder and the Supabase Storage backend.

The Supabase backend is exercised against an in-memory imitation of the Storage REST API
(httpx.MockTransport), so these tests need no cloud account and never touch a real bucket.
"""

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.master import Product
from app.services import product_images
from app.services.media_storage import (
    LocalStorage,
    StorageUnavailable,
    SupabaseStorage,
    check_name,
    get_storage,
)
from tests.conftest import write_headers
from tests.test_product_images_barcodes import new_product, png_bytes

API = "/api/v1"
URL = "https://abcdefghijklmnop.supabase.co"


class FakeBucketApi:
    """Just enough of Supabase Storage's REST API: objects, bucket lookup / create."""

    def __init__(self, bucket: str = "product-media", *, public: bool = False) -> None:
        self.bucket = bucket
        self.public = public
        self.exists = False
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.requests: list[httpx.Request] = []
        self.fail: int | None = None  # force this HTTP status on every request
        self.down = False  # simulate a network failure

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.down:
            raise httpx.ConnectError("unreachable", request=req)
        if self.fail:
            return httpx.Response(self.fail, json={"message": "boom"})
        path = req.url.path.removeprefix("/storage/v1")
        obj = f"/object/{self.bucket}/"
        auth_obj = f"/object/authenticated/{self.bucket}/"
        if req.method == "POST" and path.startswith(obj):
            self.objects[path[len(obj) :]] = (req.content, req.headers["content-type"])
            return httpx.Response(200, json={"Key": path})
        if req.method == "GET" and path.startswith(auth_obj):
            hit = self.objects.get(path[len(auth_obj) :])
            if hit is None:
                return httpx.Response(
                    400, json={"error": "not_found", "message": "Object not found"}
                )
            return httpx.Response(200, content=hit[0], headers={"content-type": hit[1]})
        if req.method == "DELETE" and path == f"/object/{self.bucket}":
            for name in json.loads(req.content)["prefixes"]:
                self.objects.pop(name, None)
            return httpx.Response(200, json=[])
        if req.method == "GET" and path == f"/bucket/{self.bucket}":
            if not self.exists:
                return httpx.Response(404, json={"error": "not_found"})
            return httpx.Response(200, json={"id": self.bucket, "public": self.public})
        if req.method == "POST" and path == "/bucket":
            body = json.loads(req.content)
            assert body["public"] is False and body["allowed_mime_types"] == ["image/jpeg"]
            self.exists = True
            return httpx.Response(200, json={"name": body["name"]})
        return httpx.Response(418, json={"message": f"unexpected {req.method} {path}"})


def storage(api: FakeBucketApi, key: str = "sb_secret_test-key") -> SupabaseStorage:
    return SupabaseStorage(URL, key, api.bucket, transport=httpx.MockTransport(api))


# ------------------------------------------------------------------------ the two backends


def test_supabase_storage_round_trip_and_request_shape() -> None:
    api = FakeBucketApi()
    s = storage(api)
    s.put("products/abc.jpg", b"JPEGDATA", "image/jpeg")
    assert s.get("products/abc.jpg") == b"JPEGDATA"
    assert s.get("products/missing.jpg") is None  # 400 not_found means "no object"
    s.delete(["products/abc.jpg", "products/never-existed.jpg"])
    assert s.get("products/abc.jpg") is None
    up = api.requests[0]
    assert str(up.url) == f"{URL}/storage/v1/object/product-media/products/abc.jpg"
    assert up.headers["x-upsert"] == "true" and up.headers["content-type"] == "image/jpeg"
    # New-style secret key: apikey header only, never as a bearer token.
    assert up.headers["apikey"] == "sb_secret_test-key" and "authorization" not in up.headers
    # Downloads use the authenticated (private bucket) endpoint, never a public URL.
    assert "/object/authenticated/product-media/" in str(api.requests[1].url)


def test_legacy_service_role_key_is_also_sent_as_bearer() -> None:
    api = FakeBucketApi()
    storage(api, key="eyJhbGciOiJIUzI1NiJ9.legacy.jwt").put("products/a.jpg", b"x", "image/jpeg")
    h = api.requests[0].headers
    assert h["apikey"] == h["authorization"].removeprefix("Bearer ") == "eyJhbGciOiJIUzI1NiJ9.legacy.jwt"  # fmt: skip


@pytest.mark.parametrize("status", [401, 403, 500, 503])
def test_storage_errors_become_503_without_leaking_details(status: int) -> None:
    api = FakeBucketApi()
    api.fail = status
    s = storage(api)
    with pytest.raises(StorageUnavailable) as err:
        s.put("products/a.jpg", b"x", "image/jpeg")
    assert err.value.status_code == 503 and "sb_secret" not in str(err.value)
    with pytest.raises(StorageUnavailable):
        s.get("products/a.jpg")


def test_unreachable_storage_is_503() -> None:
    api = FakeBucketApi()
    api.down = True
    with pytest.raises(StorageUnavailable):
        storage(api).get("products/a.jpg")


def test_bucket_setup_creates_private_bucket_and_refuses_public_one() -> None:
    api = FakeBucketApi()
    s = storage(api)
    assert s.ensure_private_bucket(file_size_limit=5_000_000) == "created"
    assert s.ensure_private_bucket(file_size_limit=5_000_000) == "exists"
    public = FakeBucketApi(public=True)
    public.exists = True
    with pytest.raises(StorageUnavailable, match="PUBLIC"):
        storage(public).ensure_private_bucket(file_size_limit=5_000_000)


@pytest.mark.parametrize(
    "bad", ["../etc/passwd", "products/../../x", "/abs.jpg", "products/", "Products/A.jpg", "x"]
)
def test_object_names_are_validated(bad: str) -> None:
    with pytest.raises(ValueError):
        check_name(bad)


def test_local_storage_round_trip(tmp_path: Any) -> None:
    s = LocalStorage(tmp_path)
    s.put("products/k.jpg", b"abc", "image/jpeg")
    assert (tmp_path / "products" / "k.jpg").read_bytes() == b"abc"
    assert s.get("products/k.jpg") == b"abc" and s.get("products/none.jpg") is None
    s.delete(["products/k.jpg", "products/none.jpg"])
    assert s.get("products/k.jpg") is None
    assert [p.name for p in (tmp_path / "products").iterdir()] == []  # no temp files left


def test_backend_is_chosen_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    assert isinstance(get_storage(), LocalStorage)  # default: development / tests
    monkeypatch.setenv("MEDIA_STORAGE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", URL)
    get_settings.cache_clear()
    with pytest.raises(StorageUnavailable, match="not configured"):
        get_storage()
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_secret_x")
    get_settings.cache_clear()
    assert isinstance(get_storage(), SupabaseStorage)


# ------------------------------------------------- the product photo API on Supabase Storage


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBucketApi]:
    api = FakeBucketApi()
    s = storage(api)
    monkeypatch.setattr(product_images, "get_storage", lambda: s)
    yield api


@pytest.fixture
def admin(as_role: Any) -> dict[str, str]:
    return dict(as_role("SUPER_ADMIN", all_warehouses=True))


def put_image(client: TestClient, h: dict[str, str], pid: str, data: bytes) -> Any:
    return client.put(f"{API}/products/{pid}/image", content=data,
                      headers=write_headers(h) | {"Content-Type": "image/png"})  # fmt: skip


def test_photo_upload_view_replace_delete_on_supabase(
    client: TestClient, admin: dict[str, str], bucket: FakeBucketApi, as_role: Any
) -> None:
    p = new_product(client, admin)
    r = put_image(client, admin, p["id"], png_bytes())
    assert r.status_code == 200, r.text
    key = r.json()["image_key"]
    assert set(bucket.objects) == {f"products/{key}.jpg", f"products/{key}-thumb.jpg"}
    assert all(ct == "image/jpeg" for _, ct in bucket.objects.values())

    # Served by the API after the normal permission check, straight from the private bucket.
    staff = as_role("WAREHOUSE_STAFF")
    for size in ("full", "thumb"):
        g = client.get(f"{API}/products/{p['id']}/image", params={"size": size}, headers=staff)
        assert g.status_code == 200 and g.content == bucket.objects[
            f"products/{key}{'-thumb' if size == 'thumb' else ''}.jpg"][0]  # fmt: skip
    assert client.get(f"{API}/products/{p['id']}/image").status_code == 401  # signed out

    # Replacing stores the new pair and removes the old one.
    r2 = put_image(client, admin, p["id"], png_bytes((800, 800)))
    key2 = r2.json()["image_key"]
    assert key2 != key
    assert set(bucket.objects) == {f"products/{key2}.jpg", f"products/{key2}-thumb.jpg"}

    # Deleting removes the files and the reference.
    d = client.delete(f"{API}/products/{p['id']}/image", headers=write_headers(admin))
    assert d.status_code == 200 and d.json()["image_key"] is None
    assert bucket.objects == {}


def test_storage_outage_on_upload_changes_nothing(
    client: TestClient, admin: dict[str, str], bucket: FakeBucketApi, db: Session
) -> None:
    p = new_product(client, admin)
    bucket.fail = 503
    r = put_image(client, admin, p["id"], png_bytes())
    assert r.status_code == 503, r.text
    assert r.json()["code"] == "storage_unavailable"
    db.expire_all()
    assert db.scalar(select(Product.image_key).where(Product.id == uuid.UUID(p["id"]))) is None
    bucket.fail = None
    assert put_image(client, admin, p["id"], png_bytes()).status_code == 200  # retry works


def test_missing_photo_file_is_404_not_500(
    client: TestClient, admin: dict[str, str], bucket: FakeBucketApi
) -> None:
    p = new_product(client, admin)
    key = put_image(client, admin, p["id"], png_bytes()).json()["image_key"]
    bucket.objects.pop(f"products/{key}.jpg")
    g = client.get(f"{API}/products/{p['id']}/image", headers=admin)
    assert g.status_code == 404 and "missing" in g.json()["detail"]


# ------------------------------------------------------------- one-time copy of old photos


def test_copy_old_photos_into_bucket_verified_and_rerunnable(
    client: TestClient, admin: dict[str, str], db: Session, tmp_path: Any
) -> None:
    from app.services.media_copy import copy_product_media

    # Two products with photos in the OLD local folder (as in the Docker media volume).
    old = LocalStorage(tmp_path / "old-media")
    keys = []
    for _ in range(2):
        p = new_product(client, admin)
        r = put_image(client, admin, p["id"], png_bytes())  # default backend: local MEDIA_DIR
        keys.append(r.json()["image_key"])
    current = get_storage()
    for k in keys:
        for suffix in ("", "-thumb"):
            name = f"products/{k}{suffix}.jpg"
            data = current.get(name)
            assert data is not None
            old.put(name, data, "image/jpeg")
    # One product whose files were lost from the old folder.
    lost = new_product(client, admin)
    lost_key = put_image(client, admin, lost["id"], png_bytes()).json()["image_key"]
    db.expire_all()

    api = FakeBucketApi()
    target = storage(api)
    mine = {f"products/{k}{s}.jpg" for k in keys for s in ("", "-thumb")}
    lost_files = {f"products/{lost_key}.jpg", f"products/{lost_key}-thumb.jpg"}
    dry = copy_product_media(db, old, target, dry_run=True)
    assert api.objects == {} and mine <= set(dry.copied)  # dry run uploads nothing

    report = copy_product_media(db, old, target)
    assert mine <= set(report.copied)
    assert lost_files <= set(report.missing_in_source)
    assert not report.ok  # missing files are a problem, never silently skipped
    for k in keys:
        assert api.objects[f"products/{k}.jpg"][0] == old.get(f"products/{k}.jpg")

    again = copy_product_media(db, old, target)  # e.g. after an interruption
    assert not mine & set(again.copied) and mine <= set(again.already_present)

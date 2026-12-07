import pytest
from fakes import FakeClient

from app.storage import CACHE_CONTROL, Storage, StorageNotConfigured, get_storage


def test_upload_sets_public_and_cache_headers():
    c = FakeClient()
    Storage(c, "b", "https://cdn.example").upload("albums/x/1/800.webp", b"d", "image/webp")
    o = c.objects["albums/x/1/800.webp"]
    assert o["ACL"] == "public-read"
    assert o["CacheControl"] == CACHE_CONTROL
    assert o["ContentType"] == "image/webp"


def test_prefix_applied_to_key_and_url():
    c = FakeClient()
    s = Storage(c, "b", "https://cdn.example/", prefix="dev")
    s.upload("a/1.webp", b"d", "image/webp")
    assert "dev/a/1.webp" in c.objects
    assert s.public_url("a/1.webp") == "https://cdn.example/dev/a/1.webp"


def test_public_url_quotes_special_chars():
    assert Storage(FakeClient(), "b", "https://c").public_url("a b/é.webp") == (
        "https://c/a%20b/%C3%A9.webp"
    )


def test_delete_prefix_only_removes_that_prefix():
    c = FakeClient(["albums/x/1/a.webp", "albums/x/2/a.webp", "albums/xy/1/a.webp"])
    assert Storage(c, "b", "https://c").delete_prefix("albums/x") == 2
    assert list(c.objects) == ["albums/xy/1/a.webp"]


def test_delete_prefix_refuses_empty():
    with pytest.raises(ValueError):
        Storage(FakeClient(), "b", "https://c").delete_prefix("/")


def test_get_storage_requires_config(app):
    with app.app_context(), pytest.raises(StorageNotConfigured):
        get_storage()


def test_a_file_on_disk_is_uploaded_public_with_its_headers_and_the_prefix(tmp_path):
    f = tmp_path / "big.zip"
    f.write_bytes(b"zipdata" * 1000)
    c = FakeClient()
    Storage(c, "b", "https://cdn.example", prefix="dev").upload_file(
        "zips/a-x.zip", f, "application/zip", content_disposition='attachment; filename="a.zip"')
    o = c.objects["dev/zips/a-x.zip"]
    assert o["Body"] == b"zipdata" * 1000 and o["ACL"] == "public-read" and o["ContentType"] == "application/zip"
    assert o["CacheControl"] == CACHE_CONTROL and o["ContentDisposition"] == 'attachment; filename="a.zip"'


def test_download_returns_the_bytes_of_the_prefixed_key():
    c = FakeClient()
    s = Storage(c, "b", "https://cdn.example", prefix="dev")
    s.upload("a/1.jpg", b"jpegbytes", "image/jpeg")
    assert s.download("a/1.jpg") == b"jpegbytes"

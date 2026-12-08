"""What browsers may cache: the build's hashed files for good, other static files
until they change, and nothing holding the queue."""

import pytest

from tests.conftest import COURSE, log_in


@pytest.fixture()
def static_files(app, tmp_path, monkeypatch):
    """A static folder with a build's hashed file and an unhashed one."""
    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "assets" / "main-abc123.js").write_text("console.log(1);")
    (tmp_path / "dist" / ".vite").mkdir()
    (tmp_path / "dist" / ".vite" / "manifest.json").write_text("{}")
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "logo.svg").write_text("<svg></svg>")
    monkeypatch.setattr(app, "static_folder", str(tmp_path))
    return tmp_path


def test_the_builds_hashed_files_are_cached_for_good(client, static_files):
    response = client.get("/static/dist/assets/main-abc123.js")
    assert response.status_code == 200
    cache = response.cache_control
    assert cache.private and cache.immutable and not cache.public
    assert cache.max_age == 365 * 24 * 60 * 60
    assert not cache.no_store and not cache.no_cache
    assert response.headers.getlist("Cache-Control") == [response.headers["Cache-Control"]]


def test_a_signed_in_persons_session_cookie_isnt_cached_for_others(client, static_files):
    log_in(client)
    response = client.get("/static/dist/assets/main-abc123.js")
    # The session cookie may come with it, so no shared cache may keep it.
    assert response.cache_control.private and not response.cache_control.public


def test_a_file_cache_age_doesnt_make_hashed_files_public(app, client, static_files, monkeypatch):
    monkeypatch.setitem(app.config, "SEND_FILE_MAX_AGE_DEFAULT", 3600)
    response = client.get("/static/dist/assets/main-abc123.js")
    assert response.cache_control.private and not response.cache_control.public
    assert response.cache_control.max_age == 365 * 24 * 60 * 60
    assert "Expires" not in response.headers


def test_part_of_a_hashed_file_is_cached_for_good_too(client, static_files):
    response = client.get("/static/dist/assets/main-abc123.js", headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.cache_control.immutable and not response.cache_control.no_store


def test_a_path_out_of_the_hashed_files_isnt_cached_for_good(client, static_files):
    response = client.get("/static/dist/assets/../.vite/manifest.json")
    assert response.status_code == 200
    assert response.cache_control.no_cache and not response.cache_control.max_age


def test_a_hashed_file_checked_again_is_still_cached_for_good(client, static_files):
    etag = client.get("/static/dist/assets/main-abc123.js").headers["ETag"]
    response = client.get("/static/dist/assets/main-abc123.js", headers={"If-None-Match": etag})
    assert response.status_code == 304
    assert response.cache_control.immutable


@pytest.mark.parametrize("path", ["/static/img/logo.svg", "/static/dist/.vite/manifest.json"])
def test_other_static_files_are_checked_for_changes(client, static_files, path):
    response = client.get(path)
    assert response.status_code == 200
    cache = response.cache_control
    assert cache.no_cache and not cache.no_store and not cache.max_age
    # So an unchanged one isn't downloaded again.
    assert client.get(path, headers={"If-None-Match": response.headers["ETag"]}).status_code == 304


def test_a_missing_static_file_isnt_cached(client, static_files):
    response = client.get("/static/dist/assets/main-gone.js")
    assert response.status_code == 404
    assert response.cache_control.no_store
    assert not response.cache_control.max_age


def test_pages_and_the_api_arent_cached(client):
    log_in(client)
    for response in (
        client.get(COURSE + "/"),
        client.post(COURSE + "/api/connect", json={"url": "http://localhost/"}),
        client.get("/health"),
    ):
        assert response.cache_control.no_store
        assert not response.cache_control.public and not response.cache_control.max_age

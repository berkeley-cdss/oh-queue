"""Every response has security headers, and the course page's inline script its nonce."""

import re

import pytest

from tests.conftest import COURSE, log_in
from tests.test_vite import manifest  # noqa: F401 (a fixture)


def policy(response):
    """The Content-Security-Policy, as {directive: [sources]}."""
    return {name: sources for name, *sources in
            (directive.split() for directive in response.headers["Content-Security-Policy"].split(";"))}


@pytest.mark.parametrize("path", ["/", "/health", "/static/img/ding.mp3", "/no-such-page"])
def test_every_response_has_them(client, path):
    response = client.get(path)
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    csp = policy(response)
    assert csp["default-src"] == ["'self'"]
    assert csp["frame-ancestors"] == ["'none'"]
    assert csp["object-src"] == ["'none'"]
    # A form sent after sign-in expires is redirected to bCourses and CalNet.
    assert "form-action" not in csp
    # No HSTS in development, where the site is http.
    assert "Strict-Transport-Security" not in response.headers


def test_no_hsts_when_env_is_unset(client, monkeypatch):
    monkeypatch.setitem(client.application.config, "ENV", "")
    response = client.get("/")
    assert "Strict-Transport-Security" not in response.headers


def test_api_responses_have_them(client):
    log_in(client)
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert policy(response)["frame-ancestors"] == ["'none'"]


def test_the_course_pages_inline_script_has_this_responses_nonce(client, manifest):  # noqa: F811
    log_in(client)
    nonces = []
    for _ in range(2):
        response = client.get(COURSE + "/")
        page = response.get_data(as_text=True)
        nonce = re.search(r'<script nonce="([^"]+)">\s*window.courseName', page).group(1)
        assert policy(response)["script-src"] == ["'self'", f"'nonce-{nonce}'"]
        # Only the site's own styles: no 'unsafe-inline'.
        assert policy(response)["style-src"] == ["'self'"]
        nonces.append(nonce)
    assert nonces[0] != nonces[1]


def test_pages_without_inline_scripts_have_no_nonce(client, manifest):  # noqa: F811
    assert policy(client.get("/"))["script-src"] == ["'self'"]
    # Not even after a page with one, in the same app context.
    log_in(client)
    with client.application.app_context():
        assert "'nonce-" in " ".join(policy(client.get(COURSE + "/"))["script-src"])
        assert policy(client.get("/"))["script-src"] == ["'self'"]


def test_images_may_come_from_https_for_staff_markdown(client):
    assert policy(client.get("/"))["img-src"] == ["'self'", "data:", "https:"]


def test_the_vite_dev_server_is_allowed_in_development(client, manifest, monkeypatch):  # noqa: F811
    monkeypatch.setenv("VITE_DEV_SERVER", "http://localhost:5173/")
    log_in(client)
    response = client.get(COURSE + "/")
    page = response.get_data(as_text=True)
    csp = policy(response)
    # The fast refresh preamble is inline, so it needs the nonce too.
    nonce = re.search(r'<script type="module" nonce="([^"]+)">\s*import RefreshRuntime', page).group(1)
    assert csp["script-src"] == ["'self'", "http://localhost:5173", f"'nonce-{nonce}'"]
    assert f'<script nonce="{nonce}">' in page
    assert csp["style-src"] == ["'self'", "http://localhost:5173", "'unsafe-inline'"]
    assert csp["connect-src"] == ["'self'", "http://localhost:5173", "ws://localhost:5173"]


def test_never_the_vite_dev_server_in_production(client, monkeypatch):
    monkeypatch.setenv("VITE_DEV_SERVER", "http://localhost:5173")
    monkeypatch.setitem(client.application.config, "ENV", "prod")
    response = client.get("/")
    assert "localhost:5173" not in response.headers["Content-Security-Policy"]
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"

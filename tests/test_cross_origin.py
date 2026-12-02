"""Posts that another site made a signed-in browser send are refused, as in
sections, and posts from the queue's own pages still work."""

import pytest

from oh_queue.models import Offering, Ticket, db
from tests.conftest import COURSE, canvas_sign_in, log_in, role
from tests.test_api_keys import create_key, sudo
from tests.test_login import current_user

# The test client's requests go to http://localhost.
SAME_ORIGIN = "http://localhost"
# Same site, once the queue is on a berkeley.edu subdomain, so SameSite=Lax cookies are sent.
OTHER_SUBDOMAIN = "https://evil.berkeley.edu"

FORGED = [
    {"Sec-Fetch-Site": "same-site", "Origin": OTHER_SUBDOMAIN},
    {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
    # Browsers that send Origin but not Sec-Fetch-Site
    {"Origin": OTHER_SUBDOMAIN},
    {"Origin": "https://localhost"},  # another scheme is another origin
    {"Origin": "null"},  # e.g. from a sandboxed iframe
]
GENUINE = [
    {"Sec-Fetch-Site": "same-origin", "Origin": SAME_ORIGIN},
    {"Origin": SAME_ORIGIN},  # browsers that don't send Sec-Fetch-Site, e.g. Safari before 16.4
    # Sec-Fetch-Site decides when it's sent; "none" is a request the user made directly.
    {"Sec-Fetch-Site": "same-origin", "Origin": "https://evil.example"},
    {"Sec-Fetch-Site": "none"},
]


def assert_refused(response):
    assert response.status_code == 403
    assert "came from another website" in response.get_data(as_text=True)


def connect(client, headers):
    return client.post(COURSE + "/api/connect", json={"url": "http://localhost/"}, headers=headers)


@pytest.fixture()
def admin(client):
    """An admin of CS 61A who can also import Data 8 (Canvas course 202)."""
    canvas_sign_in(client, "admin@example.edu", {
        "101": role(is_staff=True, is_admin=True),
        "202": role(is_staff=True, is_admin=True, name="DATA C8 - LEC 001", code="DATA C8"),
    })
    assert client.get(COURSE + "/").status_code == 200
    return client


def offering_ids(app):
    with app.app_context():
        return {o.canvas_id for o in Offering.query.filter(Offering.hidden.is_(False))}


@pytest.mark.parametrize("headers", FORGED)
def test_cross_origin_form_posts_are_refused(app, admin, headers):
    assert_refused(admin.post(COURSE + "/remove", headers=headers))
    assert_refused(admin.post("/offerings/new", data={"offerings": ["202"]}, headers=headers))
    assert offering_ids(app) == {101}
    assert_refused(admin.post("/logout/", headers=headers))
    assert current_user(admin) is not None
    assert_refused(admin.post("/dev_login/", data={"user_id": "123456"}, headers=headers))
    assert current_user(admin)["name"] == "Admin"


@pytest.mark.parametrize("headers", FORGED)
def test_cross_origin_api_calls_are_refused(app, client, headers):
    log_in(client, "student@example.edu", is_staff=False)
    response = connect(client, headers)
    assert response.status_code == 403
    assert "came from another website" in response.get_json()["message"]
    response = client.post(COURSE + "/api/create", json={"question": "1", "description": ""}, headers=headers)
    assert response.status_code == 403
    with app.app_context():
        assert db.session.query(Ticket).count() == 0


@pytest.mark.parametrize("headers", GENUINE)
def test_same_origin_posts_work(app, admin, headers):
    assert connect(admin, headers).status_code == 200
    admin.post("/offerings/new", data={"offerings": ["202"]}, headers=headers)
    assert offering_ids(app) == {101, 202}
    admin.post("/offerings/202/remove", headers=headers)
    assert offering_ids(app) == {101}
    assert admin.post("/logout/", headers=headers).status_code == 302


def test_origin_matches_behind_cloud_run(client):
    # Cloud Run terminates TLS and says so in X-Forwarded-Proto, which ProxyFix trusts, so a
    # browser without Sec-Fetch-Site sends an https Origin to what Flask sees as an http request.
    log_in(client)
    response = connect(client, {"X-Forwarded-Proto": "https", "Origin": "https://localhost"})
    assert response.status_code == 200


def test_requests_without_browser_headers_work(client):
    # Not from a browser, so there's no borrowed cookie: scripts with an API key, and the other tests.
    log_in(client, "admin@example.edu", is_staff=True)
    key = create_key(client)
    assert sudo(client, "get_locations", key).get_json()["success"]


def test_cross_origin_gets_are_not_refused(client):
    # Links from other sites, e.g. Canvas's redirect back after login, are GETs.
    log_in(client)
    response = client.get(COURSE + "/", headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
    assert response.status_code == 200

"""Course admins' API keys, and the ticket, location and assignment data scripts
can get with one, as in sections."""

import datetime
import time
import zlib

import pytest

from oh_queue.api_keys import FailureLimiter, hash_key
from oh_queue.models import ApiKey, Assignment, Location, Offering, Ticket, TicketStatus, User, db
from tests.conftest import COURSE, canvas_sign_in, log_in, role

DAY = 24 * 60 * 60
# 2026-09-01T00:00:00Z
SEPT_1 = 1788220800


def api(client, name, payload=None):
    return client.post(f"{COURSE}/api/{name}", json=payload or {}).get_json()["action"]


def sudo(client, name, key, course=COURSE, **body):
    headers = {"Authorization": f"Bearer {key}"} if key is not None else {}
    return client.post(f"{course}/api/sudo/{name}", json=body, headers=headers)


@pytest.fixture()
def admin(client):
    log_in(client, "admin@example.edu", "Admin Person", is_staff=True)
    return client


def create_key(client, name="Data 100 weekly stats"):
    response = api(client, "create_api_key", {"name": name})
    assert "key" in response, response
    return response["key"]


def set_synced(app, email, ago):
    with app.app_context():
        user = User.query.filter_by(email=email).one()
        user.canvas_synced_at = int(time.time()) - ago
        db.session.commit()


def test_admins_create_keys_shown_once_and_stored_hashed(app, admin):
    response = api(admin, "create_api_key", {"name": "  Weekly stats "})
    key = response["key"]
    assert key.startswith("ohqueue_")
    [listed] = response["keys"]
    assert (listed["name"], listed["hint"], listed["owner"]["email"], listed["isMine"]) == \
        ("Weekly stats", key[-4:], "admin@example.edu", True)
    assert "key" not in listed
    with app.app_context():
        assert ApiKey.query.one().key_hash == hash_key(key)
    assert api(admin, "list_api_keys") == {"keys": response["keys"], "roleMaxAge": 7 * DAY}
    for name in (" ", None, "x" * 256):
        assert "messages" in api(admin, "create_api_key", {"name": name})


def test_staff_who_are_not_admins_and_students_cannot_manage_keys(app, client):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, canvas_user_id=7)
    assert client.get(COURSE + "/").status_code == 200
    for name, payload in (("list_api_keys", None), ("create_api_key", {"name": "x"})):
        assert "permission" in str(api(client, name, payload))
    student = app.test_client()
    log_in(student, "student@example.edu", is_staff=False)
    assert "permission" in str(api(student, "create_api_key", {"name": "x"}))
    with app.app_context():
        assert ApiKey.query.count() == 0


def test_only_admins_are_told_they_are(app, admin):
    def current_user(client):
        response = client.post(f"{COURSE}/api/connect", json={"url": "/"}).get_json()
        return dict(response["updates"])["state"]["current_user"]

    assert current_user(admin)["isAdmin"] is True
    student = app.test_client()
    log_in(student, "student@example.edu", is_staff=False)
    assert current_user(student)["isAdmin"] is False


def test_a_key_gets_the_courses_data_and_is_logged(app, admin, caplog):
    key = create_key(admin)
    with app.app_context():
        db.session.add_all([
            Assignment(name="Hog", visible=True, course="cs61a"),
            Assignment(name="Cats", visible=False, course="cs61a"),
            Location(name="Cory", visible=True, online=False, link="", course="cs61a"),
            Assignment(name="Other course's", visible=True, course="data8"),
        ])
        db.session.commit()

    with caplog.at_level("INFO", "oh_queue.api_keys"):
        body = sudo(admin, "get_assignments", key, args={}).get_json()
    assert body["success"], body
    assert [(a["name"], a["visible"], a["course"]) for a in body["data"]] == [
        ("Hog", True, "cs61a"), ("Cats", False, "cs61a")]
    assert "called get_assignments" in caplog.text and "admin@example.edu" in caplog.text
    with app.app_context():
        assert ApiKey.query.one().last_used_at is not None

    # No args at all is fine too.
    [location] = sudo(admin, "get_locations", key).get_json()["data"]
    assert {k: location[k] for k in ("name", "online", "link", "visible")} == \
        {"name": "Cory", "online": False, "link": "", "visible": True}


def make_ticket(app, created, course="cs61a", status=TicketStatus.resolved):
    with app.app_context():
        assignment = Assignment.query.filter_by(course=course).first()
        location = Location.query.filter_by(course=course).first()
        if assignment is None:
            assignment = Assignment(name="Hog", visible=True, course=course)
            location = Location(name="Cory", visible=True, online=False, link="", course=course)
            db.session.add_all([assignment, location])
            db.session.flush()
        user = User.query.first()
        ticket = Ticket(status=status, user_id=user.id, assignment_id=assignment.id,
                        location_id=location.id, question="Q3", description="stuck", course=course,
                        created=datetime.datetime.fromtimestamp(created, datetime.UTC).replace(tzinfo=None))
        db.session.add(ticket)
        db.session.commit()
        return ticket.id


def test_get_tickets_returns_rows_created_in_the_range(app, admin):
    key = create_key(admin)
    before = make_ticket(app, SEPT_1 - 1)
    first = make_ticket(app, SEPT_1, status=TicketStatus.deleted)
    last = make_ticket(app, SEPT_1 + 7 * DAY - 1)
    make_ticket(app, SEPT_1 + 7 * DAY)
    make_ticket(app, SEPT_1 + DAY, course="data8")

    body = sudo(admin, "get_tickets", key, args={"start_time": SEPT_1, "end_time": SEPT_1 + 7 * DAY}).get_json()
    assert body["success"], body
    assert [t["id"] for t in body["data"]] == [first, last]
    ticket = body["data"][0]
    assert ticket["created"] == "2026-09-01T00:00:00+00:00"
    assert (ticket["status"], ticket["question"], ticket["description"], ticket["course"]) == \
        ("deleted", "Q3", "stuck", "cs61a")
    assert before not in [t["id"] for t in body["data"]]


@pytest.mark.parametrize("args, message", [
    ({"start_time": SEPT_1, "end_time": SEPT_1 + 32 * DAY}, "at most 31 days"),
    ({"start_time": SEPT_1, "end_time": SEPT_1}, "must be after"),
    ({"start_time": "yesterday", "end_time": SEPT_1}, "start_time must be a Unix time"),
    ({"start_time": True, "end_time": SEPT_1}, "start_time must be a Unix time"),
    ({"start_time": SEPT_1, "end_time": 10 ** 20}, "end_time must be a Unix time"),
    ({"start_time": SEPT_1, "end_time": float("inf")}, "end_time must be a Unix time"),
])
def test_get_tickets_refuses_bad_ranges(app, admin, args, message):
    key = create_key(admin)
    body = sudo(admin, "get_tickets", key, args=args).get_json()
    assert not body["success"] and message in body["message"], body


def test_bad_bodies_are_refused(app, admin, caplog):
    key = create_key(admin)
    for body, message in ((None, "JSON object"), ({"args": []}, "JSON object"),
                          ({"args": {"start_time": 1}}, "start_time, end_time")):
        with caplog.at_level("INFO", "oh_queue.api_keys"):
            caplog.clear()
            response = admin.post(f"{COURSE}/api/sudo/get_tickets", json=body,
                                  headers={"Authorization": f"Bearer {key}"})
        assert response.status_code == 400
        assert message in response.get_json()["message"] and response.get_json()["success"] is False
        # Refused, but still logged with the key that made it.
        assert "admin@example.edu" in caplog.text and message in caplog.text


def test_missing_or_wrong_keys_are_refused(app, admin):
    create_key(admin)
    for key in (None, "", "ohqueue_wrong"):
        response = sudo(app.test_client(), "get_locations", key)
        assert response.status_code == 401
        assert response.get_json()["success"] is False


def test_a_key_works_only_in_its_own_course(app, admin):
    key = create_key(admin)
    with app.app_context():
        db.session.add(Offering(canvas_id=202, key="data8", name="DATA C8", code="DATA C8"))
        db.session.commit()
    response = sudo(admin, "get_locations", key, course="/offerings/202")
    assert response.status_code == 401
    assert "isn't valid for this course" in response.get_json()["message"]


def test_keys_can_only_call_the_data_functions(app, admin):
    key = create_key(admin)
    for name in ("list_api_keys", "create_api_key", "next"):
        assert sudo(admin, name, key).status_code in (404, 405)


def test_keys_stop_working_when_the_owners_roles_are_stale(app, admin):
    key = create_key(admin)
    set_synced(app, "admin@example.edu", ago=8 * DAY)
    response = sudo(admin, "get_locations", key)
    assert response.status_code == 403
    assert "needs to sign in to the queue again" in response.get_json()["message"]
    # Signing in again starts it working.
    log_in(admin, "admin@example.edu", "Admin Person", is_staff=True)
    assert sudo(admin, "get_locations", key).status_code == 200


def test_keys_stop_working_when_the_owner_is_no_longer_an_admin(app, admin):
    key = create_key(admin)
    canvas_sign_in(admin, "admin@example.edu", {"101": role(is_staff=True)},
                   canvas_user_id=zlib.crc32(b"admin@example.edu"))
    response = sudo(admin, "get_locations", key)
    assert response.status_code == 403
    assert "no longer an admin" in response.get_json()["message"]


def test_revoking_and_rotating(app, admin):
    key = create_key(admin)
    [listed] = api(admin, "list_api_keys")["keys"]
    rotated = api(admin, "rotate_api_key", {"key_id": listed["id"]})
    assert [k["name"] for k in rotated["keys"]] == ["Data 100 weekly stats"]
    assert sudo(admin, "get_locations", key).status_code == 401
    assert sudo(admin, "get_locations", rotated["key"]).status_code == 200

    new_id = rotated["keys"][0]["id"]
    assert api(admin, "revoke_api_key", {"key_id": new_id})["keys"] == []
    assert sudo(admin, "get_locations", rotated["key"]).status_code == 401
    assert "already revoked" in str(api(admin, "revoke_api_key", {"key_id": new_id}))


def test_admins_revoke_but_cannot_rotate_others_keys(app, admin):
    other = app.test_client()
    log_in(other, "other-admin@example.edu", "Other Admin", is_staff=True)
    create_key(other, "Theirs")
    [listed] = api(admin, "list_api_keys")["keys"]
    assert not listed["isMine"]
    assert "only rotate your own" in str(api(admin, "rotate_api_key", {"key_id": listed["id"]}))
    assert api(admin, "revoke_api_key", {"key_id": listed["id"]})["keys"] == []


def test_repeated_failures_are_rate_limited(app, admin):
    key = create_key(admin)
    app.extensions["api_key_failures"].failures.clear()
    try:
        stranger = app.test_client()
        for _ in range(10):
            assert sudo(stranger, "get_locations", "ohqueue_wrong").status_code == 401
        # Wrong keys, and missing ones, until the window passes.
        for wrong in ["ohqueue_wrong", None]:
            response = sudo(stranger, "get_locations", wrong)
            assert response.status_code == 429
            assert response.get_json()["success"] is False
            assert 0 < int(response.headers["Retry-After"]) <= 15 * 60
        # The right key still works from the same address, as from anyone
        # sharing it (a campus network, say).
        assert sudo(stranger, "get_locations", key).get_json()["success"] is True
        assert sudo(stranger, "get_locations", "ohqueue_wrong").status_code == 429
    finally:
        app.extensions["api_key_failures"].failures.clear()


def test_the_limiter_forgets_clients_once_their_failures_expire(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("oh_queue.api_keys.time.monotonic", lambda: now[0])
    limiter = FailureLimiter(limit=2, window=60)
    # Checking a client that never failed keeps nothing.
    assert limiter.retry_after("1.2.3.4") == 0
    assert limiter.failures == {}

    limiter.record("5.6.7.8")
    now[0] += 30
    limiter.record("5.6.7.8")
    # Limited until the first failure is a minute old.
    assert limiter.retry_after("5.6.7.8") == 30
    now[0] += 30
    assert limiter.retry_after("5.6.7.8") == 0
    now[0] += 30
    # Once all its failures expire, so does the client, even if it's never checked again.
    limiter.record("9.9.9.9")
    assert set(limiter.failures) == {"9.9.9.9"}


def test_non_admins_opening_the_page_are_told_they_cant_make_keys(app, client):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, canvas_user_id=7)
    assert client.get(COURSE + "/admin/api-keys").status_code == 200
    assert "permission" in str(api(client, "list_api_keys"))


def test_the_limiter_keeps_only_what_it_needs(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("oh_queue.api_keys.time.monotonic", lambda: now[0])
    limiter = FailureLimiter(limit=3, window=60)
    for client in ("a", "b", "a", "c"):
        limiter.record(client)
        now[0] += 10
    # In order of latest failure, so the next to expire is first.
    assert list(limiter.failures) == ["b", "a", "c"]
    for _ in range(5):
        limiter.record("b")
        now[0] += 1
    # Only the latest three, but that's still enough to be limited, until the oldest expires.
    assert len(limiter.failures["b"]) == 3
    assert limiter.retry_after("b") == 1042 + 60 - 1045
    assert limiter.retry_after("a") == 0
    # "a" is forgotten exactly a window after its latest failure, by any check.
    now[0] = 1020.0 + 60
    assert limiter.retry_after("someone else") == 0
    assert list(limiter.failures) == ["c", "b"]
    with pytest.raises(ValueError):
        FailureLimiter(limit=0, window=60)


def test_bad_or_unknown_key_ids_are_refused(app, admin):
    create_key(admin)
    for key_id in ("1", True, None, 999):
        for name in ("revoke_api_key", "rotate_api_key"):
            assert "doesn't exist or was already revoked" in str(api(admin, name, {"key_id": key_id}))
    with app.app_context():
        assert ApiKey.query.filter_by(revoked_at=None).count() == 1


# Failed attempts are counted per client, told apart by X-Forwarded-For, as in sections.


@pytest.fixture()
def forwarded(app, admin):
    """Functions to fail from a forwarded address, and to try another wrong
    key from one: 429 if that address is limited, else 401. Each try also
    checks that a valid key works from the address, limited or not."""
    app.extensions["api_key_failures"].failures.clear()
    key = create_key(admin)
    client = app.test_client()

    def fail_from(forwarded_for):
        for _ in range(10):
            response = client.post(f"{COURSE}/api/sudo/get_locations", json={},
                                   headers={"Authorization": "Bearer ohqueue_guess",
                                            "X-Forwarded-For": forwarded_for})
            assert response.status_code == 401

    def works_from(forwarded_for):
        return client.post(f"{COURSE}/api/sudo/get_locations", json={},
                           headers={"Authorization": f"Bearer {key}", "X-Forwarded-For": forwarded_for}).status_code

    def status_from(forwarded_for):
        # A valid key works whether or not its address is limited.
        assert works_from(forwarded_for) == 200
        return client.post(f"{COURSE}/api/sudo/get_locations", json={},
                           headers={"Authorization": "Bearer ohqueue_another", "X-Forwarded-For": forwarded_for}).status_code

    yield fail_from, status_from
    app.extensions["api_key_failures"].failures.clear()
    app.config["TRUSTED_PROXY_HOPS"] = 0


def test_reached_directly_clients_are_told_apart_by_the_last_forwarded_address(forwarded):
    fail_from, status_from = forwarded
    # Cloud Run appends the client's address; the spoofed entries before it vary.
    fail_from("1.1.1.1, 203.0.113.1")
    assert status_from("9.9.9.9, 203.0.113.1") == 429
    assert status_from("203.0.113.2") == 401


def test_behind_a_load_balancer_clients_are_told_apart_by_the_entry_before_it(app, forwarded):
    fail_from, status_from = forwarded
    app.config["TRUSTED_PROXY_HOPS"] = 1
    # Every request ends with the load balancer's address, 198.51.100.1.
    fail_from("1.1.1.1, 203.0.113.1, 198.51.100.1")
    assert status_from("9.9.9.9, 203.0.113.1, 198.51.100.1") == 429
    assert status_from("203.0.113.2, 198.51.100.1") == 401


def test_a_stray_quote_does_not_hide_the_forwarded_address(forwarded):
    fail_from, status_from = forwarded
    fail_from('"x, 203.0.113.1')
    assert status_from('"y, 203.0.113.1') == 429
    assert status_from('"x, 203.0.113.2') == 401


def test_a_request_through_fewer_proxies_is_counted_by_its_oldest_entry(app, forwarded):
    fail_from, status_from = forwarded
    app.config["TRUSTED_PROXY_HOPS"] = 2
    fail_from("203.0.113.1, 198.51.100.1")
    assert status_from("203.0.113.1, 198.51.100.2") == 429
    assert status_from("203.0.113.2, 198.51.100.1") == 401


def test_only_strings_shaped_like_keys_are_looked_up(app, admin):
    from unittest.mock import patch

    from oh_queue import api_keys

    key = create_key(admin)
    assert api_keys.KEY_SHAPE.fullmatch(key)
    app.extensions["api_key_failures"].failures.clear()
    try:
        with patch.object(api_keys, "hash_key", wraps=api_keys.hash_key) as hashed:
            for wrong in ("ohqueue_wrong", "x" * 51, key + "a"):
                assert sudo(app.test_client(), "get_locations", wrong).status_code == 401
            hashed.assert_not_called()
            unknown = api_keys.KEY_PREFIX + "a" * 43
            assert sudo(app.test_client(), "get_locations", unknown).status_code == 401
            hashed.assert_called_once_with(unknown)
    finally:
        app.extensions["api_key_failures"].failures.clear()

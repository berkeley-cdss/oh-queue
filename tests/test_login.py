"""Signing in with bCourses, roles in each course. The dev login is in test_dev_login.py."""

import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from sqlalchemy import event
from authlib.integrations.base_client import OAuthError
from canvasapi.exceptions import CanvasException
from requests.adapters import HTTPAdapter
from flask_login.utils import encode_cookie

from oh_queue import canvas_service
# The real one: conftest's revoked_tokens fixture replaces it for each test.
from oh_queue.canvas_service import revoke_token
from oh_queue.login import DEFAULT_SIGN_IN_MAX_AGE, _safe_next
from oh_queue.models import MAX_OFFERING_CANVAS_ID, ChatMessage, Heartbeat, Ticket, TicketStatus, User, db, utcnow
from tests.conftest import AUTHORIZE, COURSE, canvas_sign_in, log_in, role


def current_user(client):
    """Who the course's queue says is signed in, as the page loads it."""
    assert client.get(COURSE + "/").status_code == 200
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    assert response.status_code == 200
    states = [state for _, state in response.get_json()["updates"] if "current_user" in state]
    return states[0]["current_user"]


@pytest.mark.parametrize("roles", [role(is_staff=True), role(is_staff=True, is_admin=True)])
def test_staff_in_the_course_are_staff(client, roles):
    canvas_sign_in(client, "ta@example.edu", {"101": roles})
    user = current_user(client)
    assert user["isStaff"]
    assert user["name"] == "Ta"
    with client.application.app_context():
        assert User.query.filter_by(email="ta@example.edu").one().staff_offerings == {"cs61a"}


def test_students_and_staff_of_other_courses_are_not_staff(client):
    canvas_sign_in(client, "student@example.edu", {"101": role(is_student=True), "202": role(is_staff=True)})
    assert not current_user(client)["isStaff"]


def test_roles_are_updated_at_each_sign_in(client):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    assert current_user(client)["isStaff"]
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_student=True)})
    assert not current_user(client)["isStaff"]
    with client.application.app_context():
        user = User.query.one()
        assert (user.staff_offerings, user.student_offerings) == (set(), {"cs61a"})


def test_admin_override_members_are_staff_in_every_course(client):
    canvas_sign_in(client, "admin@example.edu", {"999": role(is_student=True)})
    assert current_user(client)["isStaff"]
    with client.application.app_context():
        assert User.query.one().is_global_admin


def moved_user(email, *, staff_in=(), student_in=(), **fields):
    """Someone moved from the per-course sites, who hasn't signed in since."""
    user = User(email=email, name="Old Name", **fields)
    for key in staff_in:
        user.set_role(key, is_staff=True)
    for key in student_in:
        user.set_role(key, is_staff=False)
    db.session.add(user)
    db.session.commit()
    return user.id


def test_first_sign_in_claims_the_moved_user_with_that_email(client):
    with client.application.app_context():
        user_id = moved_user("TA@example.edu", student_in=["cs61a", "data8"], call_url="meet.google.com/ta")
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, canvas_user_id=77)
    current_user(client)
    with client.application.app_context():
        user = User.query.one()
        assert (user.id, user.canvas_id, user.name, user.call_url) == (user_id, "77", "Ta", "meet.google.com/ta")
        # Staff in the course now, and still a student in the old one.
        assert (user.staff_offerings, user.student_offerings) == ({"cs61a"}, {"data8"})


def test_sign_in_never_claims_someone_else_by_email(client):
    canvas_sign_in(client, "ta@example.edu", {}, canvas_user_id=1)
    with patch(AUTHORIZE, return_value={"user": {"id": 99}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", return_value={"primary_email": "ta@example.edu"}), \
         patch.object(canvas_service, "get_user_courses", return_value={}):
        response = client.get("/authorized/?code=abc&state=xyz")
    assert response.status_code == 403
    with client.application.app_context():
        assert [(u.canvas_id, u.email) for u in User.query] == [("1", "ta@example.edu")]


def test_a_changed_email_follows_the_canvas_id(client):
    canvas_sign_in(client, "ta@example.edu", {}, canvas_user_id=1)
    canvas_sign_in(client, "ta.new@example.edu", {}, canvas_user_id=1)
    with client.application.app_context():
        assert [(u.canvas_id, u.email) for u in User.query] == [("1", "ta.new@example.edu")]


def test_a_changed_email_merges_the_moved_user_with_that_email(client):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, canvas_user_id=1)
    current_user(client)
    with client.application.app_context():
        ta = User.query.one()
        moved_id = moved_user("ta.new@example.edu", staff_in=["data8"], doc_url="docs.google.com/ta")
        ticket = Ticket(status=TicketStatus.pending, user_id=moved_id, helper_id=ta.id, assignment_id=1, location_id=1,
                        question="1", course="data8")
        db.session.add(ticket)
        db.session.flush()
        db.session.add(ChatMessage(user_id=moved_id, ticket_id=ticket.id, body="hi", course="data8"))
        db.session.add(Heartbeat(user_id=moved_id, course="data8", time=utcnow()))
        db.session.commit()
        ta_id = ta.id

    canvas_sign_in(client, "ta.new@example.edu", {"101": role(is_staff=True)}, canvas_user_id=1)
    with client.application.app_context():
        assert db.session.get(User, moved_id) is None
        ta = User.query.one()
        assert (ta.id, ta.email, ta.doc_url) == (ta_id, "ta.new@example.edu", "docs.google.com/ta")
        assert ta.staff_offerings == {"cs61a", "data8"}
        assert [(t.user_id, t.helper_id) for t in Ticket.query] == [(ta_id, ta_id)]
        assert [m.user_id for m in ChatMessage.query] == [ta_id]
        assert sorted((h.user_id, h.course) for h in Heartbeat.query) == [(ta_id, "cs61a"), (ta_id, "data8")]


def test_a_changed_email_owned_by_another_account_keeps_the_old_one(client):
    canvas_sign_in(client, "ta@example.edu", {}, canvas_user_id=1)
    canvas_sign_in(client, "other@example.edu", {}, canvas_user_id=2)
    canvas_sign_in(client, "other@example.edu", {}, canvas_user_id=1)
    with client.application.app_context():
        assert sorted((u.canvas_id, u.email) for u in User.query) == [
            ("1", "ta@example.edu"), ("2", "other@example.edu")]


def test_only_people_enrolled_in_the_course_can_open_it(client):
    canvas_sign_in(client, "visitor@example.edu", {"202": role(is_student=True), "101": role()})
    response = client.get(COURSE + "/")
    assert response.status_code == 403
    page = response.get_data(as_text=True)
    # The site's error page, with the reason and a way back, not Werkzeug's bare one.
    assert "You aren&#39;t enrolled in this course on bCourses" in page
    assert 'href="/"' in page and "Back to the Office Hours Queue" in page
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    assert response.status_code == 403
    assert "enrolled" in response.get_json()["message"]

    canvas_sign_in(client, "visitor@example.edu", {"101": role(is_student=True)})
    assert client.get(COURSE + "/").status_code == 200
    with client.application.app_context():
        assert User.query.filter_by(email="visitor@example.edu").count() == 1


@pytest.mark.parametrize("session_id", ["1", "account-1"])
def test_cookies_from_before_this_table_are_ignored(client, session_id):
    with client.application.app_context():
        moved_user("ta@example.edu", staff_in=["cs61a"])
    client.get(COURSE + "/")
    # Flask-Login's session key, holding a User id as the per-course sites did,
    # or an account id as the site did before it had one user per person.
    with client.session_transaction() as session:
        session["_user_id"] = session_id
    assert current_user(client) is None


class CanvasCourse(SimpleNamespace):
    pass


def test_user_courses_have_each_role_and_skip_courses_that_cant_be_offerings(app_context):
    def course(id, *types, role=None):
        return CanvasCourse(id=id, name=f"Course {id}", course_code=f"C{id}", term={"start_at": "2026-08-19"},
                            enrollments=[{"type": t, "role": role or t} for t in types])
    courses = [
        course(1, "teacher"),
        course(2, "ta", role="Lead TA"),
        course(3, "ta"),
        course(4, "student"),
        course(5, "observer"),
        course(MAX_OFFERING_CANVAS_ID + 1, "student"),
        CanvasCourse(id=7, name="No access"),
    ]
    with patch.object(canvas_service, "_client") as client:
        client.return_value.get_user.return_value.get_courses.return_value = courses
        result = canvas_service.get_user_courses(42, "token")
    roles = {i: (c["is_staff"], c["is_admin"], c["is_student"]) for i, c in result.items()}
    assert roles == {
        "1": (True, True, False),
        "2": (True, True, False),
        "3": (True, False, False),
        "4": (False, False, True),
        "5": (False, False, False),
    }
    assert result["1"]["start_at"] == "2026-08-19"


def test_login_redirects_to_canvas(client):
    response = client.get(f"/login/?next={COURSE}/admin", headers={"X-Forwarded-Proto": "https"})
    assert response.status_code == 302
    location = urlparse(response.headers["Location"])
    query = parse_qs(location.query)
    assert (location.netloc, location.path) == ("canvas.example.edu", "/login/oauth2/auth")
    assert query["client_id"] == ["client-id"]
    # Behind Cloud Run's proxy, the callback is https.
    assert query["redirect_uri"] == ["https://localhost/authorized/"]
    assert set(query["scope"][0].split()) == set(canvas_service.SCOPES)
    with client.session_transaction() as s:
        assert s["after_login"] == f"{COURSE}/admin"


@pytest.mark.parametrize("target, expected", [
    ("/admin", "/admin"),
    ("/tickets/3/?a=b", "/tickets/3/?a=b"),
    (None, None),
    ("", None),
    ("https://evil.example.edu/", None),
    ("//evil.example.edu/", None),
    ("/\\evil.example.edu/", None),
    ("/\t/evil.example.edu/", None),
])
def test_only_paths_on_this_site_are_followed_after_sign_in(target, expected):
    assert _safe_next(target) == expected


def test_sign_in_goes_back_to_the_page_or_to_the_offerings(client):
    client.get(f"/login/?next={COURSE}/admin")
    response = canvas_sign_in(client, "ta@example.edu", {})
    assert response.headers["Location"].endswith(f"{COURSE}/admin")
    response = canvas_sign_in(client, "ta@example.edu", {})
    assert response.headers["Location"].endswith("/offerings")


def test_canvas_errors_are_escaped(client):
    error = OAuthError(error="access_denied", description="<script>alert(1)</script>")
    with patch(AUTHORIZE, side_effect=error):
        response = client.get("/authorized/")
    assert response.status_code == 403
    assert b"<script>" not in response.data
    assert b"&lt;script&gt;" in response.data


@pytest.mark.parametrize("error", [requests.ReadTimeout("read timed out"), requests.ConnectionError("refused"),
                                   CanvasException("Internal Server Error")])
def test_canvas_failing_at_sign_in_says_so(client, error):
    with patch(AUTHORIZE, return_value={"user": {"id": 42}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", side_effect=error):
        response = client.get("/authorized/?code=abc&state=xyz")
    assert response.status_code == 502
    assert b"Try again in a few minutes" in response.data
    assert current_user(client) is None


def test_every_canvas_request_has_a_timeout(app_context):
    """canvasapi sets no timeout, so a hung Canvas would hold the request's
    thread for the server's whole timeout."""
    timeouts = []

    def send(adapter, request, **kwargs):
        timeouts.append(kwargs.get("timeout"))
        raise requests.ConnectTimeout("Canvas didn't answer")

    with patch.object(HTTPAdapter, "send", send), pytest.raises(requests.ConnectTimeout):
        canvas_service.get_profile(42, "token")
    assert timeouts == [canvas_service.REQUEST_TIMEOUT]


def test_logout(client):
    log_in(client)
    assert current_user(client) is not None
    # Only a POST signs out, so other sites can't.
    assert client.get("/logout/").status_code == 405
    assert current_user(client) is not None
    response = client.post("/logout/")
    assert response.status_code == 302
    assert current_user(client) is None


def session_id(client):
    cookie = client.get_cookie("session")
    return cookie.value if cookie else None


def test_signing_in_gives_the_session_a_new_id(client):
    # Visiting the login page stores where to go afterwards, so the session has an ID.
    client.get("/login/?next=" + COURSE + "/")
    before = session_id(client)
    assert before is not None
    response = canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    assert response.location == COURSE + "/"
    after = session_id(client)
    assert after not in (None, before)
    assert current_user(client) is not None
    # The old ID was deleted, so it isn't signed in.
    client.set_cookie("session", before)
    assert current_user(client) is None


def test_signing_out_gives_the_session_a_new_id(client):
    log_in(client)
    with client.session_transaction() as session:
        # Something that outlives the sign-in, so the session isn't empty afterwards.
        session["kept"] = True
    before = session_id(client)
    client.post("/logout/")
    after = session_id(client)
    assert after not in (None, before)
    with client.session_transaction() as session:
        assert session["kept"]
    assert current_user(client) is None
    client.set_cookie("session", before)
    assert current_user(client) is None


def test_a_profile_without_an_email_is_refused_clearly(client):
    with patch(AUTHORIZE, return_value={"user": {"id": 42}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", return_value={"name": "No Email"}), \
         patch.object(canvas_service, "get_user_courses", return_value={}):
        response = client.get("/authorized/?code=abc&state=xyz")
    assert response.status_code == 403
    assert b"no email address" in response.data
    with client.application.app_context():
        assert User.query.count() == 0


def test_sign_in_records_pronouns_as_shared_in_canvas(client):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, pronouns="she/her")
    assert current_user(client)["pronouns"] == "she/her"
    # Stopped sharing them: Canvas sends none, so they're cleared.
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    assert current_user(client)["pronouns"] is None
    for blank in ("", " "):
        canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)}, pronouns=blank)
        assert current_user(client)["pronouns"] is None


def test_sign_in_records_its_time_and_sets_no_remember_cookie(client):
    log_in(client)
    with client.session_transaction() as session:
        assert abs(session["signed_in_at"] - time.time()) < 5
        assert session.get("_remember") != "set"
    assert client.get_cookie("remember_token") is None


def test_sign_ins_expire_so_roles_are_refreshed_from_canvas(client):
    log_in(client)
    assert current_user(client) is not None
    with client.session_transaction() as session:
        session["signed_in_at"] = time.time() - DEFAULT_SIGN_IN_MAX_AGE - 60
    assert current_user(client) is None
    assert "/login/" in client.get("/offerings").headers["Location"]


def test_sessions_and_remember_cookies_without_a_sign_in_time_are_refused(app, client):
    log_in(client, "ta@example.edu")
    with client.session_transaction() as session:
        del session["signed_in_at"]
    assert current_user(client) is None

    # A remember cookie set before this change, in a browser with no session.
    with app.app_context():
        user = User.query.filter_by(email="ta@example.edu").one()
    with client.session_transaction() as session:
        session.clear()
    with app.test_request_context():
        client.set_cookie("remember_token", encode_cookie(user.get_id()))
    assert current_user(client) is None


def test_logging_out_deletes_a_remember_cookie_left_from_before(app, client):
    log_in(client, "ta@example.edu")
    with app.app_context():
        user = User.query.filter_by(email="ta@example.edu").one()
    with app.test_request_context():
        client.set_cookie("remember_token", encode_cookie(user.get_id()))
    client.post("/logout/")
    assert client.get_cookie("remember_token") is None
    with client.session_transaction() as session:
        assert "signed_in_at" not in session


def expire_sign_in(client):
    with client.session_transaction() as session:
        session["signed_in_at"] = time.time() - DEFAULT_SIGN_IN_MAX_AGE - 60


def connect_state(client):
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"}).get_json()
    return dict(response["updates"])["state"]


def test_an_open_page_is_told_once_when_the_sign_in_expires(client):
    log_in(client)
    assert "sign_in_expired" not in connect_state(client)
    expire_sign_in(client)
    state = connect_state(client)
    assert state["current_user"] is None
    assert "Log in again" in state["sign_in_expired"]
    # Signed out now, so the next check-in says nothing more.
    assert "sign_in_expired" not in connect_state(client)


def test_an_action_after_the_sign_in_expires_says_to_log_in_again(client):
    log_in(client)
    expire_sign_in(client)
    response = client.post(COURSE + "/api/refresh_magic_word", json={}).get_json()["action"]
    assert "Log in again" in response["messages"][0]["text"]
    # Then it's an ordinary refusal: they're signed out.
    response = client.post(COURSE + "/api/refresh_magic_word", json={}).get_json()["action"]
    assert "permission" in response["messages"][0]["text"]


def test_a_remember_cookie_from_before_is_deleted_the_first_time_its_refused(app, client):
    log_in(client, "ta@example.edu")
    with app.app_context():
        user = User.query.filter_by(email="ta@example.edu").one()
    client.delete_cookie("session")
    with app.test_request_context():
        client.set_cookie("remember_token", encode_cookie(user.get_id()))
    assert current_user(client) is None
    assert client.get_cookie("remember_token") is None


def refused_sign_in(client):
    """A sign-in refused because its email belongs to another bCourses account."""
    with patch(AUTHORIZE, return_value={"user": {"id": 99}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", return_value={"primary_email": "ta@example.edu"}), \
         patch.object(canvas_service, "get_user_courses", return_value={}):
        return client.get("/authorized/?code=abc&state=xyz")


def canvas_failed_sign_in(client):
    with patch(AUTHORIZE, return_value={"user": {"id": 42}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", side_effect=requests.ReadTimeout("read timed out")):
        return client.get("/authorized/?code=abc&state=xyz")


@pytest.mark.parametrize("fail, status", [(refused_sign_in, 403), (canvas_failed_sign_in, 502)])
def test_a_failed_sign_in_signs_out_whoever_was_signed_in(client, fail, status):
    log_in(client, "ta@example.edu")
    before = session_id(client)
    assert current_user(client)["name"] == "Staff"
    assert fail(client).status_code == status
    assert current_user(client) is None
    # Nor can the old session ID sign them back in.
    client.set_cookie("session", before)
    assert current_user(client) is None


def test_sign_in_keeps_only_the_page_to_go_back_to(client):
    log_in(client)
    with client.session_transaction() as session:
        session["kept"] = True
    client.get(f"/login/?next={COURSE}/admin")
    response = canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    assert response.headers["Location"].endswith(f"{COURSE}/admin")
    with client.session_transaction() as session:
        assert "kept" not in session
    assert current_user(client)["name"] == "Ta"


def test_two_tabs_signing_in_at_once_both_sign_in(client):
    """Each tab's sign-in has its own OAuth state in the session: the first to
    finish mustn't drop the second's."""
    states = []
    for _ in range(2):
        location = urlparse(client.get(f"/login/?next={COURSE}/").headers["Location"])
        states.append(parse_qs(location.query)["state"][0])
    token = {"user": {"id": 42}, "access_token": "token", "token_type": "Bearer"}
    for state in states:
        with patch("authlib.integrations.flask_client.FlaskOAuth2App.fetch_access_token", return_value=token), \
             patch.object(canvas_service, "get_profile", return_value={"primary_email": "ta@example.edu"}), \
             patch.object(canvas_service, "get_user_courses", return_value={"101": role(is_staff=True)}):
            response = client.get(f"/authorized/?code=abc&state={state}")
        assert response.status_code == 302, response.get_data(as_text=True)
    assert current_user(client)["isStaff"]


def cancelled_sign_in(client, state):
    """bCourses sending the person back after they chose Cancel."""
    return client.get(f"/authorized/?error=access_denied&error_description=cancelled&state={state}")


def test_cancelling_a_sign_in_signs_out_whoever_was_signed_in(client):
    log_in(client, "ta@example.edu")
    location = urlparse(client.get(f"/login/?next={COURSE}/").headers["Location"])
    state = parse_qs(location.query)["state"][0]
    assert cancelled_sign_in(client, state).status_code == 403
    assert current_user(client) is None


@pytest.mark.parametrize("state", ["", "made-up"])
def test_a_link_to_a_cancelled_sign_in_signs_no_one_out(client, state):
    """Anyone can link to the page bCourses sends people back to: without a
    sign-in this browser started, it changes nothing."""
    log_in(client, "ta@example.edu")
    client.get(f"/login/?next={COURSE}/")
    assert cancelled_sign_in(client, state).status_code == 403
    assert current_user(client)["name"] == "Staff"


def test_a_request_finishing_after_sign_in_doesnt_bring_the_old_session_back(app, client):
    """An open page's check-in that read the session before a sign-in (or
    logout) deleted it mustn't save it again under its old ID."""
    log_in(client, "ta@example.edu")
    old = session_id(client)
    interface = app.session_interface
    with app.test_request_context(COURSE + "/", headers={"Cookie": f"session={old}"}) as context:
        # The check-in reads the session...
        in_flight = interface.open_session(app, context.request)
        assert in_flight.get("_user_id")
        # ...then the sign-in in another tab deletes it...
        client.get("/login/")
        canvas_failed_sign_in(client)
        # ...then the check-in finishes, saving the session as it does each request.
        response = app.response_class()
        interface.save_session(app, in_flight, response)
    # Nor does it set the browser's cookie back to the old ID.
    assert "Set-Cookie" not in response.headers
    client.set_cookie("session", old)
    assert current_user(client) is None


def test_sessions_are_still_saved_and_kept(client):
    log_in(client, "ta@example.edu")
    for _ in range(2):
        assert current_user(client)["name"] == "Staff"


@pytest.mark.parametrize("error, status", [
    (OAuthError(error="invalid_grant", description="The code expired"), 403),
    (requests.ReadTimeout("read timed out"), 502),
])
def test_a_failed_token_request_signs_out_whoever_was_signed_in(client, error, status):
    """Authlib drops the sign-in's state before asking Canvas for the token."""
    log_in(client, "ta@example.edu")
    location = urlparse(client.get(f"/login/?next={COURSE}/").headers["Location"])
    state = parse_qs(location.query)["state"][0]
    with patch("authlib.integrations.flask_client.FlaskOAuth2App.fetch_access_token", side_effect=error):
        response = client.get(f"/authorized/?code=abc&state={state}")
    assert response.status_code == status
    assert current_user(client) is None


def test_a_sign_in_revokes_its_canvas_token(client, revoked_tokens):
    canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    revoked_tokens.assert_called_once_with("token")
    assert current_user(client) is not None


def test_a_refused_sign_in_revokes_its_canvas_token(client, revoked_tokens):
    with patch(AUTHORIZE, return_value={"user": {"id": 42}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", return_value={"name": "No Email"}), \
         patch.object(canvas_service, "get_user_courses", return_value={}):
        assert client.get("/authorized/?code=abc&state=xyz").status_code == 403
    revoked_tokens.assert_called_once_with("token")


def test_a_sign_in_that_canvas_fails_revokes_its_canvas_token(client, revoked_tokens):
    with patch(AUTHORIZE, return_value={"user": {"id": 42}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", side_effect=requests.ReadTimeout("read timed out")):
        assert client.get("/authorized/?code=abc&state=xyz").status_code == 502
    revoked_tokens.assert_called_once_with("token")


def test_revoking_asks_canvas_to_delete_the_token(app_context):
    with patch.object(canvas_service.requests, "delete") as delete:
        revoke_token("token")
    delete.assert_called_once_with("https://canvas.example.edu/login/oauth2/token",
                                   headers={"Authorization": "Bearer token"}, timeout=canvas_service.REQUEST_TIMEOUT)
    delete.return_value.raise_for_status.assert_called_once_with()


@pytest.mark.parametrize("error", [requests.ConnectTimeout("Canvas didn't answer"), requests.HTTPError("500")])
def test_a_canvas_error_revoking_doesnt_change_the_sign_in(client, revoked_tokens, error):
    revoked_tokens.side_effect = revoke_token
    with patch.object(canvas_service.requests, "delete", side_effect=error):
        canvas_sign_in(client, "ta@example.edu", {"101": role(is_staff=True)})
    assert current_user(client) is not None


def test_the_fake_canvas_has_no_tokens_to_revoke(app_context):
    with patch.dict(app_context.config, MOCK_CANVAS=True), patch.object(canvas_service.requests, "delete") as delete:
        revoke_token("dev_access_token")
    delete.assert_not_called()


def test_cancelling_one_tabs_sign_in_keeps_another_tabs_finished_sign_in(client):
    states = []
    for _ in range(2):
        location = urlparse(client.get(f"/login/?next={COURSE}/").headers["Location"])
        states.append(parse_qs(location.query)["state"][0])
    token = {"user": {"id": 42}, "access_token": "token", "token_type": "Bearer"}
    with patch("authlib.integrations.flask_client.FlaskOAuth2App.fetch_access_token", return_value=token), \
         patch.object(canvas_service, "get_profile", return_value={"primary_email": "ta@example.edu"}), \
         patch.object(canvas_service, "get_user_courses", return_value={"101": role(is_staff=True)}):
        assert client.get(f"/authorized/?code=abc&state={states[0]}").status_code == 302
    # The second tab, still on bCourses, is cancelled.
    assert cancelled_sign_in(client, states[1]).status_code == 403
    assert current_user(client)["isStaff"]


def test_a_session_deleted_while_its_saved_isnt_inserted_again(app, client):
    """A sign-in in another tab can delete the session between any two of the
    save's queries: the save mustn't then insert it under its old ID."""
    log_in(client, "ta@example.edu")
    old = session_id(client)
    with app.app_context():
        engine = db.engine
    inserted, deleted = [], []

    def delete_before_first_write(conn, cursor, statement, parameters, context, executemany):
        if not deleted and statement.lstrip().startswith("UPDATE") and "flask_sessions" in statement:
            deleted.append(True)
            conn.exec_driver_sql("DELETE FROM flask_sessions WHERE session_id = ?", ("session:" + old,))

    def record_insert(conn, cursor, statement, *args):
        if statement.lstrip().startswith("INSERT") and "flask_sessions" in statement:
            inserted.append(statement)

    interface = app.session_interface
    with app.test_request_context(COURSE + "/", headers={"Cookie": f"session={old}"}) as context:
        in_flight = interface.open_session(app, context.request)
        event.listen(engine, "before_cursor_execute", delete_before_first_write)
        event.listen(engine, "before_cursor_execute", record_insert)
        try:
            interface.save_session(app, in_flight, app.response_class())
        finally:
            event.remove(engine, "before_cursor_execute", delete_before_first_write)
            event.remove(engine, "before_cursor_execute", record_insert)
    assert deleted and inserted == []
    client.set_cookie("session", old)
    assert current_user(client) is None


@pytest.mark.parametrize("profile, status", [
    (requests.ReadTimeout("read timed out"), 502),
    ({"primary_email": "other@example.edu"}, 403),
])
def test_a_later_failure_in_one_tab_keeps_another_tabs_finished_sign_in(client, profile, status):
    """As when it's cancelled: a sign-in that fails after its token keeps one
    finished in another tab after it started."""
    canvas_sign_in(client, "other@example.edu", {}, canvas_user_id=7)
    states = []
    for _ in range(2):
        location = urlparse(client.get(f"/login/?next={COURSE}/").headers["Location"])
        states.append(parse_qs(location.query)["state"][0])
    token = {"user": {"id": 42}, "access_token": "token", "token_type": "Bearer"}
    with patch("authlib.integrations.flask_client.FlaskOAuth2App.fetch_access_token", return_value=token), \
         patch.object(canvas_service, "get_profile", return_value={"primary_email": "ta@example.edu"}), \
         patch.object(canvas_service, "get_user_courses", return_value={"101": role(is_staff=True)}):
        assert client.get(f"/authorized/?code=abc&state={states[1]}").status_code == 302
    before = session_id(client)
    get_profile = {"side_effect": profile} if isinstance(profile, Exception) else {"return_value": profile}
    # Someone else, whose email belongs to another bCourses account.
    token = {**token, "user": {"id": 43}}
    with patch("authlib.integrations.flask_client.FlaskOAuth2App.fetch_access_token", return_value=token), \
         patch.object(canvas_service, "get_profile", **get_profile), \
         patch.object(canvas_service, "get_user_courses", return_value={}):
        assert client.get(f"/authorized/?code=abc&state={states[0]}").status_code == status
    assert current_user(client)["isStaff"]
    # Under a new ID all the same.
    assert session_id(client) != before

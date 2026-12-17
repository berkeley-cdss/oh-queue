"""pytest fixtures, as in seating and sections.

The app is built when oh_queue is imported, from settings read by config.py,
so the test settings are put in the environment before that import. Each test
gets empty tables, except for one offering: CS 61A, Canvas course 101, stored
under the key the per-course sites used.
"""

import contextlib
import os
import tempfile
import zlib
from unittest.mock import patch

_db_dir = tempfile.mkdtemp()
TEST_ENV = {
    "ENV": "dev",
    "SECRET_KEY": "test",
    "DATABASE_URL": "sqlite:///" + os.path.join(_db_dir, "test.db"),
    # The tests cover the real Canvas path, with canvas_service mocked; the dev
    # login's tests and the browser tests turn the fake Canvas on.
    "MOCK_CANVAS": "false",
    "CANVAS_SERVER_URL": "https://canvas.example.edu/",
    "CANVAS_CLIENT_ID": "client-id",
    "CANVAS_CLIENT_SECRET": "client-secret",
    "ADMIN_OVERRIDE_CANVAS_COURSE_ID": "999",
}
os.environ.update(TEST_ENV)

import pytest  # noqa: E402
from flask_migrate import Migrate  # noqa: E402
from sqlalchemy import event  # noqa: E402

from oh_queue import app as flask_app  # noqa: E402
from oh_queue import canvas_service  # noqa: E402
from oh_queue import views as oh_queue_views  # noqa: E402
from oh_queue.models import Offering  # noqa: E402
from oh_queue.models import db as sqlalchemy_db  # noqa: E402

# The test offering's pages and API.
COURSE = "/offerings/101"

# manage.py registers Flask-Migrate for the CLI; the migration tests need it too.
# The tests build their tables with create_all, so the database has no
# migration for the schema check to compare; test_schema_check turns it on.
flask_app.config["CHECK_SCHEMA"] = False

if "migrate" not in flask_app.extensions:
    Migrate(flask_app, sqlalchemy_db)


@pytest.fixture()
def app():
    # The app context isn't kept open during the test: requests would share it,
    # and with it Flask-Login's signed-in user in g. Tests that need one open
    # their own.
    with flask_app.app_context():
        sqlalchemy_db.drop_all()
        sqlalchemy_db.create_all()
        sqlalchemy_db.session.add(Offering(canvas_id=101, key="cs61a", name="COMPSCI 61A - LEC 001", code="CS 61A"))
        sqlalchemy_db.session.commit()
    # When each course last looked for abandoned groups: courses start over too.
    oh_queue_views._abandoned_groups_checked.clear()
    # Expired sessions are only deleted in tests that ask for it.
    flask_app.extensions["session_cleanup"].next_at = float("inf")
    yield flask_app
    with flask_app.app_context():
        sqlalchemy_db.session.remove()
        sqlalchemy_db.drop_all()


@contextlib.contextmanager
def parameters_sent(app, *tables):
    """Collects the parameters of each SELECT from any of ``tables``, as sent
    to the database. Postgres, in production, refuses to compare text with an
    integer column (or a number with a text one), failing the request, but
    SQLite, which the tests use, compares them anyway: so a test of a value
    sent as the wrong type checks these, not only the answer."""
    sent = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT") and any(f"FROM {table}" in statement for table in tables):
            sent.extend(parameters)

    with app.app_context():
        engine = sqlalchemy_db.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", record)


@pytest.fixture(autouse=True)
def revoked_tokens():
    """The Canvas access tokens sign-in asked Canvas to revoke. Recorded rather
    than sent: the tests have no Canvas. test_login.py tests the real call."""
    with patch.object(canvas_service, "revoke_token") as revoke_token:
        yield revoke_token


@pytest.fixture()
def app_context(app):
    """For tests that call the app's code directly, not through requests."""
    with app.app_context():
        yield app


@pytest.fixture()
def client(app):
    return app.test_client()


def log_in(client, email="staff@example.edu", name="Staff", is_staff=True, **profile):
    """Sign in through Canvas as a TA (and admin) or a student in the test
    offering, then open it, which makes its User row."""
    courses = {"101": role(is_staff=is_staff, is_admin=is_staff, is_student=not is_staff)}
    # One Canvas account per email, as on bCourses.
    response = canvas_sign_in(client, email, courses, canvas_user_id=zlib.crc32(email.encode()), name=name,
                              **profile)
    assert client.get(COURSE + "/").status_code == 200
    return response


AUTHORIZE = "authlib.integrations.flask_client.FlaskOAuth2App.authorize_access_token"


def role(is_staff=False, is_student=False, is_admin=False,
         name="COMPSCI 61A - LEC 001", code="COMPSCI 61A", start_at="2026-08-19T07:00:00Z"):
    """An entry of get_user_courses."""
    return {"name": name, "code": code, "start_at": start_at,
            "is_staff": is_staff, "is_admin": is_admin, "is_student": is_student}


def canvas_sign_in(client, email, courses, canvas_user_id=42, name=None, **profile):
    """Sign in through /authorized/ as Canvas user ``canvas_user_id``, enrolled in
    ``courses`` ({str(canvas course id): role(...)}), with Canvas mocked. Other
    keyword arguments are added to the Canvas profile."""
    profile = {"primary_email": email, "name": name or email.split("@")[0].title(), **profile}
    with patch(AUTHORIZE, return_value={"user": {"id": canvas_user_id}, "access_token": "token"}), \
         patch.object(canvas_service, "get_profile", return_value=profile), \
         patch.object(canvas_service, "get_user_courses", return_value=courses) as get_user_courses:
        response = client.get("/authorized/?code=abc&state=xyz")
    assert response.status_code == 302
    get_user_courses.assert_called_once_with(str(canvas_user_id), "token")
    return response

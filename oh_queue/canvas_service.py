"""The Canvas API calls made when someone signs in."""

import requests
from canvasapi import Canvas
from canvasapi.exceptions import CanvasException
from flask import current_app
from requests.adapters import HTTPAdapter

from oh_queue.fake_canvas import FakeCanvas
from oh_queue.models import can_be_offering

# What the app asks Canvas for at sign-in.
SCOPES = [
    "url:GET|/api/v1/users/:id",
    "url:GET|/api/v1/users/:user_id/courses",
    "url:GET|/api/v1/users/:user_id/profile",
]

# Enrollment types as the user courses endpoint reports them.
STAFF_ENROLLMENT_TYPES = {"ta", "teacher"}

# Seconds to wait for each Canvas request, as in seating and sections, so a hung
# Canvas can't hold a request thread for the server's whole timeout.
REQUEST_TIMEOUT = 10


class _TimeoutAdapter(HTTPAdapter):
    """Gives each request a timeout: canvasapi sets none and has no setting for one."""

    def __init__(self, timeout):
        super().__init__()
        self.timeout = timeout

    def send(self, request, **kwargs):
        kwargs["timeout"] = kwargs.get("timeout") or self.timeout
        return super().send(request, **kwargs)


def is_canvas_failure(error: Exception) -> bool:
    """Whether an error is Canvas refusing, failing or not answering in time."""
    return isinstance(error, (CanvasException, requests.RequestException))


def is_mock_canvas() -> bool:
    """Whether to use the fake Canvas (fake_canvas.py) rather than bCourses, as in
    seating and sections. Never in production, whatever the config says."""
    return bool(current_app.config.get("MOCK_CANVAS")) and current_app.config.get("ENV") != "prod"


def _client(access_token: str) -> Canvas | FakeCanvas:
    if is_mock_canvas():
        return FakeCanvas()
    client = Canvas(current_app.config["CANVAS_SERVER_URL"], access_token)
    session = client._Canvas__requester._session
    session.mount("https://", _TimeoutAdapter(REQUEST_TIMEOUT))
    session.mount("http://", _TimeoutAdapter(REQUEST_TIMEOUT))
    return client


def revoke_token(access_token: str):
    """Ask Canvas to revoke an access token, so it stops working before it
    expires (in about an hour), as sections does. Best effort: a Canvas error
    here mustn't replace the sign-in's own result."""
    if is_mock_canvas():
        return
    try:
        response = requests.delete(current_app.config["CANVAS_SERVER_URL"] + "login/oauth2/token",
                                   headers={"Authorization": f"Bearer {access_token}"}, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as error:
        current_app.logger.warning("Couldn't revoke a Canvas access token: %s", error)


def get_profile(user_id, access_token: str) -> dict:
    """Canvas profile with ``primary_email``, ``name``, ``short_name`` and, if the
    person shares them, ``pronouns``."""
    return _client(access_token).get_user(user_id).get_profile()


def _start_at(course):
    """The term's start, else the course's own start, else its creation, like seating."""
    term = getattr(course, "term", None) or {}
    return term.get("start_at") or getattr(course, "start_at", None) or getattr(course, "created_at", None)


def get_user_courses(user_id, access_token: str) -> dict:
    """The user's active Canvas courses and their role in each, as in sections.

    Returns ``{str(course id): {"name", "code", "start_at", "is_staff", "is_admin",
    "is_student"}}``. Staff are TAs and Teachers; admins are Teachers and Lead TAs.
    """
    courses = {}
    for c in _client(access_token).get_user(user_id).get_courses(
        enrollment_state="active", include=["term"], per_page=100
    ):
        enrollments = getattr(c, "enrollments", None) or []
        if not enrollments or not hasattr(c, "course_code"):
            continue  # courses the user can't see, or restricted by date
        if not can_be_offering(c.id):
            current_app.logger.info("Skipped Canvas course %s (%s): its ID is too big", c.id, c.name)
            continue
        types = {e["type"] for e in enrollments}
        roles = {e.get("role") for e in enrollments}
        courses[str(c.id)] = {
            "name": c.name,
            "code": c.course_code,
            "start_at": _start_at(c),
            "is_staff": bool(types & STAFF_ENROLLMENT_TYPES),
            "is_admin": "teacher" in types or "Lead TA" in roles,
            "is_student": "student" in types,
        }
    return courses

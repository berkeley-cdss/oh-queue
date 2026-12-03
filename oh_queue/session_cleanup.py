"""Delete expired sessions from the flask_sessions table.

Flask-Session deletes an expired session only when its cookie is sent again,
so sessions whose browsers never come back (including the one stored for
everyone who visits /login/) would stay forever. Each server process deletes
them at most every CLEANUP_INTERVAL, when a request comes in, as
close_abandoned_groups does in views.py, so no scheduler is needed.

Flask-Session's own SESSION_CLEANUP_N_REQUESTS isn't used: it cleans up on
random requests, in the request's database session, and a failed delete fails
the request. Its alternative, a `flask session_cleanup` command, would need a
scheduler.
"""

import threading
import time

import flask
from flask import current_app, request
from sqlalchemy import delete, or_

from oh_queue.models import db, utcnow

# Seconds between cleanups in each server process. Sessions expire after 2
# hours without a request, so an hour keeps the table to a few hours of them.
CLEANUP_INTERVAL = 60 * 60
# Seconds until a process tries again after a cleanup failed.
RETRY_INTERVAL = 5 * 60
# Requests that never clean up: the health check has a short timeout.
SKIPPED_PATHS = {"/health"}


class SessionCleanup:
    def __init__(self):
        self.next_at = 0.0
        self.lock = threading.Lock()

    def due(self) -> bool:
        """Whether this request should clean up, claiming the turn if so."""
        now = time.monotonic()
        with self.lock:
            if now < self.next_at:
                return False
            self.next_at = now + CLEANUP_INTERVAL
            return True

    def failed(self):
        with self.lock:
            self.next_at = time.monotonic() + RETRY_INTERVAL


def delete_expired_sessions() -> int:
    """Delete every expired session, and return how many there were.

    On a connection of its own, so the request's database session, and the
    rows it has already loaded (such as the course's offering), are untouched.
    """
    # Flask-Session's model; its expiry is in UTC without a time zone, like
    # utcnow's. It counts a session with no expiry as expired, so this does too.
    model = current_app.session_interface.sql_session_model
    statement = delete(model).where(or_(model.expiry.is_(None), model.expiry <= utcnow()))
    with db.engine.begin() as connection:
        return connection.execute(statement).rowcount


def clean_up_sessions_on_requests(app: flask.Flask):
    cleanup = SessionCleanup()
    app.extensions["session_cleanup"] = cleanup

    @app.before_request
    def clean_up_sessions():
        if request.path in SKIPPED_PATHS or not cleanup.due():
            return
        try:
            deleted = delete_expired_sessions()
        except Exception:
            # The request goes on without it, and the process tries again soon.
            cleanup.failed()
            app.logger.exception("Couldn't delete expired sessions")
            return
        if deleted:
            app.logger.info("Deleted %d expired sessions", deleted)

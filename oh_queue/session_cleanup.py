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

A cleanup deletes in batches, each in a transaction of its own, and at most
MAX_BATCHES of them, so a request never waits on a big backlog (such as the
one left from before cleanups started): the rest goes in later cleanups.
"""

import threading
import time

import flask
from flask import current_app, request
from sqlalchemy import delete, or_, select

from oh_queue.models import db, utcnow

# Seconds between cleanups in each server process. Sessions expire after 2
# hours without a request, so an hour keeps the table to a few hours of them.
CLEANUP_INTERVAL = 60 * 60
# Seconds until a process tries again after a cleanup failed.
RETRY_INTERVAL = 5 * 60
# Seconds after a process starts before its first cleanup, so the first
# requests to a new server instance aren't slowed by it.
STARTUP_DELAY = 60
# Sessions deleted per transaction, and transactions per cleanup.
BATCH_SIZE = 1000
MAX_BATCHES = 10
# Seconds until the next cleanup when one stopped with sessions left to delete.
BACKLOG_INTERVAL = 60
# Requests that never clean up: the health check has a short timeout.
SKIPPED_PATHS = {"/health"}


class SessionCleanup:
    def __init__(self):
        self.next_at = time.monotonic() + STARTUP_DELAY
        self.lock = threading.Lock()

    def due(self) -> bool:
        """Whether this request should clean up, claiming the turn if so."""
        now = time.monotonic()
        with self.lock:
            if now < self.next_at:
                return False
            self.next_at = now + CLEANUP_INTERVAL
            return True

    def again_in(self, seconds: float):
        with self.lock:
            self.next_at = time.monotonic() + seconds


def delete_expired_sessions() -> int:
    """Delete up to MAX_BATCHES batches of expired sessions, and return how
    many were deleted. Fewer than MAX_BATCHES * BATCH_SIZE means none are left.

    On a connection of its own, so the request's database session, and the
    rows it has already loaded (such as the course's offering), are untouched.
    """
    # Flask-Session's model; its expiry is in UTC without a time zone, like
    # utcnow's. It counts a session with no expiry as expired, so this does too.
    model = current_app.session_interface.sql_session_model
    now = utcnow()
    batch = (
        select(model.id)
        .where(or_(model.expiry.is_(None), model.expiry <= now))
        .limit(BATCH_SIZE)
        .scalar_subquery()
    )
    statement = delete(model).where(model.id.in_(batch))
    deleted = 0
    for _ in range(MAX_BATCHES):
        with db.engine.begin() as connection:
            count = connection.execute(statement).rowcount
        deleted += count
        if count < BATCH_SIZE:
            break
    return deleted


def skips_cleanup() -> bool:
    """Whether this request never cleans up: the health check, which has a short
    timeout, and static files and unknown URLs, which the schema check lets
    through even when the database doesn't match the migrations."""
    return request.path in SKIPPED_PATHS or request.url_rule is None or request.endpoint == "static"


def clean_up_sessions_on_requests(app: flask.Flask):
    cleanup = SessionCleanup()
    app.extensions["session_cleanup"] = cleanup

    @app.before_request
    def clean_up_sessions():
        if skips_cleanup() or not cleanup.due():
            return
        try:
            deleted = delete_expired_sessions()
        except Exception:
            # The request goes on without it, and the process tries again soon.
            cleanup.again_in(RETRY_INTERVAL)
            app.logger.exception("Couldn't delete expired sessions")
            return
        if deleted >= MAX_BATCHES * BATCH_SIZE:
            # Sessions may be left: the next request after a short wait goes on.
            cleanup.again_in(BACKLOG_INTERVAL)
        if deleted:
            app.logger.info("Deleted %d expired sessions", deleted)

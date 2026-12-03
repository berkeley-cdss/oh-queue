"""Delete expired sessions from the flask_sessions table.

Flask-Session deletes an expired session only when its cookie is sent again,
so sessions whose browsers never come back (including the one stored for
everyone who visits /login/) would stay forever. Each server instance deletes
them at most every CLEANUP_INTERVAL, when a request comes in, as
close_abandoned_groups does in views.py, so no scheduler is needed.
"""

import threading
import time

import flask
from flask import current_app

from oh_queue.models import db, utcnow

# Seconds between cleanups on each server instance. Sessions expire after 2
# hours without a request, so an hour keeps the table to a few hours of them.
CLEANUP_INTERVAL = 60 * 60
# Seconds until an instance tries again after a cleanup failed.
RETRY_INTERVAL = 5 * 60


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
    """Delete every expired session, and return how many there were."""
    # Flask-Session's model; its expiry is in UTC without a time zone, like utcnow's.
    model = current_app.session_interface.sql_session_model
    deleted = model.query.filter(model.expiry <= utcnow()).delete(synchronize_session=False)
    db.session.commit()
    return deleted


def clean_up_sessions_on_requests(app: flask.Flask):
    cleanup = SessionCleanup()
    app.extensions["session_cleanup"] = cleanup

    @app.before_request
    def clean_up_sessions():
        if not cleanup.due():
            return
        try:
            deleted = delete_expired_sessions()
        except Exception:
            # The request goes on without it, and the instance tries again soon.
            db.session.rollback()
            cleanup.failed()
            app.logger.exception("Couldn't delete expired sessions")
            return
        if deleted:
            app.logger.info("Deleted %d expired sessions", deleted)

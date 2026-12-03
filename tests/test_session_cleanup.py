import datetime
from unittest.mock import patch

from oh_queue import session_cleanup
from oh_queue.models import db, utcnow
from tests.conftest import COURSE, log_in


def sessions(app):
    with app.app_context():
        model = app.session_interface.sql_session_model
        return {row.session_id: row.expiry for row in model.query}


def expire_all(app):
    with app.app_context():
        model = app.session_interface.sql_session_model
        model.query.update({model.expiry: utcnow() - datetime.timedelta(minutes=1)})
        db.session.commit()


def make_due(app):
    app.extensions["session_cleanup"].next_at = 0.0


def test_expired_sessions_are_deleted(app, client):
    # A visit to /login/ stores a session, even for someone who never signs in.
    app.test_client().get("/login/")
    expire_all(app)
    [abandoned] = sessions(app)
    log_in(client)
    assert abandoned in sessions(app)
    make_due(app)
    client.get("/health")
    assert abandoned not in sessions(app)
    assert len(sessions(app)) == 1


def test_cleanup_runs_at_most_once_an_interval(app, client):
    make_due(app)
    with patch.object(session_cleanup, "delete_expired_sessions", return_value=0) as delete:
        client.get("/health")
        client.get("/health")
        client.get(COURSE + "/")
    delete.assert_called_once()


def test_a_failed_cleanup_doesnt_fail_the_request_and_is_tried_again_soon(app, client):
    make_due(app)
    with patch.object(session_cleanup, "delete_expired_sessions", side_effect=RuntimeError("down")):
        response = client.get("/health")
    assert response.status_code == 200
    cleanup = app.extensions["session_cleanup"]
    retry_in = cleanup.next_at - session_cleanup.time.monotonic()
    assert 0 < retry_in <= session_cleanup.RETRY_INTERVAL


def test_unexpired_sessions_are_kept(app, client):
    log_in(client)
    before = sessions(app).keys()
    make_due(app)
    app.test_client().get("/health")
    assert sessions(app).keys() == before

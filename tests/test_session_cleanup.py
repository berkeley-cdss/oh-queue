import datetime
from unittest.mock import patch

import pytest

from oh_queue import session_cleanup
from oh_queue.models import db, utcnow
from tests.conftest import COURSE, log_in


def sessions(app):
    with app.app_context():
        model = app.session_interface.sql_session_model
        return {row.session_id: row.expiry for row in model.query}


def expire_all(app, expiry="a minute ago"):
    with app.app_context():
        model = app.session_interface.sql_session_model
        if expiry == "a minute ago":
            expiry = utcnow() - datetime.timedelta(minutes=1)
        model.query.update({model.expiry: expiry})
        db.session.commit()


def make_due(app):
    app.extensions["session_cleanup"].next_at = 0.0


@pytest.mark.parametrize("expiry", ["a minute ago", None])
def test_expired_sessions_are_deleted(app, client, expiry):
    # A visit to /login/ stores a session, even for someone who never signs in.
    # Flask-Session counts one without an expiry as expired.
    app.test_client().get("/login/")
    expire_all(app, expiry)
    [abandoned] = sessions(app)
    log_in(client)
    assert abandoned in sessions(app)
    make_due(app)
    client.get("/")
    assert abandoned not in sessions(app)
    assert len(sessions(app)) == 1


def test_cleanup_runs_at_most_once_an_interval(app, client):
    make_due(app)
    with patch.object(session_cleanup, "delete_expired_sessions", return_value=0) as delete:
        client.get("/")
        client.get("/")
        client.get(COURSE + "/")
    delete.assert_called_once()


def test_a_failed_cleanup_doesnt_fail_the_request_and_is_tried_again_soon(app, client):
    make_due(app)
    with patch.object(session_cleanup, "delete_expired_sessions", side_effect=RuntimeError("down")):
        response = client.get("/")
    assert response.status_code == 200
    cleanup = app.extensions["session_cleanup"]
    retry_in = cleanup.next_at - session_cleanup.time.monotonic()
    assert 0 < retry_in <= session_cleanup.RETRY_INTERVAL


def test_unexpired_sessions_are_kept(app, client):
    log_in(client)
    before = set(sessions(app))
    make_due(app)
    client.get("/")
    assert before <= set(sessions(app))


def test_a_big_backlog_is_deleted_over_several_cleanups(app, client):
    for _ in range(5):
        app.test_client().get("/login/")
    expire_all(app)
    make_due(app)
    with patch.object(session_cleanup, "BATCH_SIZE", 2), patch.object(session_cleanup, "MAX_BATCHES", 2):
        client.get("/")
        # Four of the five went, and the rest go in a cleanup soon after.
        assert len(sessions(app)) == 1
        cleanup = app.extensions["session_cleanup"]
        again_in = cleanup.next_at - session_cleanup.time.monotonic()
        assert 0 < again_in <= session_cleanup.BACKLOG_INTERVAL
        make_due(app)
        client.get("/")
    assert sessions(app) == {}


def test_a_new_process_waits_before_its_first_cleanup():
    cleanup = session_cleanup.SessionCleanup()
    assert not cleanup.due()


@pytest.mark.parametrize("path", ["/health", "/static/missing.js", "/no-such-page/at/all"])
def test_some_requests_never_clean_up(app, client, path):
    # Static files and unknown URLs get past the schema check even when the
    # database doesn't match the migrations.
    make_due(app)
    with patch.object(session_cleanup, "delete_expired_sessions") as delete:
        client.get(path)
    delete.assert_not_called()

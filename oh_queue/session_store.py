"""Server-side sessions that stay gone once deleted.

Flask-Session saves the session at the end of every request, inserting its row
if there's none. So a request that read a session before signing in, logging
out or the session cleanup deleted it (an open page checking in meanwhile)
would save it back under its old ID, signed in as before. Here a session read
from the database isn't saved again once its row is gone, nor its cookie set. One given a new ID
(regenerate) or new to this request is saved as usual."""

import flask
from flask_session.sqlalchemy import SqlAlchemySessionInterface


class _SessionsStayDeleted(SqlAlchemySessionInterface):
    def open_session(self, app, request):
        session = super().open_session(app, request)
        # An empty session is never stored, so a non-empty one was read from its row.
        session.read_from_store = bool(session)
        session.read_sid = session.sid
        return session

    def _upsert_session(self, session_lifetime, session, store_id):
        if getattr(session, "read_from_store", False) and session.sid == session.read_sid:
            if self.sql_session_model.query.filter_by(session_id=store_id).first() is None:
                session.gone = True
                return
        super()._upsert_session(session_lifetime, session, store_id)

    def should_set_cookie(self, app, session):
        # Nor is its ID sent back: the response would replace the cookie of
        # the session that took its place (a sign-in in another tab).
        if getattr(session, "gone", False):
            return False
        return super().should_set_cookie(app, session)


def keep_deleted_sessions_deleted(app: flask.Flask):
    """Call after Session(app), which builds the interface this extends:
    building a second would define its table twice."""
    assert isinstance(app.session_interface, SqlAlchemySessionInterface)
    app.session_interface.__class__ = _SessionsStayDeleted

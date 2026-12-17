import time

import flask
import requests
from authlib.integrations.base_client import FrameworkIntegration, OAuthError
from authlib.integrations.flask_client import OAuth
from flask import abort, current_app, redirect, request, session, url_for
from flask_login import LoginManager, current_user, login_user, logout_user
from markupsafe import escape

from oh_queue import canvas_service
from oh_queue.errors import error_page
from oh_queue.models import User, db, with_email
from oh_queue.offering import current_offering, in_offering

AFTER_LOGIN_KEY = "after_login"
# Where Authlib keeps each sign-in that's under way until bCourses sends the
# person back: its OAuth state, not who anyone is.
OAUTH_STATE_PREFIX = "_state_canvas_"
# When the user last signed in through Canvas, in the session, as in sections.
SIGNED_IN_AT_KEY = "signed_in_at"
# Roles come from Canvas only at sign-in, so a sign-in older than this is
# refused and the user signs in again, picking up any role they've gained or
# lost, and keeping their API keys working (they need a recent sign-in; see
# api_keys.py). Overridable with the SIGN_IN_MAX_AGE config value, in seconds.
# Sessions also end sooner, after PERMANENT_SESSION_LIFETIME (2 hours) without
# a request, as in sections; an open queue page checks in every 10 seconds.
DEFAULT_SIGN_IN_MAX_AGE = 12 * 60 * 60


def _safe_next(target):
    # Only redirect back to paths on this site. Browsers read a backslash as a slash and drop tabs
    # and newlines, so /\evil.com and /<tab>/evil.com both go to //evil.com: refuse those too.
    if (
        target
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
        and not any(ord(c) < 32 or ord(c) == 127 for c in target)
    ):
        return target
    return None


def sign_in_expired() -> bool:
    """Whether this session's sign-in is too old to trust its Canvas roles, or
    has no sign-in time (sessions and remember cookies from before it was kept)."""
    signed_in_at = session.get(SIGNED_IN_AT_KEY)
    max_age = current_app.config.get("SIGN_IN_MAX_AGE", DEFAULT_SIGN_IN_MAX_AGE)
    return not isinstance(signed_in_at, (int, float)) or time.time() - signed_in_at > max_age


def forget_expired_sign_in() -> bool:
    """Whether this request's session names someone whose sign-in has expired
    (the user loader refused it). Signs them out, so they're told only once."""
    if current_user.is_authenticated or "_user_id" not in session:
        return False
    session.pop(SIGNED_IN_AT_KEY, None)
    logout_user()
    return True


def _new_session_id():
    """Give the session a new ID, and delete the old one's stored data, so a
    session ID someone had before signing in or out (one another site set in
    their browser, say) doesn't carry over. An empty session is left alone:
    nothing is stored under its ID, so Flask-Session already gave it a new one."""
    current_app.session_interface.regenerate(session)


def _start_new_session():
    """Sign out whoever this browser was signed in as, and empty the session
    under a new ID, keeping only the page to go back to after signing in and
    any other sign-in still under way (in another tab), which would otherwise
    fail with a mismatched state. At the start of sign-in, as in sections, so
    a sign-in that fails doesn't leave the browser signed in as someone else."""
    kept = {key: value for key, value in session.items()
            if key == AFTER_LOGIN_KEY or key.startswith(OAUTH_STATE_PREFIX)}
    # While the session still has its data: regenerate leaves an empty one alone.
    _new_session_id()
    session.clear()
    session.update(kept)
    # After clearing, so it can still mark a remember cookie from before for deletion.
    logout_user()


def _signed_in_since(state: dict) -> bool:
    """Whether this session signed in after Authlib saved a sign-in's state,
    which holds only when it expires."""
    started_at = state.get("exp", 0) - FrameworkIntegration.expires_in
    signed_in_at = session.get(SIGNED_IN_AT_KEY)
    return isinstance(signed_in_at, (int, float)) and signed_in_at >= started_at


def _after_login():
    return redirect(session.pop(AFTER_LOGIN_KEY, None) or url_for("offerings"))


def sign_in(canvas_id: str, email: str, name: str, courses: dict, is_global_admin: bool,
            pronouns: str | None = None):
    """Create or update the User for a Canvas user, and sign them in. The
    caller starts a new session first (_start_new_session, as finish_login
    does): this doesn't give the session a new ID, so signing in to one kept
    from before would let whoever knew its ID use it."""
    # Canvas ids are stable; emails can change, so they're only used to claim
    # someone moved from the per-course sites who hasn't signed in since.
    user = User.query.filter_by(canvas_id=canvas_id).one_or_none()
    email_owner = with_email(email)
    if user is None:
        if email_owner is not None and email_owner.canvas_id is not None:
            abort(403, f"{email} already belongs to a different bCourses account. "
                       "Contact the course staff.")
        user = email_owner or User(email=email)
        db.session.add(user)
        user.canvas_id = canvas_id
    elif email_owner is not None and email_owner is not user:
        if email_owner.canvas_id is None:
            # The same person, moved from a per-course site under their new email: merge them.
            user.absorb(email_owner)
        else:
            # Another bCourses account has this email; keep the one we have.
            email = user.email
    user.email = email
    user.name = name or email
    # Cleared when the person stops sharing them.
    user.pronouns = (pronouns or "").strip() or None
    user.canvas_courses = courses
    user.canvas_synced_at = int(time.time())
    user.is_global_admin = is_global_admin
    db.session.commit()
    # No remember cookie: it holds no time, so it would sign the user back in
    # with roles from their last sign-in for as long as the browser keeps it.
    login_user(user)
    session[SIGNED_IN_AT_KEY] = time.time()


def complete_login(token: dict):
    """Create or update the signed-in User from a Canvas OAuth token response.

    Revokes the response's access token afterwards, whether or not sign-in
    succeeds: the queue only uses it here, and Canvas would otherwise keep it
    valid until it expires. The caller starts a new session first, as for
    sign_in."""
    access_token = token["access_token"]
    try:
        _complete_login(str(token["user"]["id"]), access_token)
    finally:
        canvas_service.revoke_token(access_token)


def _complete_login(canvas_user_id: str, access_token: str):
    profile = canvas_service.get_profile(canvas_user_id, access_token)
    email = profile.get("primary_email") or profile.get("login_id")
    if not email:
        abort(403, "Your bCourses profile has no email address, which the queue needs to sign you in. "
                   "Add one in bCourses, or ask your course staff.")
    courses = canvas_service.get_user_courses(canvas_user_id, access_token)
    override_id = current_app.config.get("ADMIN_OVERRIDE_CANVAS_COURSE_ID")
    sign_in(canvas_user_id, email, profile.get("name"), courses,
            is_global_admin=override_id is not None and str(override_id) in courses,
            pronouns=profile.get("pronouns"))


def finish_login(token: dict, keep_newer_sign_in: bool = False):
    """Sign in from a Canvas OAuth token response, then go back to the page the
    person came from. The dev login (dev_login.py) uses it too.

    ``keep_newer_sign_in``: another tab finished signing in after this sign-in
    started. If this one fails, that one stays signed in (under the session's
    new ID), as when this one is cancelled."""
    kept = dict(session) if keep_newer_sign_in else None
    _start_new_session()
    try:
        complete_login(token)
    except Exception as error:
        if kept is not None:
            session.clear()
            session.update(kept)
        if not canvas_service.is_canvas_failure(error):
            raise
        # Before anything is saved: the Canvas calls come first. Whoever was
        # signed in before is signed out, though.
        current_app.logger.warning("Couldn't get a signing-in user's profile or courses from Canvas: %s", error)
        return error_page("Couldn't sign you in",
                          "bCourses signed you in, but the queue couldn't get your profile and courses from it. "
                          "Try again in a few minutes.", 502)
    return _after_login()


def sync_offering_role(user: User) -> bool:
    """Bring the user's role in the current offering in line with Canvas.

    Returns False if the user isn't enrolled in the offering's Canvas course.
    """
    if user.is_global_admin:
        return True
    offering = current_offering()
    roles = user.canvas_roles_in(offering.canvas_id)
    if roles is None:
        return False
    is_staff, is_admin = roles
    if (offering.key in user.staff_offerings, offering.key in user.admin_offerings,
            user.is_member_of(offering.key)) != (is_staff, is_admin, True):
        user.set_role(offering.key, is_staff=is_staff, is_admin=is_admin)
        db.session.commit()
    return True


def create_login_client(app: flask.Flask):
    login_manager = LoginManager()
    login_manager.init_app(app)

    oauth = OAuth(app)
    canvas_server_url = app.config["CANVAS_SERVER_URL"]
    canvas = oauth.register(
        "canvas",
        client_id=app.config["CANVAS_CLIENT_ID"],
        client_secret=app.config["CANVAS_CLIENT_SECRET"],
        access_token_url=canvas_server_url + "login/oauth2/token",
        authorize_url=canvas_server_url + "login/oauth2/auth",
        client_kwargs={
            "scope": " ".join(canvas_service.SCOPES),
            # Canvas expects the client credentials in the POST body.
            "token_endpoint_auth_method": "client_secret_post",
        },
    )

    @login_manager.user_loader
    def load_user(session_id):
        user_id = User.parse_session_id(session_id)
        if user_id is None or sign_in_expired():
            # A remember cookie from before sign-ins expired: Flask-Login
            # deletes it after this request, rather than reading it on every one.
            if current_app.config.get("REMEMBER_COOKIE_NAME", "remember_token") in request.cookies:
                session["_remember"] = "clear"
            return None
        user = db.session.get(User, user_id)
        if user is not None and in_offering() and not sync_offering_role(user):
            # Sign-in only reads active enrollments, so someone just added to the
            # course must accept the bCourses invitation before signing in again.
            abort(403, "You aren't enrolled in this course on bCourses. If you were just added, "
                       "accept the invitation in bCourses, then log out and sign in again.")
        return user

    @login_manager.unauthorized_handler
    def unauthorized():
        return redirect(url_for("login", next=request.full_path.rstrip("?")))

    # Same routes as seating and sections.
    @app.route("/login/")
    def login():
        session[AFTER_LOGIN_KEY] = _safe_next(request.args.get("next"))
        if canvas_service.is_mock_canvas():
            return redirect(url_for("dev_login"))
        return canvas.authorize_redirect(url_for("authorized", _external=True))

    @app.route("/authorized/")
    def authorized():
        # Whether to sign out whoever is signed in if this sign-in fails: only
        # if this browser started it (its state is in the session) and no
        # sign-in has finished since (in another tab, which keeps this tab's
        # state). Read first, as Authlib drops the state before asking Canvas
        # for the token.
        state_key = OAUTH_STATE_PREFIX + (request.args.get("state") or "")
        state = session.get(state_key)
        newer_sign_in = isinstance(state, dict) and _signed_in_since(state)
        started_here = isinstance(state, dict) and not newer_sign_in
        try:
            token = canvas.authorize_access_token()
        except (OAuthError, requests.RequestException) as error:
            # bCourses sent the person back without signing them in (they
            # cancelled, say), or Canvas refused or didn't answer the token
            # request: sign out whoever was signed in, as a sign-in that fails
            # later does. Only for a sign-in this browser started: anyone can
            # link here, and a link mustn't sign people out.
            if started_here:
                session.pop(state_key, None)
                _start_new_session()
            if isinstance(error, requests.RequestException):
                current_app.logger.warning("Couldn't get a signing-in user's token from Canvas: %s", error)
                return error_page("Couldn't sign you in",
                                  "bCourses didn't answer the queue. Try again in a few minutes.", 502)
            # The error comes from query parameters anyone can put in a link: escape it.
            return f"Access denied: {escape(error.description or error.error or 'unknown error')}", 403
        return finish_login(token, keep_newer_sign_in=newer_sign_in)

    # A POST, so a link or image on another site can't sign people out.
    @app.route("/logout/", methods=["POST"])
    def logout():
        session.pop(SIGNED_IN_AT_KEY, None)
        logout_user()
        _new_session_id()
        return redirect(url_for("index"))

"""Configuration, all from environment variables (see .env.example)."""

import os

basedir = os.path.abspath(os.path.dirname(__file__))

# dev or prod. Required, so a deployment that forgets it doesn't get the
# development settings (like the fake Canvas).
ENV = os.getenv("ENV", "").lower()
if ENV not in ("dev", "prod"):
    raise RuntimeError("Set ENV to dev or prod.")


def required(name, dev_default=None):
    """An environment variable that must be set outside development."""
    value = os.getenv(name)
    if value:
        return value
    if ENV == "dev" and dev_default is not None:
        return dev_default
    raise RuntimeError(f"Set {name}.")


DEBUG = ENV == "dev"
SECRET_KEY = required("SECRET_KEY", dev_default="DEV")

# The largest request body Flask accepts; bigger ones get a 413. Far more than
# any form here sends, but it stops someone posting megabytes of text.
MAX_CONTENT_LENGTH = 1024 * 1024

if ENV != "dev":
    # The __Host- prefix makes browsers refuse the cookie unless this site set
    # it, Secure and for the whole site, so another berkeley.edu subdomain
    # can't put a session ID of its choosing in someone's browser. (Browsers
    # ignore Flask-Session's deletion of the cookie when a session empties,
    # since it isn't marked Secure, so the cookie stays; its stored session is
    # deleted, so it's given a new ID the next time it's sent.)
    SESSION_COOKIE_NAME = "__Host-session"
    SESSION_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Sign-ins expire after login.DEFAULT_SIGN_IN_MAX_AGE, or after the session's
    # 2 hours without a request, and Flask-Login's remember cookie is no longer
    # set. Any left in browsers are refused and deleted the first time they're
    # sent (see login.load_user); until then they get the same protection as
    # the session cookie.
    REMEMBER_COOKIE_SECURE = True
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"


def _cloud_sql_creator(instance, user, db):
    """Connect to Cloud SQL with IAM database authentication, as the service
    account the app runs as, so no database password is stored. Copied from
    sections (server/config.py).

    Cloud Run's built-in /cloudsql socket can't do IAM login, hence the connector.
    """
    import threading

    from google.cloud.sql.connector import Connector

    connector = None
    lock = threading.Lock()

    def connect():
        # Made on the first connection, not when this module is imported, so
        # loading the settings doesn't look up Google credentials.
        nonlocal connector
        with lock:
            if connector is None:
                # Lazy refresh suits Cloud Run, where CPU is throttled between requests.
                connector = Connector(refresh_strategy="lazy")
        return connector.connect(instance, "pg8000", user=user, db=db, enable_iam_auth=True)

    return connect


# The database: Cloud SQL with IAM auth (CLOUD_SQL_INSTANCE, DB_USER, DB_NAME)
# when deployed, otherwise DATABASE_URL, or in development a local SQLite file.
# hide_parameters leaves a failed statement's values, which can be session IDs or
# students' details, out of the error SQLAlchemy logs. Postgres's own message can
# still quote a row or key.
SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "hide_parameters": True}
CLOUD_SQL_INSTANCE = os.getenv("CLOUD_SQL_INSTANCE")
if CLOUD_SQL_INSTANCE:
    SQLALCHEMY_DATABASE_URI = "postgresql+pg8000://"
    SQLALCHEMY_ENGINE_OPTIONS["creator"] = _cloud_sql_creator(
        CLOUD_SQL_INSTANCE, required("DB_USER"), required("DB_NAME")
    )
else:
    SQLALCHEMY_DATABASE_URI = required(
        "DATABASE_URL", dev_default="sqlite:///" + os.path.join(basedir, "app.db")
    )
if not SQLALCHEMY_DATABASE_URI.startswith("sqlite"):
    # A hard cap on each gunicorn worker's connections, which README.md's
    # "Production scaling" budget counts on (SQLAlchemy's default allows 15).
    # Each of the worker's threads (Dockerfile) holds one for its request's
    # session, and the overflow one is session_cleanup's, which opens a second
    # so its commits leave the request's session alone; its lock lets only one
    # thread at a time clean up. With none, the cleaning thread would wait for
    # a connection until pool_timeout whenever every thread had a request.
    threads = int(os.getenv("GUNICORN_THREADS") or 8)
    if threads < 1:
        # QueuePool takes a pool_size of 0 to mean no limit at all.
        raise RuntimeError(f"GUNICORN_THREADS must be 1 or more, not {threads}")
    SQLALCHEMY_ENGINE_OPTIONS.update(pool_size=threads, max_overflow=1)
SQLALCHEMY_TRACK_MODIFICATIONS = False

# As in seating and sections, development uses the fake Canvas
# (oh_queue/fake_canvas.py) unless MOCK_CANVAS=false, so a fresh checkout can
# sign in through /dev_login/ without Canvas credentials. Production always
# uses real Canvas, and needs its developer key.
MOCK_CANVAS = ENV == "dev" and (os.getenv("MOCK_CANVAS") or "true").lower() == "true"
CANVAS_SERVER_URL = os.getenv(
    "CANVAS_SERVER_URL", "https://ucberkeleysandbox.instructure.com/"
)
CANVAS_CLIENT_ID = os.getenv("CANVAS_CLIENT_ID") if MOCK_CANVAS else required("CANVAS_CLIENT_ID")
CANVAS_CLIENT_SECRET = os.getenv("CANVAS_CLIENT_SECRET") if MOCK_CANVAS else required("CANVAS_CLIENT_SECRET")
# Optional: members of this Canvas course are staff and admin in every course.
ADMIN_OVERRIDE_CANVAS_COURSE_ID = os.getenv("ADMIN_OVERRIDE_CANVAS_COURSE_ID")
ADMIN_OVERRIDE_CANVAS_COURSE_ID = int(ADMIN_OVERRIDE_CANVAS_COURSE_ID) if ADMIN_OVERRIDE_CANVAS_COURSE_ID else None

# How long, in seconds, an API key keeps working after its owner's last sign-in
# (oh_queue/api_keys.py), since bCourses roles are only read at sign-in.
API_KEY_ROLE_MAX_AGE = int(os.getenv("API_KEY_ROLE_MAX_AGE") or 7 * 24 * 60 * 60)
# Proxies in front of Cloud Run that append to X-Forwarded-For, so failed API
# key attempts are counted per client: 0 when it's reached directly, 1 behind a
# Google load balancer.
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS") or 0)
if TRUSTED_PROXY_HOPS < 0:
    raise RuntimeError(f"TRUSTED_PROXY_HOPS must be 0 or more, not {TRUSTED_PROXY_HOPS}")

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "3000"))

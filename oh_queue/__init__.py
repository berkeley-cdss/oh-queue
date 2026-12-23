import logging
import os

from flask_session import Session
from datetime import timedelta
from oh_queue.api_keys import init_api_keys
from oh_queue.cross_origin import refuse_cross_origin_requests
from oh_queue.errors import register_error_handlers
from oh_queue.dev_login import create_dev_login_page
from oh_queue.login import create_login_client
from oh_queue.offerings import create_offering_pages
from oh_queue.schema_check import check_schema_before_requests
from oh_queue.security_headers import add_security_headers
from oh_queue.sentry import init_sentry
from oh_queue.session_cleanup import clean_up_sessions_on_requests
from oh_queue.session_store import keep_deleted_sessions_deleted

# Flask-related stuff

from flask import Flask, request
from flask_compress import Compress
from werkzeug.middleware.proxy_fix import ProxyFix

from oh_queue.vite import vite_tags
from oh_queue.models import db

logging.basicConfig(level=logging.INFO)

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations")

# Initialize the application
app = Flask(__name__)
app.config.from_object("config")
init_sentry(app)
app.url_map.strict_slashes = False
# Behind Cloud Run's proxy, so external URLs (like the Canvas login callback) are https.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)

app.jinja_env.globals.update({"vite_tags": vite_tags})

db.init_app(app)

# Before the other before_request hooks, so a forged post reaches no view. (The
# course pages still look up the offering first: URL value preprocessors run
# before these hooks.)
refuse_cross_origin_requests(app)

# Initialize Canvas login and the pages for choosing a course
create_login_client(app)
create_dev_login_page(app)
create_offering_pages(app)
register_error_handlers(app)
init_api_keys(app)
add_security_headers(app)

# Configure server-side sessions
app.config['SESSION_TYPE'] = 'sqlalchemy'
app.config['SESSION_SQLALCHEMY'] = db
app.config['SESSION_SQLALCHEMY_TABLE'] = 'flask_sessions'
app.config['SESSION_PERMANENT'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=2)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = not app.debug
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
Session(app)
keep_deleted_sessions_deleted(app)

# A database that doesn't match the migrations gets an explanation rather than
# errors from its first query (see schema_check.py).
check_schema_before_requests(app, MIGRATIONS_DIR)

# Expired sessions are deleted now and then (see session_cleanup.py). The
# schema check runs first, as a URL value preprocessor.
clean_up_sessions_on_requests(app)


# For Cloud Run and the Dockerfile's health check.
@app.route("/health")
def health():
    return "ok"


# Import views, which need the app set up first
import oh_queue.views  # noqa: E402


# Vite's build (oh_queue/vite.py) puts a hash of each file's contents in its
# name, so a file at one of these paths never changes: a new build gets new
# names, which the course page links to.
HASHED_STATIC_PREFIX = "dist/assets/"
# A year, the longest caches honour.
HASHED_STATIC_MAX_AGE = 365 * 24 * 60 * 60


# Caching
@app.after_request
def after_request(response):
    if request.endpoint == "static" and response.status_code < 400:
        filename = (request.view_args or {}).get("filename", "")
        # Not a path that leaves the folder with "..": it could name a file without a hash.
        if filename.startswith(HASHED_STATIC_PREFIX) and ".." not in filename.split("/"):
            # Kept until it's gone: the bundle isn't downloaded again on each
            # page. Private, as the response can carry a signed-in person's
            # session cookie, which a shared cache mustn't keep and hand out.
            # Public and Expires come from send_file if a file-cache age is set.
            response.cache_control.no_cache = None
            response.cache_control.public = None
            # Not response.expires = None: Werkzeug writes the current time.
            response.headers.pop("Expires", None)
            response.cache_control.private = True
            response.cache_control.max_age = HASHED_STATIC_MAX_AGE
            response.cache_control.immutable = True
        # Other static files keep Flask's no-cache, so browsers check for a
        # newer one (an unchanged file is a 304, not a download).
        return response
    # Pages and API responses hold the queue, which changes all the time.
    response.cache_control.no_store = True
    return response


Compress(app)

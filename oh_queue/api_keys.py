"""Per-person API keys, scoped to one offering, as in sections (server/api_keys.py).

A course admin makes a key on their course's API Keys admin page. It's sent as
``Authorization: Bearer <key>`` to /offerings/<canvas course id>/api/sudo/<name>
and works only there, and only while its owner is still an admin in that course.

Roles come from Canvas only when someone signs in, so a key also stops working
once its owner's last sign-in is older than API_KEY_ROLE_MAX_AGE; signing in
again picks up any role they've lost, and starts the key working again.
"""

import hashlib
import logging
import secrets
import sys
import threading
import math
import re
import time
from collections import OrderedDict, deque

from flask import Flask, abort, current_app, make_response, request

from oh_queue.models import ApiKey, User, db
from oh_queue.offering import current_offering, get_course

KEY_PREFIX = "ohqueue_"
# What create_key makes: the prefix, then 32 random bytes in URL-safe base64.
KEY_SHAPE = re.compile(re.escape(KEY_PREFIX) + r"[A-Za-z0-9_-]{43}")
# Long enough to tell keys apart in a list, short enough to give nothing away.
HINT_LENGTH = 4
DEFAULT_ROLE_MAX_AGE = 7 * 24 * 60 * 60
# Failed key attempts allowed from one client before its invalid keys are
# refused for a while. Valid keys always work, so bad keys from a shared
# address can't lock out scripts with real ones. That also means the limit
# doesn't slow guessing: past it, a wrong key gets 429 and a right one works.
# Keys are 256-bit random, so they can't be guessed anyway. Kept per server
# instance.
DEFAULT_FAILURE_LIMIT = 10
DEFAULT_FAILURE_WINDOW = 15 * 60
# Proxies in front of Cloud Run that append to X-Forwarded-For: 0 when it's
# reached directly, 1 behind a Google load balancer.
DEFAULT_TRUSTED_PROXY_HOPS = 0

# Every request made with a key is logged here. Its own handler, at INFO, so
# the log doesn't depend on how the app's logger is configured under gunicorn.
# The handler is replaced, not added, so importing this module again doesn't
# log everything twice.
_handler = logging.StreamHandler(sys.stderr)
_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
audit_log = logging.getLogger("oh_queue.api_keys")
audit_log.handlers = [_handler]
audit_log.setLevel(logging.INFO)
audit_log.propagate = False


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(owner: User, name: str) -> tuple[ApiKey, str]:
    """A new key for ``owner`` in the current offering, and the key itself,
    which isn't stored and can't be shown again."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    api_key = ApiKey(course=get_course(), owner=owner, name=name, key_hash=hash_key(key),
                     hint=key[-HINT_LENGTH:], created_at=int(time.time()))
    db.session.add(api_key)
    return api_key, key


def client_address() -> str:
    """The address the failure limit counts against.

    Each proxy appends the address it was reached from to X-Forwarded-For, so
    Cloud Run's entry is last and each trusted proxy in front of it adds one
    more. The client is the entry just before those; anything earlier came
    from the client and can't be trusted.
    """
    headers = request.headers.getlist("X-Forwarded-For")
    if not headers:
        return request.remote_addr or ""
    # Split on commas alone. request.access_route also parses quoted strings,
    # so a stray quote from the client would empty the whole list.
    route = [entry.strip() for entry in ",".join(headers).split(",")]
    hops = current_app.config.get("TRUSTED_PROXY_HOPS", DEFAULT_TRUSTED_PROXY_HOPS)
    # Fewer entries than proxies means the request skipped one; use the oldest.
    return route[max(len(route) - 1 - hops, 0)]


class FailureLimiter:
    """Counts failed key attempts per client in a sliding window, as in sections.

    Only clients with failures still in the window are kept, in the order of
    their latest failure, so expired clients are always at the front and each
    check forgets them without looking at the rest. Each client keeps only its
    latest ``limit`` failures, which are all a check needs."""

    def __init__(self, limit: int, window: float):
        if limit < 1:
            raise ValueError(f"The failure limit must be at least 1, not {limit}")
        self.limit, self.window = limit, window
        self.failures: OrderedDict[str, deque] = OrderedDict()
        self.lock = threading.Lock()

    def _prune(self, now: float):
        """Forget clients whose latest failure has left the window."""
        while self.failures:
            client, attempts = next(iter(self.failures.items()))
            if attempts[-1] > now - self.window:
                break
            del self.failures[client]

    def retry_after(self, client: str) -> int:
        """Seconds until ``client`` may try again: 0 if it isn't limited."""
        with self.lock:
            now = time.monotonic()
            self._prune(now)
            attempts = self.failures.get(client)
            # Limited while the oldest of its latest ``limit`` failures is in the window.
            if attempts is None or len(attempts) < self.limit or attempts[0] <= now - self.window:
                return 0
            return max(math.ceil(attempts[0] + self.window - now), 1)

    def record(self, client: str):
        with self.lock:
            now = time.monotonic()
            self._prune(now)
            self.failures.setdefault(client, deque(maxlen=self.limit)).append(now)
            self.failures.move_to_end(client)


def init_api_keys(app: Flask):
    app.extensions["api_key_failures"] = FailureLimiter(
        app.config.get("API_KEY_FAILURE_LIMIT", DEFAULT_FAILURE_LIMIT),
        app.config.get("API_KEY_FAILURE_WINDOW", DEFAULT_FAILURE_WINDOW),
    )


def _refuse(status: int, message: str, *, failed_attempt: bool, headers=None):
    client = client_address()
    if failed_attempt:
        current_app.extensions["api_key_failures"].record(client)
    audit_log.warning("refused %s %s from %s: %s", request.method, request.path, client, message)
    if headers:
        # errors.py fills in the JSON body; this only adds the headers.
        abort(make_response({"success": False, "message": message}, status, headers))
    abort(status, message)


def refuse_request(api_key: ApiKey, status: int, message: str):
    """Refuse a request made with a valid key, e.g. for a malformed body, and
    log it like the key's other requests."""
    audit_log.warning("key %d (%r, owner %s) in %s refused %s %s from %s: %s", api_key.id, api_key.name,
                      api_key.owner.email, api_key.course, request.method, request.path, client_address(),
                      message)
    abort(status, message)


def authenticate() -> ApiKey:
    """The key this request was made with, if it's valid for the current
    offering and its owner is still an admin there; otherwise abort."""
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    key = key.strip()
    well_formed = scheme.lower() == "bearer" and bool(key)
    # Only something shaped like a key is looked up, so a client sending
    # anything else costs no query.
    api_key = None
    if well_formed and KEY_SHAPE.fullmatch(key):
        api_key = ApiKey.query.filter_by(key_hash=hash_key(key)).one_or_none()
    # A revoked key, or another course's, is refused like one that doesn't exist.
    if api_key is None or api_key.revoked_at is not None or api_key.course != get_course():
        # The limit only cuts log noise from clients that keep failing; it's
        # not a security control. Keys are too long to guess, and a limited
        # client still gets 200 for a valid key, so it learns the same thing
        # it would without the limit. Only invalid keys are limited, so
        # failures from a shared address (a campus network, say) can't lock
        # out scripts with valid keys.
        retry_after = current_app.extensions["api_key_failures"].retry_after(client_address())
        if retry_after:
            _refuse(429, f"Too many failed API key attempts. Try again in {retry_after} seconds.",
                    failed_attempt=False, headers={"Retry-After": str(retry_after)})
        if not well_formed:
            _refuse(401, "Send your API key as \"Authorization: Bearer <key>\".", failed_attempt=True)
        _refuse(401, "That API key isn't valid for this course.", failed_attempt=True)

    owner = api_key.owner
    max_age = current_app.config.get("API_KEY_ROLE_MAX_AGE", DEFAULT_ROLE_MAX_AGE)
    synced_at = owner.canvas_synced_at
    if synced_at is None or time.time() - synced_at > max_age:
        _refuse(403, f"This API key's owner, {owner.email}, needs to sign in to the queue again "
                     "so their bCourses role can be checked.", failed_attempt=False)
    roles = owner.canvas_roles_in(current_offering().canvas_id)
    if not owner.is_global_admin and not (roles is not None and roles[1]):
        _refuse(403, f"This API key's owner, {owner.email}, is no longer an admin in this course.",
                failed_attempt=False)
    return api_key


def record_use(api_key: ApiKey, endpoint: str):
    api_key.last_used_at = int(time.time())
    db.session.commit()
    audit_log.info("key %d (%r, owner %s) in %s called %s from %s", api_key.id, api_key.name,
                   api_key.owner.email, api_key.course, endpoint, client_address())

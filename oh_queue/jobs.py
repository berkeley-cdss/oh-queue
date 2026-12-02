import hmac
from functools import wraps

from flask import Flask, abort, current_app, request


def check_jobs_secret():
    """Refuse a job unless the request sends JOBS_SECRET, as the scheduler does
    in its Authorization header. With no JOBS_SECRET, no job runs."""
    secret = current_app.config.get("JOBS_SECRET")
    if not secret:
        abort(403, "Jobs are turned off: set JOBS_SECRET to run them.")
    scheme, _, sent = request.headers.get("Authorization", "").partition(" ")
    # compare_digest takes as long whatever the secret's first wrong character.
    if scheme.lower() != "bearer" or not hmac.compare_digest(sent.strip().encode(), secret.encode()):
        abort(401, "Send the jobs secret as \"Authorization: Bearer <secret>\".")


def job(app: Flask, endpoint):
    """Run the decorated function on a POST to ``/jobs/<endpoint>`` that sends
    JOBS_SECRET, for a scheduler to call."""

    def decorator(func):
        @wraps(func)
        def wrapped():
            check_jobs_secret()
            func()
            return ""

        app.add_url_rule(
            f"/jobs/{endpoint}",
            func.__name__ + "_job",
            wrapped,
            strict_slashes=False,
            methods=["POST"],
        )

        return func

    return decorator

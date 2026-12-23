"""Error reports and performance traces, sent to Sentry, as in seating and sections.

Only deployments report, and only with SENTRY_DSN set: development and the
tests never do.

Reports must not hold access tokens, session IDs or students' details. An error's
message can quote any of them, so reports have only what is listed here: an
error's type and traceback, the log message as written in the code, and the
request's method and address. The rest is in the logs, next to a line with the
report's ID. Log errors with %s placeholders, not f-strings, whose
values would be sent.
"""

import logging
import os
import random
import threading

import flask

# The share of requests traced for performance.
TRACE_RATE = 0.2

logger = logging.getLogger(__name__)
# Held by the request that is waiting for error reports to be sent.
sending = threading.Lock()


def clean_request(event, hint=None):
    """Only the method and the address without its query string: Canvas's sign-in
    codes come back in the query string, and headers can repeat it."""
    sent = event.get("request") or {}
    event["request"] = {name: sent[name] for name in ("method", "url") if name in sent}
    return event


def clean_error(event, hint=None):
    """An error's type and traceback, without its message. Called while the error
    is being reported, during the request."""
    for exception in (event.get("exception") or {}).get("values") or []:
        exception["value"] = None
    log = event.get("logentry")
    if log:
        # The text as it is in the code, before its values are filled in.
        event["logentry"] = {"message": log.get("message")}
    # Values passed to the logger.
    event.pop("extra", None)
    if flask.has_request_context():
        flask.g.sentry_error_reported = True
    logger.warning("Reported the error logged next to this to Sentry, as event %s", event["event_id"])
    return clean_request(event)


def send_errors_before_answering(error=None):
    """Sentry sends from a background thread, which Cloud Run gives almost no CPU
    once the response is sent, so wait for an error's report to go. Traces
    aren't worth the wait: some may be lost."""
    if not flask.g.pop("sentry_error_reported", False):
        return
    # One request at a time: the SDK has them wait in turn, so if Sentry is slow
    # while many requests fail, they'd hold up every thread.
    if sending.acquire(blocking=False):
        import sentry_sdk

        try:
            sentry_sdk.flush(timeout=2)
        finally:
            sending.release()


def should_trace(context):
    """Whether to trace a request. Decided here rather than by giving Sentry the
    rate, which lets a request's own headers decide. Not the queue
    page's polls (src/socket.js), which would be nearly all of the traces."""
    path = context.get("wsgi_environ", {}).get("PATH_INFO", "")
    return not (path.startswith("/health") or path.endswith("/api/connect")) and random.random() < TRACE_RATE


def init_sentry(app: flask.Flask):
    dsn = os.getenv("SENTRY_DSN")
    if app.config["ENV"] == "dev" or not dsn:
        return

    import sentry_sdk
    from sentry_sdk.integrations.stdlib import StdlibIntegration

    # Staging and PR previews run with ENV=prod, like production, so ENV can't
    # tell them apart. Production's workflow sets SENTRY_ENVIRONMENT; a
    # deployment that doesn't say isn't production.
    environment = "preview" if os.getenv("PREVIEW_PR") else os.getenv("SENTRY_ENVIRONMENT") or "staging"
    sentry_sdk.init(
        # Names the Sentry project to report to.
        dsn=dsn,
        environment=environment,
        # Production sets SENTRY_RELEASE to the release tag and previews to the
        # PR's commit, so an error can be traced to the deploy that brought it.
        # Otherwise Cloud Run's revision name (K_REVISION) still tells deploys apart.
        release=os.getenv("SENTRY_RELEASE") or os.getenv("K_REVISION"),
        # Every error is reported; only performance data is sampled, as tracing
        # and profiling cost some latency and memory. Each traced request is profiled.
        traces_sampler=should_trace,
        profiles_sample_rate=1.0,
        # Don't join traces started outside our Sentry organization, or send ours
        # to other services.
        strict_trace_continuation=True,
        trace_propagation_targets=[],
        # Variables can hold Canvas access tokens, and forms students' details.
        include_local_variables=False,
        max_request_body_size="never",
        before_send=clean_error,
        before_send_transaction=clean_request,
        # What led up to an error: log lines, which can name people, and SQL.
        max_breadcrumbs=0,
        # Records the address of each request to another service.
        disabled_integrations=[StdlibIntegration],
    )
    app.teardown_request(send_errors_before_answering)

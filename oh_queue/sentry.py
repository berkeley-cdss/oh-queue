"""Error reports and performance traces, sent to Sentry, as in seating.

Only deployments report, and only with SENTRY_DSN set: development and the
tests never do.
"""

import os

import flask


def init_sentry(app: flask.Flask):
    dsn = os.getenv("SENTRY_DSN")
    if app.config["ENV"] == "dev" or not dsn:
        return

    import sentry_sdk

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
        # Leave variables' values out of tracebacks: they can hold Canvas access
        # tokens, which Sentry's own filter misses under most names, and
        # students' details.
        include_local_variables=False,
        # Every error is reported; only performance data is sampled. Tracing and
        # profiling cost some latency and memory, so trace 1 request in 5 and
        # profile each traced one.
        traces_sample_rate=0.2,
        profiles_sample_rate=1.0,
    )

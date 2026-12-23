"""Which deployments report to Sentry (oh_queue/sentry.py), and how their errors are labelled."""

import flask
import pytest
import sentry_sdk

from oh_queue.sentry import init_sentry

DSN = "https://key@example.ingest.sentry.io/1"


@pytest.fixture()
def sentry_inits(monkeypatch):
    """The arguments of each sentry_sdk.init call, which isn't made."""
    calls = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    for name in ("SENTRY_ENVIRONMENT", "SENTRY_RELEASE", "K_REVISION", "PREVIEW_PR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SENTRY_DSN", DSN)
    return calls


def init(env="prod"):
    app = flask.Flask(__name__)
    app.config["ENV"] = env
    init_sentry(app)


def test_production_reports(monkeypatch, sentry_inits):
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "production")
    init()
    [call] = sentry_inits
    assert call["dsn"] == DSN
    assert call["environment"] == "production"
    assert call["traces_sample_rate"] == 0.2
    assert call["include_local_variables"] is False


def test_development_never_reports(sentry_inits):
    init("dev")
    assert sentry_inits == []


@pytest.mark.parametrize("dsn", [None, ""])
def test_nothing_reports_without_a_dsn(monkeypatch, sentry_inits, dsn):
    if dsn is None:
        monkeypatch.delenv("SENTRY_DSN")
    else:
        # What the workflows pass if the repository has no SENTRY_DSN variable.
        monkeypatch.setenv("SENTRY_DSN", dsn)
    init()
    assert sentry_inits == []


def test_a_deployment_that_does_not_say_reports_as_staging(sentry_inits):
    init()
    assert sentry_inits[0]["environment"] == "staging"


def test_previews_report_as_their_own_environment(monkeypatch, sentry_inits):
    monkeypatch.setenv("PREVIEW_PR", "42")
    init()
    assert sentry_inits[0]["environment"] == "preview"


def test_the_release_is_the_deployed_one(monkeypatch, sentry_inits):
    monkeypatch.setenv("K_REVISION", "oh-00042-abc")
    monkeypatch.setenv("SENTRY_RELEASE", "v1.2.0")
    init()
    assert sentry_inits[0]["release"] == "v1.2.0"


def test_the_release_falls_back_to_the_cloud_run_revision(monkeypatch, sentry_inits):
    monkeypatch.setenv("K_REVISION", "oh-staging-00042-abc")
    init()
    assert sentry_inits[0]["release"] == "oh-staging-00042-abc"

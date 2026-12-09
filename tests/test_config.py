"""config.py refuses to start with missing or development settings outside development."""

import os
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CANVAS_KEY = {"CANVAS_CLIENT_ID": "client-id", "CANVAS_CLIENT_SECRET": "client-secret"}
PRODUCTION = {
    "ENV": "prod",
    "SECRET_KEY": "secret",
    "DATABASE_URL": "postgresql://db.example.edu/oh",
    **CANVAS_KEY,
}


def load_config(env, *values):
    """Import config.py in a new interpreter with only ``env`` set; return
    (exit code, the requested values or the error). A value is a name in
    config.py or an expression of them."""
    script = "import config; print(repr([eval(value, vars(config)) for value in %r]))" % (values,)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env={"PATH": os.environ["PATH"], **env},
        capture_output=True,
        text=True,
    )
    output = result.stdout.strip() if result.returncode == 0 else result.stderr.strip().splitlines()[-1]
    return result.returncode, output


@pytest.mark.parametrize("env_value", [None, "", "staging", "production"])
def test_env_must_be_dev_or_prod(env_value):
    env = {} if env_value is None else {"ENV": env_value}
    code, error = load_config(env)
    assert code != 0
    assert "Set ENV to dev or prod." in error


def test_env_is_case_insensitive():
    assert load_config({"ENV": "DEV"}, "ENV") == (0, "['dev']")


def test_development_defaults():
    code, values = load_config({"ENV": "dev"}, "DEBUG", "SECRET_KEY", "MOCK_CANVAS")
    assert code == 0
    assert values == "[True, 'DEV', True]"


def test_development_can_opt_out_of_the_fake_canvas():
    assert load_config({"ENV": "dev", "MOCK_CANVAS": "false", **CANVAS_KEY}, "MOCK_CANVAS") == (0, "[False]")
    code, error = load_config({"ENV": "dev", "MOCK_CANVAS": "false"})
    assert code != 0 and "Set CANVAS_CLIENT_ID." in error


def test_production_never_mocks_canvas():
    assert load_config({**PRODUCTION, "MOCK_CANVAS": "true"}, "MOCK_CANVAS") == (0, "[False]")
    for name in CANVAS_KEY:
        env = {key: value for key, value in PRODUCTION.items() if key != name}
        code, error = load_config({**env, "MOCK_CANVAS": "true"})
        assert code != 0 and f"Set {name}." in error


def test_production_starts_with_everything_set():
    code, values = load_config(PRODUCTION, "DEBUG", "SESSION_COOKIE_SECURE", "SESSION_COOKIE_NAME")
    assert code == 0
    assert values == "[False, True, '__Host-session']"


def test_courses_come_from_offerings_not_settings():
    code, values = load_config(PRODUCTION, "COURSE_KEY")
    assert code != 0 and "name 'COURSE_KEY' is not defined" in values


@pytest.mark.parametrize("missing", ["SECRET_KEY", "DATABASE_URL"])
def test_production_requires(missing):
    env = {k: v for k, v in PRODUCTION.items() if k != missing}
    code, error = load_config(env)
    assert code != 0
    assert f"Set {missing}." in error


def test_admin_override_course_is_optional():
    assert load_config({"ENV": "dev"}, "ADMIN_OVERRIDE_CANVAS_COURSE_ID") == (0, "[None]")
    assert load_config(
        {"ENV": "dev", "ADMIN_OVERRIDE_CANVAS_COURSE_ID": "42"}, "ADMIN_OVERRIDE_CANVAS_COURSE_ID"
    ) == (0, "[42]")


CLOUD_SQL = {
    "ENV": "prod",
    "SECRET_KEY": "secret",
    "CLOUD_SQL_INSTANCE": "project:us-west1:instance",
    "DB_USER": "oh-app@project.iam",
    "DB_NAME": "oh",
    **CANVAS_KEY,
}


def test_cloud_sql_needs_no_database_url():
    code, values = load_config(CLOUD_SQL, "SQLALCHEMY_DATABASE_URI")
    assert code == 0
    assert values == "['postgresql+pg8000://']"


@pytest.mark.parametrize("missing", ["DB_USER", "DB_NAME"])
def test_cloud_sql_requires(missing):
    env = {k: v for k, v in CLOUD_SQL.items() if k != missing}
    code, error = load_config(env)
    assert code != 0
    assert f"Set {missing}." in error


def pool_options(env):
    """config.py's pool size and overflow."""
    return load_config(env, "SQLALCHEMY_ENGINE_OPTIONS.get('pool_size')",
                       "SQLALCHEMY_ENGINE_OPTIONS.get('max_overflow')")


def test_production_caps_each_workers_connections_at_its_threads_plus_one():
    assert pool_options(PRODUCTION) == (0, "[8, 1]")
    assert pool_options({**PRODUCTION, "GUNICORN_THREADS": "4"}) == (0, "[4, 1]")
    cloud_sql = {**PRODUCTION, "CLOUD_SQL_INSTANCE": "p:r:i", "DB_USER": "u", "DB_NAME": "oh"}
    assert pool_options(cloud_sql) == (0, "[8, 1]")


def test_no_threads_is_refused_rather_than_uncapped():
    code, error = load_config({**PRODUCTION, "GUNICORN_THREADS": "0"})
    assert code != 0
    assert "GUNICORN_THREADS must be 1 or more" in error


def test_sqlite_keeps_its_own_pool():
    assert pool_options({"ENV": "dev"}) == (0, "[None, None]")

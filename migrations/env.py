import contextlib
import time

from alembic import context
from flask import current_app
from sqlalchemy import event, text
from logging.config import fileConfig
import logging

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
# Without turning off loggers that already exist, such as the app's when the
# tests run migrations in the same process.
fileConfig(config.config_file_name, disable_existing_loggers=False)
logger = logging.getLogger("alembic.env")


# Flask-SQLAlchemy's engine, which connects the way the app does (on Cloud
# Run, with IAM auth through the Cloud SQL connector rather than a URL).
def get_engine():
    return current_app.extensions["migrate"].db.engine


def connect():
    """A connection to migrate with, which can be switched to AUTOCOMMIT."""
    connection = get_engine().connect()
    event.listen(connection, "set_connection_execution_options", end_driver_transaction)
    return connection


def end_driver_transaction(connection, opts):
    """pg8000, which the app uses on Cloud Run, starts a transaction on the
    server for any query, even one SQLAlchemy runs outside a transaction, such
    as the isolation level that alembic's autocommit_block asks for before it
    switches to AUTOCOMMIT. Switching doesn't end that transaction, so the
    block's statements would run in it, and CREATE or DROP INDEX CONCURRENTLY
    refuses to. This ends it, just before the switch. Only when SQLAlchemy has
    no transaction open, so it holds nothing but those queries' reads. With no
    transaction on the server, the drivers' rollback does nothing."""
    if opts.get("isolation_level") == "AUTOCOMMIT" and not connection.in_transaction():
        connection.connection.dbapi_connection.rollback()


# For offline mode, which only needs the URL
db_url = get_engine().url.render_as_string(hide_password=False)

# Escape '%' by replacing it with '%%' so Alembic's ConfigParser doesn't trip
if db_url:
    db_url = db_url.replace("%", "%%")

config.set_main_option("sqlalchemy.url", db_url)

target_metadata = current_app.extensions["migrate"].db.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline():
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url)

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    # this callback is used to prevent an auto-migration from being generated
    # when there are no changes to the schema
    # reference: http://alembic.readthedocs.org/en/latest/cookbook.html
    def process_revision_directives(context, revision, directives):
        if getattr(config.cmd_opts, "autogenerate", False):
            script = directives[0]
            if script.upgrade_ops.is_empty():
                directives[:] = []
                logger.info("No changes in schema detected.")

    # Flask-Migrate 4 already sets render_as_batch; a copy, so these callbacks
    # (which read this run's config) aren't kept for the next command run in
    # the same process, such as in the tests
    conf_args = dict(current_app.extensions["migrate"].configure_args)
    conf_args.setdefault("render_as_batch", True)
    conf_args.setdefault("process_revision_directives", process_revision_directives)

    # The lock first, so an instance waiting for it holds no other connection.
    with migration_lock():
        connection = connect()
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                **conf_args
            )
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.close()


MIGRATION_LOCK = 724502


@contextlib.contextmanager
def migration_lock():
    """Several Cloud Run instances can start at once: the first takes this lock
    and migrates, and the rest wait, then find nothing to do.

    It's held by its own connection, for the whole run, rather than by the
    migration's transaction: a migration that builds an index concurrently
    commits that transaction partway (autocommit_block), which would let the
    next instance in. The others ask again every second rather than wait in
    one statement: CREATE INDEX CONCURRENTLY waits for every transaction
    already running, so one waiting for this lock would deadlock with it."""
    if get_engine().dialect.name != "postgresql":
        yield
        return
    lock = connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        started = time.monotonic()
        next_log = started
        while not lock.execute(text(f"SELECT pg_try_advisory_lock({MIGRATION_LOCK})")).scalar():
            # Waiting is otherwise silent, and looks like a startup that hangs.
            if time.monotonic() >= next_log:
                logger.info(
                    "Waiting for another instance's migrations (advisory lock %d), %d s so far",
                    MIGRATION_LOCK, time.monotonic() - started,
                )
                next_log += 60
            time.sleep(1)
        if next_log > started:
            logger.info("Got the migration lock after %d s", time.monotonic() - started)
        try:
            yield
        finally:
            # Closing the connection releases the lock anyway, so a failure
            # here, as when the connection was lost, mustn't replace the
            # migration's own error.
            try:
                lock.execute(text(f"SELECT pg_advisory_unlock({MIGRATION_LOCK})"))
            except Exception:
                logger.warning("Couldn't release the migration lock", exc_info=True)
                # Not returned to the pool, whose reset would fail the same way.
                lock.invalidate()
    finally:
        lock.close()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

"""End to end tests: the app on a local server, used through headless Chrome as people
use it, as in sections. The server and browser are shared with the a11y audit, in
tests/browser.py. Run them with `pytest tests/e2e`, after `yarn build`."""

from pathlib import Path

import pytest

from oh_queue.models import Assignment, Location, Offering, db
from tests.browser import CANVAS_COURSE_ID, live_site, slugify

SCREENSHOTS = Path("e2e-screenshots")
# How often pages poll the server in these tests (src/socket.js): every second,
# not every ten, so a test waiting for the next poll waits a second.
POLL_MS = 1000
# How long to wait for something the next poll brings: several polls, and more
# than the ten seconds one stalled request holds up those behind it (src/socket.js).
POLL_WAIT = 15


@pytest.fixture(scope="session")
def live():
    with live_site() as site:
        site.add_script(f"window.ohQueuePollMs = {POLL_MS};")
        yield site


@pytest.fixture()
def site(app, live):
    """The browser and server, with the test offering (tests/conftest.py), its
    assignments and locations, and no one signed in. The offering is the fake
    Canvas's course, so its seeded users are enrolled in it."""
    with app.app_context():
        Offering.query.filter_by(key="cs61a").one().canvas_id = CANVAS_COURSE_ID
        db.session.add_all([
            Assignment(name="Hog", course="cs61a", visible=True),
            Location(name="Cory 247", course="cs61a", visible=True, online=False, link=""),
        ])
        db.session.commit()
    live.driver.delete_all_cookies()
    live.console_errors()
    yield live
    try:
        # Leave the test's page before the next test empties the database: it
        # would keep polling, and a poll still in flight when the next test
        # clears the console fails on the empty database after the clear, so
        # that test would find the error.
        live.driver.get("about:blank")
    finally:
        # Even when the page can't be left (a confirm dialog still open), the
        # next tests mustn't run this test's scripts.
        live.remove_scripts()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    site = item.funcargs.get("site") if hasattr(item, "funcargs") else None
    if report.when == "call" and report.failed and site is not None:
        SCREENSHOTS.mkdir(exist_ok=True)
        site.driver.save_screenshot(str(SCREENSHOTS / f"{slugify(item.name)}.png"))

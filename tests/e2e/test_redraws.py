"""A poll that brings nothing new doesn't draw the page again (src/components/app.jsx),
though the page is still drawn every few polls, for times like "3 minutes ago",
and what a poll does bring still shows."""

import time

from oh_queue.models import ChatMessage, User, db
from tests.browser import COURSE, STUDENT
from tests.e2e.conftest import POLL_MS, POLL_WAIT
from tests.e2e.test_pages import add_ticket, staff_and_student_signed_in

# React tells a DevTools hook of each time it draws the page, production builds
# too: this one only counts them.
COUNT_DRAWS = """(() => {
    window.draws = 0;
    window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
        supportsFiber: true,
        renderers: new Map(),
        inject() { return 1; },
        checkDCE() {},
        onScheduleFiberRoot() {},
        onCommitFiberRoot() { window.draws++; },
        onCommitFiberUnmount() {},
        onPostCommitFiberRoot() {},
    };
})();"""

REDRAW_MS = 2 * POLL_MS  # as in src/components/app.jsx


def open_counting(site, path=COURSE + "/"):
    site.watch_requests()
    site.scripts.append(site.add_script(COUNT_DRAWS))
    site.visit(path)
    site.settle()


def draws(site):
    return site.driver.execute_script("return window.draws")


def test_polls_with_nothing_new_draw_the_page_only_now_and_then(site, app):
    staff_and_student_signed_in(site)
    add_ticket(app, STUDENT.email)
    open_counting(site)
    site.wait(lambda: site.requests("connect") >= 2)
    polls, drawn = site.requests("connect"), draws(site)
    seconds = 7
    time.sleep(seconds)
    polls, drawn = site.requests("connect") - polls, draws(site) - drawn
    assert polls >= seconds * 1000 // POLL_MS - 2
    # Each poll drew the page. Now: at most once every REDRAW_MS (the first
    # poll after it), and at least once, for the times shown.
    assert 1 <= drawn <= seconds * 1000 // REDRAW_MS + 1
    assert site.console_errors() == []


def test_what_a_poll_brings_still_shows(site, app):
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    open_counting(site, f"{COURSE}/tickets/{ticket_id}")
    # Polls with nothing new first, which aren't drawn.
    site.wait(lambda: site.requests("connect") >= 3)
    with app.app_context():
        student = User.query.filter_by(email=STUDENT.email).one()
        db.session.add(ChatMessage(body="Mine", user=student, ticket_id=ticket_id, course="cs61a"))
        db.session.commit()
    site.wait(lambda: "Mine" in site.text(), timeout=POLL_WAIT)
    assert site.console_errors() == []

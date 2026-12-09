"""How often the page asks for the queue's state (src/socket.js): every ten
seconds, or every minute while its tab is hidden and nothing could notify its
person, and at once when the tab is shown again. Scaled down here, as in the
other end to end tests (tests/e2e/conftest.py), but less: a poll every two
seconds and a hidden one every twelve leave room to check none comes early."""

import time

from tests.browser import COURSE, STAFF, STUDENT
from tests.e2e.test_pages import add_ticket, staff_and_student_signed_in

POLL_SECONDS = 2
HIDDEN_POLL_SECONDS = 6 * POLL_SECONDS  # as in src/socket.js

# From the next page opened, after the session's script setting the interval
# (tests/e2e/conftest.py), so this one wins: window.setHidden(hidden) hides or
# shows the tab as the browser would, and window.slowPolls counts the polls
# put off for a hidden tab's longer interval.
FAKE_HIDDEN_TAB = """(() => {
    window.ohQueuePollMs = POLL_MS;
    let hidden = false;
    Object.defineProperty(document, "hidden", { get: () => hidden });
    Object.defineProperty(document, "visibilityState", { get: () => (hidden ? "hidden" : "visible") });
    window.setHidden = (value) => {
        hidden = value;
        document.dispatchEvent(new Event("visibilitychange"));
    };
    window.slowPolls = 0;
    window.pollsSet = 0;
    const setTimeout = window.setTimeout;
    window.setTimeout = (callback, delay, ...rest) => {
        // The socket's next poll, not another timer with the same delay.
        if (String(callback).includes(".poll()")) {
            window.pollsSet++;
            if (delay === HIDDEN_POLL_MS) {
                window.slowPolls++;
            }
        }
        return setTimeout(callback, delay, ...rest);
    };
})();""".replace("HIDDEN_POLL_MS", str(HIDDEN_POLL_SECONDS * 1000)).replace("POLL_MS", str(POLL_SECONDS * 1000))


def open_hidden(site, path=COURSE + "/"):
    """Open the page, then hide its tab, and wait for the poll that follows."""
    site.watch_requests()
    site.scripts.append(site.add_script(FAKE_HIDDEN_TAB))
    site.visit(path)
    site.settle()
    site.driver.execute_script("window.setHidden(true)")
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=POLL_SECONDS + 3)
    next_poll_set(site)


def slow_polls(site):
    return site.driver.execute_script("return window.slowPolls")


def next_poll_set(site):
    """Wait until the last poll's answer has been read and the next poll set:
    the fetch settles once the headers come, before that."""
    site.wait(lambda: site.driver.execute_script("return window.pollsSet") >= site.requests("connect"))


def test_a_hidden_tab_with_nothing_to_notify_polls_every_minute(site, app):
    staff_and_student_signed_in(site)
    open_hidden(site)
    assert slow_polls(site) == 1
    # Not again within the interval it used to wait, and then some.
    polls = site.requests("connect")
    time.sleep(2 * POLL_SECONDS)
    assert site.requests("connect") == polls
    assert site.console_errors() == []


def test_a_tab_shown_again_catches_up_at_once(site, app):
    staff_and_student_signed_in(site)
    open_hidden(site)
    polls = site.requests("connect")
    # Longer than a visible tab waits, not as long as a hidden one.
    time.sleep(2 * POLL_SECONDS)
    site.driver.execute_script("window.setHidden(false)")
    site.wait(lambda: site.requests("connect") > polls, timeout=POLL_SECONDS)
    site.settle()
    # And then at the usual interval again.
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=POLL_SECONDS + 3)
    assert slow_polls(site) == 1
    assert site.console_errors() == []


def test_a_tab_shown_again_soon_polls_ten_seconds_after_the_last(site, app):
    """Not when the minute it waited while hidden is up."""
    staff_and_student_signed_in(site)
    open_hidden(site)
    polls = site.requests("connect")
    site.driver.execute_script("window.setHidden(false)")
    time.sleep(POLL_SECONDS / 4)
    assert site.requests("connect") == polls
    site.wait(lambda: site.requests("connect") > polls, timeout=POLL_SECONDS + 3)
    assert site.console_errors() == []


def test_a_student_waiting_for_help_keeps_polling_while_hidden(site, app):
    """So "Your name is being called" isn't a minute late."""
    staff_and_student_signed_in(site)
    add_ticket(app, STUDENT.email)
    open_hidden(site)
    assert slow_polls(site) == 0
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=POLL_SECONDS + 3)
    assert slow_polls(site) == 0


def test_staff_keep_polling_while_hidden(site, app):
    """They're told of new tickets."""
    site.log_in(STAFF)
    open_hidden(site)
    assert slow_polls(site) == 0

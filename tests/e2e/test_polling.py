"""How often the page asks for the queue's state (src/socket.js): every ten
seconds, or every minute while its tab is hidden and nothing could notify its
person, and at once when the tab is shown again."""

import time

from tests.browser import COURSE, STAFF, STUDENT
from tests.e2e.test_pages import add_ticket, staff_and_student_signed_in

# From the next page opened: window.setHidden(hidden) hides or shows the tab as
# the browser would, and window.slowPolls counts the polls put off for a minute.
FAKE_HIDDEN_TAB = """(() => {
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
            if (delay === 60000) {
                window.slowPolls++;
            }
        }
        return setTimeout(callback, delay, ...rest);
    };
})();"""


def open_hidden(site, path=COURSE + "/"):
    """Open the page, then hide its tab, and wait for the poll that follows."""
    site.watch_requests()
    site.scripts.append(site.add_script(FAKE_HIDDEN_TAB))
    site.visit(path)
    site.settle()
    site.driver.execute_script("window.setHidden(true)")
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=15)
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
    # Not again within the ten seconds it used to wait.
    polls = site.requests("connect")
    time.sleep(12)
    assert site.requests("connect") == polls
    assert site.console_errors() == []


def test_a_tab_shown_again_catches_up_at_once(site, app):
    staff_and_student_signed_in(site)
    open_hidden(site)
    polls = site.requests("connect")
    time.sleep(10)
    site.driver.execute_script("window.setHidden(false)")
    site.wait(lambda: site.requests("connect") > polls, timeout=3)
    site.settle()
    # And then every ten seconds again.
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=13)
    assert slow_polls(site) == 1
    assert site.console_errors() == []


def test_a_tab_shown_again_soon_polls_ten_seconds_after_the_last(site, app):
    """Not when the minute it waited while hidden is up."""
    staff_and_student_signed_in(site)
    open_hidden(site)
    polls = site.requests("connect")
    site.driver.execute_script("window.setHidden(false)")
    time.sleep(2)
    assert site.requests("connect") == polls
    site.wait(lambda: site.requests("connect") > polls, timeout=12)
    assert site.console_errors() == []


def test_a_student_waiting_for_help_keeps_polling_while_hidden(site, app):
    """So "Your name is being called" isn't a minute late."""
    staff_and_student_signed_in(site)
    add_ticket(app, STUDENT.email)
    open_hidden(site)
    assert slow_polls(site) == 0
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=15)
    assert slow_polls(site) == 0


def test_staff_keep_polling_while_hidden(site, app):
    """They're told of new tickets."""
    site.log_in(STAFF)
    open_hidden(site)
    assert slow_polls(site) == 0

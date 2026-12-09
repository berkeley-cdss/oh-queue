"""Polls go on their own, not in line with clicks (src/socket.js): a click
doesn't wait for a poll that's out, and a poll the server read before the
click was saved still shows what it brings without undoing what the click
showed."""

from oh_queue.models import Location, db
from tests.browser import COURSE, STAFF, STUDENT
from tests.e2e.test_pages import add_ticket, staff_and_student_signed_in


def slow_poll(seconds, first=False, poll_ms=None):
    """A script that holds the answer to one poll for `seconds` after the server
    has sent it, as a slow network would, so the state it brings is as the
    server had it then: the first poll, or the one after window.slowPoll().
    window.slowAnswered counts those answers let through. With poll_ms, the
    page polls that often."""
    return """(() => {
        POLL_MS
        window.slowAnswered = 0;
        let slow = FIRST;
        window.slowPoll = () => { slow = true; };
        const fetch = window.fetch;
        window.fetch = async (url, ...rest) => {
            const held = slow && String(url).endsWith("/api/connect");
            if (held) {
                slow = false;
            }
            const response = await fetch(url, ...rest);
            if (held) {
                await new Promise((resolve) => setTimeout(resolve, HELD_MS));
                window.slowAnswered++;
            }
            return response;
        };
    })();""".replace("HELD_MS", str(seconds * 1000)).replace("FIRST", "true" if first else "false") \
        .replace("POLL_MS", f"window.ohQueuePollMs = {poll_ms};" if poll_ms else "")


def slow_answered(site):
    return site.driver.execute_script("return window.slowAnswered")


def test_a_click_is_answered_while_a_slow_poll_is_out(site, app):
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    site.log_in(STAFF)
    site.watch_requests()
    # Polls far apart, so what shows when the slow one comes is what it brought.
    held, poll_seconds = 4, 5
    site.scripts.append(site.add_script(slow_poll(held, poll_ms=poll_seconds * 1000)))
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Queued" in site.text())
    site.settle()

    # A change the next poll reads before the click is saved, and that only a
    # poll brings: the room's name (the click's answer brings only the ticket).
    with app.app_context():
        db.session.get(Location, 1).name = "Soda 306"
        db.session.commit()
    site.driver.execute_script("window.slowPoll()")
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=poll_seconds + 3)
    site.button("Help").click()
    # Well before the poll's answer comes.
    site.wait(lambda: "Being helped by you" in site.text(), timeout=held - 1)
    assert "Soda 306" not in site.text()

    # The poll's answer comes after the click's: what it brought shows, and the
    # ticket, which it read before the click, is still as the click left it.
    site.wait(lambda: slow_answered(site) == 1, timeout=held + 3)
    site.wait(lambda: "Soda 306" in site.text(), timeout=1)
    assert "Being helped by you" in site.text()
    assert "Queued" not in site.text()
    assert site.console_errors() == []


def test_a_page_loading_its_ticket_doesnt_hold_up_its_state(site, app):
    """The ticket page loads its ticket as it opens, which can be answered
    before the first poll: the poll's state is applied as soon as it comes,
    not left to the next poll, ten seconds later on the real site."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    site.log_in(STAFF)
    site.watch_requests()
    held = 2
    site.scripts.append(site.add_script(slow_poll(held, first=True, poll_ms=10_000)))
    site.driver.get(site.base_url + f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: slow_answered(site) == 1, timeout=held + 5)
    # Help is only for staff: it shows once a poll's state, with who this is, is applied.
    site.wait(lambda: "Help" in site.text().split() and "Queued" in site.text(), timeout=1)
    assert site.requests("load_ticket") == 1
    assert site.requests("connect") == 1
    assert site.console_errors() == []

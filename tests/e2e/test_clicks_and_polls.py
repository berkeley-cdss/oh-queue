"""Polls go on their own, not in line with clicks (src/socket.js): a click
doesn't wait for a poll that's out, and a poll the server read before the
click was saved still shows what it brings without undoing what the click
showed."""

import time

from oh_queue.models import Location, Ticket, TicketStatus, db
from tests.browser import COURSE, STAFF, STUDENT
from tests.e2e.test_pages import add_ticket, current_nav_link, set_ticket_status, staff_and_student_signed_in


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


# window.holdNext(endpoint, ms) holds the next answer from that endpoint for ms
# after the server has sent it; window.heldAnswered counts those let through.
HOLD_NEXT_ANSWER = """(() => {
    window.heldAnswered = 0;
    let held = null;
    window.holdNext = (endpoint, ms) => { held = [endpoint, ms]; };
    const fetch = window.fetch;
    window.fetch = async (url, ...rest) => {
        const hold = held && String(url).endsWith("/api/" + held[0]) ? held[1] : 0;
        if (hold) {
            held = null;
        }
        const response = await fetch(url, ...rest);
        if (hold) {
            await new Promise((resolve) => setTimeout(resolve, hold));
            window.heldAnswered++;
        }
        return response;
    };
})();"""


def test_a_click_answered_after_a_newer_poll_doesnt_undo_it(site, app):
    """Help is saved, then the ticket resolved, and a poll that read both is
    answered before Help's own answer: that answer, older than the page, is
    left out."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    site.log_in(STAFF)
    site.watch_requests()
    # Polls far enough apart that the next one doesn't put things right
    # before the held answer can be seen to have done harm.
    poll_seconds, held = 4, 6
    site.scripts.append(site.add_script(f"window.ohQueuePollMs = {poll_seconds * 1000};" + HOLD_NEXT_ANSWER))
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Queued" in site.text())
    site.settle()

    site.driver.execute_script(f"window.holdNext('assign', {held * 1000})")
    site.button("Help").click()
    site.wait(lambda: ticket_status(app, ticket_id) == TicketStatus.assigned)
    set_ticket_status(app, ticket_id, TicketStatus.resolved)
    site.wait(lambda: "Queued" not in site.text() and "Resolved" in site.text(), timeout=poll_seconds + 1)

    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 1, timeout=held + 2)
    assert "Being helped by you" not in site.text()
    assert "Resolved" in site.text()
    assert site.console_errors() == []


def test_a_click_answered_during_a_poll_keeps_the_polls_tickets(site, app):
    """An action whose answer sends every ticket (saving the online setup) is
    answered while a poll is out: applied again after the poll, it keeps the
    poll's tickets rather than its own list, which, read at another moment,
    may lack one the poll has. Here its list is made empty to show that."""
    staff_and_student_signed_in(site)
    add_ticket(app, STUDENT.email)
    site.log_in(STAFF)
    site.watch_requests()
    held, poll_seconds = 3, 10
    site.scripts.append(site.add_script(slow_poll(held, poll_ms=poll_seconds * 1000) + """(() => {
        const fetch = window.fetch;
        window.fetch = async (url, ...rest) => {
            const response = await fetch(url, ...rest);
            if (!String(url).endsWith("/api/update_staff_online_setup")) {
                return response;
            }
            const answer = await response.json();
            for (const [event, payload] of answer.updates) {
                if (event === "state" && payload.tickets) {
                    payload.tickets = [];
                }
            }
            return new Response(JSON.stringify(answer), { headers: response.headers });
        };
    })();"""))
    site.visit(f"{COURSE}/online_setup")
    site.settle()

    site.driver.execute_script("window.slowPoll()")
    polls = site.requests("connect")
    site.wait(lambda: site.requests("connect") > polls, timeout=poll_seconds + 3)
    site.button("Submit").click()
    site.wait(lambda: site.requests("update_staff_online_setup") == 1)
    site.wait(lambda: slow_answered(site) == 1, timeout=held + 3)

    # Well before the next poll.
    site.button("Queue").click()
    site.wait(lambda: current_nav_link(site) == "Queue")
    assert "Waiting (1)" in site.text()
    assert site.console_errors() == []


def test_a_ticket_loaded_before_a_newer_poll_doesnt_undo_it(site, app):
    """The ticket page loads its ticket as it opens. The ticket is resolved,
    and a poll that read that is answered before the load: the load's answer,
    older than the page, doesn't put the ticket back on the queue."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    site.log_in(STAFF)
    site.watch_requests()
    # The load's answer comes midway between two polls, so the next poll
    # doesn't put things right before it can be seen to have done harm.
    poll_seconds, held = 6, 9
    site.scripts.append(site.add_script(
        f"window.ohQueuePollMs = {poll_seconds * 1000};" + HOLD_NEXT_ANSWER
        + f"window.holdNext('load_ticket', {held * 1000});"))
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Queued" in site.text())
    assert site.requests("load_ticket") == 1

    set_ticket_status(app, ticket_id, TicketStatus.resolved)
    site.wait(lambda: "Resolved" in site.text(), timeout=poll_seconds + 2)
    assert site.driver.execute_script("return window.heldAnswered") == 0

    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 1, timeout=held)
    time.sleep(0.5)
    assert "Resolved" in site.text()
    assert "Queued" not in site.text()
    assert site.console_errors() == []


def ticket_status(app, ticket_id):
    with app.app_context():
        return db.session.get(Ticket, ticket_id).status

"""Polls go on their own, not in line with clicks (src/socket.js): a click
doesn't wait for a poll that's out. A poll answered after a click, which may
have read the state before the click was saved, is sent again; a click
answered after a poll, which may be older, leaves the page to a new poll."""

import time

from oh_queue.models import Location, Ticket, TicketStatus, db
from selenium.webdriver.common.by import By
from selenium.webdriver.support.select import Select

from tests.browser import COURSE, STAFF, STUDENT
from tests.e2e.test_pages import add_ticket, set_ticket_status, staff_and_student_signed_in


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

    # The poll's answer comes after the click's, and it read the ticket before
    # the click was saved: it's dropped, and a poll sent at once, well before
    # the next would be, brings the room's name with the ticket as it is now.
    site.wait(lambda: slow_answered(site) == 1, timeout=held + 3)
    site.wait(lambda: site.requests("connect") == polls + 2, timeout=1)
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
# after the server has sent it (one for each call); window.heldAnswered counts those let through,
# and window.heldAnsweredAt is when the last was. window.pollsSentAt lists
# when each poll was sent.
HOLD_NEXT_ANSWER = """(() => {
    window.heldAnswered = 0;
    window.heldAnsweredAt = null;
    window.pollsSentAt = [];
    const held = [];
    window.holdNext = (endpoint, ms) => { held.push([endpoint, ms]); };
    const fetch = window.fetch;
    window.fetch = async (url, ...rest) => {
        if (String(url).endsWith("/api/connect")) {
            window.pollsSentAt.push(Date.now());
        }
        const i = held.findIndex(([endpoint]) => String(url).endsWith("/api/" + endpoint));
        const hold = i >= 0 ? held.splice(i, 1)[0][1] : 0;
        const response = await fetch(url, ...rest);
        if (hold) {
            await new Promise((resolve) => setTimeout(resolve, hold));
            window.heldAnswered++;
            window.heldAnsweredAt = Date.now();
        }
        return response;
    };
})();"""


def poll_sent_on_held_answer(site):
    """Whether a poll was sent as the held answer came, rather than when the
    next was due: within a fifth of a second."""
    return site.driver.execute_script("""
        return window.pollsSentAt.some(
            (at) => at >= window.heldAnsweredAt && at - window.heldAnsweredAt < 200);
    """)


# From when it's run, window.showed(text) says whether the page has ever shown
# text, even for a moment.
WATCH_FOR = """
    window.seen = window.seen || {};
    for (const text of arguments) {
        window.seen[text] = false;
    }
    window.showed = (text) => window.seen[text];
    new MutationObserver(() => {
        for (const text of Object.keys(window.seen)) {
            if (document.body.innerText.includes(text)) {
                window.seen[text] = true;
            }
        }
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
"""


def showed(site, text):
    return site.driver.execute_script("return window.showed(arguments[0])", text)


def test_a_click_answered_after_a_newer_poll_doesnt_undo_it(site, app):
    """Help is saved, then the ticket resolved, and a poll that read both is
    answered before Help's own answer: that answer, which may be older than
    the page, is left out, and a poll sent at once."""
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
    # Whether the page ever shows Help's answer, even for the moment before
    # the poll sent after it puts things right.
    site.driver.execute_script(WATCH_FOR, "Being helped by you")

    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 1, timeout=held + 2)
    site.wait(lambda: poll_sent_on_held_answer(site), timeout=1)
    site.settle()
    assert not showed(site, "Being helped by you")
    assert "Resolved" in site.text()
    assert site.console_errors() == []


def test_a_ticket_loaded_before_a_newer_poll_doesnt_undo_it(site, app):
    """The ticket page loads its ticket as it opens. The ticket is resolved,
    and a poll that read that is answered before the load: the load's answer,
    which may be older than the page, leaves the poll's copy rather than put
    the ticket back on the queue."""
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
    # Even for the moment before the poll sent after the load puts it right.
    site.driver.execute_script(WATCH_FOR, "Queued")

    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 1, timeout=held)
    time.sleep(0.5)
    assert not showed(site, "Queued")
    assert "Resolved" in site.text()
    assert "Queued" not in site.text()
    assert site.console_errors() == []


def ticket_status(app, ticket_id):
    with app.app_context():
        return db.session.get(Ticket, ticket_id).status


def test_a_ticket_made_while_a_poll_is_applied_shows_at_once(site, app):
    """A poll is applied while a student's request for help is out, so its
    answer is superseded: it still adds the new ticket, whose page the student
    is sent to, rather than that page say it isn't found until a poll."""
    staff_and_student_signed_in(site)
    site.watch_requests()
    site.scripts.append(site.add_script(HOLD_NEXT_ANSWER))
    site.visit(COURSE + "/")
    Select(site.driver.find_element(By.ID, "assignment_id")).select_by_visible_text("Hog")
    Select(site.driver.find_element(By.ID, "location_id")).select_by_visible_text("Cory 247")
    site.driver.find_element(By.ID, "question").send_keys("3")
    site.driver.execute_script(WATCH_FOR, "Not found")
    # A poll sent before the request, so read before the ticket was saved, is
    # answered while the request is out; the request's answer comes after, so
    # it's superseded. The poll after is held, so it's the request's answer
    # itself that shows the ticket, not a poll after it.
    polls = site.requests("connect")
    site.driver.execute_script("window.holdNext('connect', 1500)")
    site.wait(lambda: site.requests("connect") > polls, timeout=3)
    site.driver.execute_script("window.holdNext('create', 3000)")
    site.button("Request").click()
    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 1, timeout=3)
    site.driver.execute_script("window.holdNext('connect', 5000)")
    site.wait(lambda: site.driver.execute_script("return window.heldAnswered") == 2, timeout=4)
    site.wait(lambda: "/tickets/" in site.driver.current_url and "Queued" in site.text(), timeout=2)
    assert site.driver.execute_script("return window.heldAnswered") == 2
    assert not showed(site, "Not found")
    assert site.console_errors() == []


def test_sign_in_expired_is_told_on_a_page_that_loads_as_it_opens(site, app, monkeypatch):
    """The first poll is what tells someone their sign-in expired, and signs
    them out, so only once. A ticket's page asks for its ticket as it opens:
    that request goes after the first poll, even when the poll is slow to
    leave, so it isn't the one that signs them out without telling them."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    monkeypatch.setitem(app.config, "SIGN_IN_MAX_AGE", -1)
    site.scripts.append(site.add_script("""(() => {
        let first = true;
        const fetch = window.fetch;
        window.fetch = async (url, ...rest) => {
            if (!(first && String(url).endsWith("/api/connect"))) {
                return fetch(url, ...rest);
            }
            first = false;
            await new Promise((resolve) => setTimeout(resolve, 700));
            const response = await fetch(url, ...rest);
            const { updates } = await response.clone().json();
            window.toldExpired = updates.some(
                ([event, payload]) => event === "state" && payload.sign_in_expired);
            window.firstPollAnswered = true;
            return response;
        };
    })();"""))
    site.driver.get(site.base_url + f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: site.driver.execute_script("return window.firstPollAnswered"), timeout=5)
    # The ticket's page then says it isn't found, which shows no messages: so
    # whether the poll's answer told them.
    assert site.driver.execute_script("return window.toldExpired")

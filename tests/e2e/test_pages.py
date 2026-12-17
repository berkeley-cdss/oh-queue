"""Every page of a course opens without errors, settings and descriptions are saved, and
a ticket goes from request to resolved."""

import json
import time
import urllib.request

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.support.select import Select

from oh_queue.models import (Assignment, ChatMessage, ConfigEntry, Group, GroupAttendance, GroupAttendanceStatus,
                             GroupStatus, Location, Ticket, TicketStatus, User, db)
from tests.browser import ADMIN, COURSE, STAFF, STUDENT
from tests.e2e.conftest import POLL_WAIT


def student_in_cs61a(email, name):
    """A student of the test course who hasn't signed in yet."""
    student = User(email=email, name=name)
    student.set_role("cs61a", is_staff=False)
    return student


def add_group(app, question="3"):
    """An active group of one student, and its id."""
    with app.app_context():
        student = student_in_cs61a("grouped@example.edu", "Grouped Student")
        group = Group(question=question, description="", assignment_id=1, location_id=1, course="cs61a",
                      group_status=GroupStatus.active)
        db.session.add_all([student, group])
        db.session.flush()
        db.session.add(GroupAttendance(group_id=group.id, user_id=student.id, course="cs61a",
                                       group_attendance_status=GroupAttendanceStatus.present))
        db.session.commit()
        return group.id


@pytest.mark.parametrize("path, text", [
    ("/", "Waiting (0)"),
    ("/queue", "Waiting (0)"),
    ("/party", "Party"),
    ("/online_setup", "Online Setup"),
    ("/admin", "Should the queue be open to new tickets?"),
    ("/admin/tickets", "Tickets"),
    ("/admin/party", "Party"),
    ("/admin/assignments", "ID Name Visibility"),
    ("/admin/locations", "Who Sets the Call Link"),
    ("/activity_log", "Activity Log"),
    ("/error?message=Something+broke", "Something broke"),
    ("/presence", "Estimated wait time"),
    ("/no_such_page", "Page Not Found"),
])
def test_staff_pages(site, path, text):
    site.log_in(STAFF)
    site.visit(COURSE + path)
    assert text in site.text()
    assert site.console_errors() == []


@pytest.mark.parametrize("path, text", [
    ("/", "Fill out the form to request help!"),
    ("/queue", "Fill out the form to request help!"),
    ("/no_such_page", "Page Not Found"),
])
def test_student_pages(site, path, text):
    site.log_in(STUDENT)
    site.visit(COURSE + path)
    assert text in site.text()
    assert site.console_errors() == []


def test_student_activity_log(site):
    """Students see their own activity, not everyone's, and the page doesn't ask
    for the list of users, which the server would refuse with a message."""
    site.log_in(STUDENT)
    site.watch_requests()
    site.visit(COURSE + "/activity_log")
    site.wait(lambda: "/user/" in site.driver.current_url and STUDENT.email in site.text())
    assert site.requests("list_users") == 0
    assert "permission" not in site.text()
    assert site.console_errors() == []


def test_user_page(site, app):
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    with app.app_context():
        staff_id = User.query.filter_by(email=STAFF.email).one().id
    site.visit(f"{COURSE}/user/{staff_id}")
    assert STAFF.name in site.text()
    assert site.console_errors() == []


def test_user_that_does_not_exist(site):
    """Staff see that the user isn't found, rather than a blank page."""
    site.log_in(STAFF)
    site.visit(f"{COURSE}/user/99999")
    site.wait(lambda: "Not found" in site.text())
    assert site.console_errors() == []


def test_student_opens_someone_elses_user_page(site, app):
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    with app.app_context():
        staff_id = User.query.filter_by(email=STAFF.email).one().id
    site.log_in(STUDENT)
    site.visit(f"{COURSE}/user/{staff_id}")
    site.wait(lambda: "Not found" in site.text())
    # the server's reason shows on this page
    assert "You don't have permission to do that" in site.text()
    assert STAFF.email not in site.text()
    assert site.console_errors() == []


def test_user_page_asks_again_after_a_failed_request(site, app):
    """The first request fails, as if the network were down, and the page asks again
    once it's back online."""
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    with app.app_context():
        staff_id = User.query.filter_by(email=STAFF.email).one().id
    site.watch_requests(fail={"get_user": 1})
    site.visit(f"{COURSE}/user/{staff_id}")
    # the page's next poll (every second here) brings it back online
    site.wait(lambda: STAFF.email in site.text(), timeout=POLL_WAIT)
    assert site.requests("get_user") == 2


def test_activity_log_asks_again_after_a_failed_request(site):
    """The first request for the list of users fails, as if the network were
    down, and the page asks again once it's back online, so the search finds
    people without the page being opened again."""
    site.log_in(STAFF)
    site.watch_requests(fail={"list_users": 1})
    site.visit(COURSE + "/activity_log")
    # The page's next poll (every second here) brings it back online. The
    # list shows staff first, with their email (the navbar has only names).
    site.wait(lambda: STAFF.email in site.text(), timeout=POLL_WAIT)
    assert site.requests("list_users") == 2


def test_group_page(site, app):
    group_id = add_group(app)
    site.log_in(STAFF)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Grouped Student" in site.text())
    assert site.console_errors() == []


def group_ticket_seen_by_staff(site, app, description="Stuck on the base case"):
    """A group with a pending ticket, the student in it, and this description; staff
    signed in. The ticket's and the group's ids."""
    staff_and_student_signed_in(site)
    ticket_id, group_id = group_with_a_ticket(app, STUDENT.email)
    with app.app_context():
        db.session.get(Group, group_id).description = description
        db.session.commit()
    site.log_in(STAFF)
    return ticket_id, group_id


def test_group_ticket_page_is_the_group_page(site, app):
    """A group's ticket, opened from the queue, shows the group's page, with its members
    and description, through helping it to resolving it."""
    ticket_id, group_id = group_ticket_seen_by_staff(site, app)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Stuck on the base case" in site.text())
    text = site.text()
    assert "Ticket Maker" in text and STUDENT.name in text
    assert "Group's Ticket" in text and "Join Group" in text
    assert "associated with a group" not in text
    site.button("Help").click()
    site.wait(lambda: "Being helped by you" in site.text())
    assert "Stuck on the base case" in site.text()
    assert "is being helped by" not in site.text()
    # Resolved, it stays, so it can be revived or the next one helped...
    site.button("Resolve").click()
    site.wait(lambda: "Resolved by you" in site.text())
    assert site.button("Revive") and site.button("Next Ticket")
    with app.app_context():
        assert db.session.get(Ticket, ticket_id).status.name == "resolved"
    # ...but the group's own page, from the party tab, leaves it out.
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Stuck on the base case" in site.text())
    assert "Resolved by you" not in site.text()
    assert site.console_errors() == []


def test_group_ticket_page_says_who_is_helping(site, app):
    """Staff opening a group's ticket someone else is helping are told who."""
    site.log_in(ADMIN)
    site.visit(COURSE + "/")
    ticket_id, _ = group_ticket_seen_by_staff(site, app)
    with app.app_context():
        ticket = db.session.get(Ticket, ticket_id)
        ticket.status = TicketStatus.assigned
        ticket.helper = User.query.filter_by(email=ADMIN.email).one()
        db.session.commit()
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: f"This group is being helped by {ADMIN.name}." in site.text())
    assert "Stuck on the base case" in site.text()
    assert site.button("Reassign")
    assert site.console_errors() == []


def join_call_buttons(site):
    return site.driver.find_elements(By.XPATH, '//button[normalize-space()="Join Call"]')


@pytest.mark.parametrize("online", [True, False])
def test_group_ticket_page_offers_the_helpers_call(site, app, online):
    """The staff member helping a group with no call of its own joins theirs from the
    group's ticket, in any room, as from any ticket; the group's members get it too,
    on the ticket's page and the group's."""
    ticket_id, group_id = group_ticket_seen_by_staff(site, app)
    with app.app_context():
        Location.query.filter_by(name="Cory 247").one().online = online
        staff = User.query.filter_by(email=STAFF.email).one()
        staff.call_url = "https://example.edu/staff-call"
        ticket = db.session.get(Ticket, ticket_id)
        ticket.status = TicketStatus.assigned
        ticket.helper = staff
        db.session.commit()
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Being helped by you" in site.text())
    assert len(join_call_buttons(site)) == 1
    site.log_in(STUDENT)
    for page in (f"tickets/{ticket_id}", f"groups/{group_id}"):
        site.visit(f"{COURSE}/{page}")
        site.wait(lambda: "Your Ticket" in site.text())
        assert len(join_call_buttons(site)) == 1 and site.button("Leave Group")
    # On hold, the ticket keeps its helper, who may be helping someone else in their
    # call: the members aren't sent to it. The page's next poll brings the change.
    set_ticket_status(app, ticket_id, TicketStatus.juggled)
    site.wait(lambda: not join_call_buttons(site), timeout=POLL_WAIT)
    assert "Leave Group" in site.text()
    assert site.console_errors() == []


def test_group_ticket_page_offers_one_call(site, app):
    """A group with a call of its own, being helped in an online room: its members are
    offered the one call, not the group's and the ticket's both."""
    ticket_id, group_id = group_ticket_seen_by_staff(site, app)
    with app.app_context():
        Location.query.filter_by(name="Cory 247").one().online = True
        group = db.session.get(Group, group_id)
        group.call_url = "https://example.edu/group-call"
        ticket = db.session.get(Ticket, ticket_id)
        ticket.call_url = group.call_url
        ticket.status = TicketStatus.assigned
        ticket.helper = User.query.filter_by(email=STAFF.email).one()
        db.session.commit()
    site.log_in(STUDENT)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Your Ticket" in site.text())
    assert len(join_call_buttons(site)) == 1
    # Waiting for help, they still have the group's own.
    set_ticket_status(app, ticket_id, TicketStatus.pending)
    site.wait(lambda: "Queued" in site.text(), timeout=POLL_WAIT)
    assert len(join_call_buttons(site)) == 1
    assert site.console_errors() == []


def test_group_page_keeps_its_call_when_its_ticket_moves(site, app):
    """A group's ticket moved to another room has a call of its own there: while it's
    helped, the members still have the group's call too."""
    ticket_id, group_id = group_ticket_seen_by_staff(site, app)
    with app.app_context():
        Location.query.filter_by(name="Cory 247").one().online = True
        soda = Location(name="Soda 271", course="cs61a", visible=True, online=True, link="")
        db.session.add(soda)
        db.session.flush()
        db.session.get(Group, group_id).call_url = "https://example.edu/group-call"
        ticket = db.session.get(Ticket, ticket_id)
        ticket.location_id = soda.id
        ticket.call_url = "https://example.edu/ticket-call"
        ticket.status = TicketStatus.assigned
        ticket.helper = User.query.filter_by(email=STAFF.email).one()
        db.session.commit()
    site.log_in(STUDENT)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Your Ticket" in site.text())
    assert len(join_call_buttons(site)) == 2
    assert site.console_errors() == []


def test_group_page_keeps_the_help_call_from_others(site, app):
    """A student outside a group, on its page, isn't offered the call where staff
    are helping it, even in a room with a link of its own."""
    staff_and_student_signed_in(site)
    ticket_id, group_id = group_with_a_ticket(app)
    with app.app_context():
        location = Location.query.filter_by(name="Cory 247").one()
        location.online = True
        location.link = "https://example.edu/room-call"
        ticket = db.session.get(Ticket, ticket_id)
        ticket.status = TicketStatus.assigned
        ticket.helper = User.query.filter_by(email=STAFF.email).one()
        db.session.commit()
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Group's Ticket" in site.text())
    assert "Join Group" in site.text()
    assert not join_call_buttons(site)
    assert site.console_errors() == []


def test_a_groups_earlier_ticket_page_is_a_ticket(site, app):
    """A group's resolved ticket, once it has asked for help again, shows as a
    ticket, not as the group, which has a ticket of its own."""
    old_ticket_id, group_id = group_ticket_seen_by_staff(site, app)
    set_ticket_status(app, old_ticket_id, TicketStatus.resolved)
    new_ticket_id = add_ticket(app, "maker@example.edu")
    with app.app_context():
        db.session.get(Group, group_id).ticket_id = new_ticket_id
        db.session.commit()
    site.visit(f"{COURSE}/tickets/{old_ticket_id}")
    site.wait(lambda: "Ticket Maker" in site.text())
    assert "Stuck on the base case" not in site.text()
    assert site.button("Revive")
    site.visit(f"{COURSE}/tickets/{new_ticket_id}")
    site.wait(lambda: "Stuck on the base case" in site.text())
    assert site.console_errors() == []


def test_group_ticket_page_once_the_group_asks_again(site, app):
    """A member asks for help again from the page of their group's resolved ticket:
    the page stays that ticket's, rather than showing the group's new one under the
    old one's address, with buttons that act on it."""
    old_ticket_id, _ = group_ticket_seen_by_staff(site, app)
    set_ticket_status(app, old_ticket_id, TicketStatus.resolved)
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="is_queue_open").one().value = "true"
        db.session.commit()
    site.log_in(STUDENT)
    site.visit(f"{COURSE}/tickets/{old_ticket_id}")
    site.button("Ask for Help (as a group)").click()
    site.wait(lambda: "Stuck on the base case" not in site.text())
    with app.app_context():
        assert Ticket.query.filter_by(status=TicketStatus.pending).count() == 1
    assert "Ticket Maker" in site.text()
    assert not site.driver.find_elements(By.XPATH, '//button[normalize-space()="Delete"]')
    assert site.console_errors() == []


def test_chat_draft_stays_with_its_ticket(site, app):
    """A message half typed on one ticket's page isn't left in the box on the next
    ticket's, where sending it would post it to another student."""
    staff_and_student_signed_in(site)
    first = add_ticket(app, STUDENT.email)
    help_ticket(app, first)
    with app.app_context():
        db.session.add(student_in_cs61a("next@example.edu", "Next Student"))
        db.session.commit()
    second = add_ticket(app, "next@example.edu")
    site.log_in(STAFF)
    site.visit(f"{COURSE}/tickets/{first}")
    site.wait(lambda: "Being helped by you" in site.text())
    chat_input(site).send_keys("Half a thought")
    site.button("Resolve and Next").click()
    site.wait(lambda: site.driver.current_url.rstrip("/").endswith(f"/tickets/{second}"))
    box = site.wait(lambda: site.driver.find_elements(By.CSS_SELECTOR, ".chat-box input[aria-label=Message]"))[0]
    assert box.get_attribute("value") == ""
    assert site.console_errors() == []


def test_request_and_resolve_ticket(site, app):
    # The student asks for help with Hog question 3 in Cory 247...
    site.log_in(STUDENT)
    site.visit(COURSE + "/")
    Select(site.driver.find_element(By.ID, "assignment_id")).select_by_visible_text("Hog")
    Select(site.driver.find_element(By.ID, "location_id")).select_by_visible_text("Cory 247")
    site.driver.find_element(By.ID, "question").send_keys("3")
    site.button("Request").click()
    # ...and lands on the ticket's page.
    site.wait(lambda: "/tickets/" in site.driver.current_url)
    site.wait(lambda: "Queued" in site.text())
    with app.app_context():
        ticket_id = Ticket.query.one().id

    # A TA helps them, then resolves the ticket.
    site.log_in(STAFF)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.button("Help").click()
    site.wait(lambda: "Being helped by you" in site.text())
    site.button("Resolve").click()
    site.wait(lambda: "Resolved by you" in site.text()
              or site.driver.current_url.rstrip("/").endswith(COURSE))
    with app.app_context():
        assert Ticket.query.one().status.name == "resolved"
    assert site.console_errors() == []


def staff_and_student_signed_in(site):
    """Both have signed in once, so they're users; the student is signed in now."""
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    site.log_in(STUDENT)
    site.visit(COURSE + "/")


def add_ticket(app, email, **kwargs):
    """A pending ticket of the user with this email, and its id."""
    with app.app_context():
        user = User.query.filter_by(email=email).one()
        ticket = Ticket(user=user, status=TicketStatus.pending, question="3", description="",
                        assignment_id=1, location_id=1, course="cs61a", **kwargs)
        db.session.add(ticket)
        db.session.commit()
        return ticket.id


def set_ticket_status(app, ticket_id, status):
    with app.app_context():
        db.session.get(Ticket, ticket_id).status = status
        db.session.commit()


def help_ticket(app, ticket_id):
    """Staff take the ticket."""
    with app.app_context():
        ticket = db.session.get(Ticket, ticket_id)
        ticket.status = TicketStatus.assigned
        ticket.helper = User.query.filter_by(email=STAFF.email).one()
        db.session.commit()


def add_group_for_ticket(app, ticket_id, *members):
    """An active group asking for help with the ticket, in party mode, with these
    users, by email, in it: its id."""
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="party_enabled").one().value = "true"
        group = Group(question="3", description="", assignment_id=1, location_id=1, course="cs61a",
                      group_status=GroupStatus.active, ticket_id=ticket_id)
        db.session.add(group)
        db.session.commit()
        group_id = group.id
    for email in members:
        set_attendance(app, group_id, email, GroupAttendanceStatus.present)
    return group_id


def group_with_a_ticket(app, *members):
    """An active group with a pending ticket another student made, and these users,
    by email, in it too: the ticket's and the group's ids."""
    with app.app_context():
        db.session.add(student_in_cs61a("maker@example.edu", "Ticket Maker"))
        db.session.commit()
    ticket_id = add_ticket(app, "maker@example.edu")
    return ticket_id, add_group_for_ticket(app, ticket_id, "maker@example.edu", *members)


def set_attendance(app, group_id, email, status):
    """Whether the user with this email is in the group, present, or has left it, gone."""
    with app.app_context():
        user = User.query.filter_by(email=email).one()
        attendance = GroupAttendance.query.filter_by(group_id=group_id, user_id=user.id).one_or_none()
        if attendance is None:
            db.session.add(GroupAttendance(group_id=group_id, user_id=user.id, course="cs61a",
                                           group_attendance_status=status))
        else:
            attendance.group_attendance_status = status
        db.session.commit()


def fake_notifications(site):
    """From the next page opened: the page is in the background, and the
    notifications it shows are recorded in window.notifications, with their text
    and whether each has been closed."""
    site.scripts.append(site.add_script("""(() => {
        window.notifications = [];
        window.Notification = function (title, options) {
            this.title = title;
            this.body = options && options.body;
            this.closed = false;
            window.notifications.push(this);
        };
        window.Notification.prototype.close = function () { this.closed = true; };
        window.Notification.permission = "granted";
        document.hasFocus = () => false;
    })();"""))


def notifications(site):
    """The titles of the notifications the page has shown."""
    return site.driver.execute_script("return window.notifications.map((n) => n.title)")


def name_called(site):
    """Whether each "Your name is being called" notification is still open."""
    return site.driver.execute_script("""return window.notifications
        .filter((n) => n.title === "Your name is being called").map((n) => !n.closed)""")


def name_called_by(site):
    """The text of each "Your name is being called" notification."""
    return site.driver.execute_script("""return window.notifications
        .filter((n) => n.title === "Your name is being called").map((n) => n.body)""")


def test_group_member_is_told_their_name_is_called(site, app):
    """A group's member who didn't make the group's ticket is told, too, when staff
    start helping it, even having joined only since the page last heard."""
    staff_and_student_signed_in(site)
    ticket_id, group_id = group_with_a_ticket(app)
    fake_notifications(site)
    site.visit(COURSE + "/party")
    site.settle()
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.present)
    help_ticket(app, ticket_id)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    assert site.console_errors() == []


def test_name_called_closes_once_the_ticket_is_resolved(site, app):
    staff_and_student_signed_in(site)
    ticket_id, _ = group_with_a_ticket(app, STUDENT.email)
    fake_notifications(site)
    site.visit(COURSE + "/party")
    site.settle()
    help_ticket(app, ticket_id)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    set_ticket_status(app, ticket_id, TicketStatus.resolved)
    site.wait(lambda: name_called(site) == [False], timeout=POLL_WAIT)
    assert site.console_errors() == []


def test_name_called_closes_after_leaving_the_group(site, app):
    """Someone told their name was called who has left the group since: it closes
    once staff stop helping the ticket."""
    staff_and_student_signed_in(site)
    ticket_id, group_id = group_with_a_ticket(app, STUDENT.email)
    fake_notifications(site)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Leave Group" in site.text())
    help_ticket(app, ticket_id)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.gone)
    # Once the page has heard they left (it no longer offers to leave)...
    site.wait(lambda: "Leave Group" not in site.text(), timeout=POLL_WAIT)
    set_ticket_status(app, ticket_id, TicketStatus.pending)
    # ...staff put the ticket back in the queue.
    site.wait(lambda: name_called(site) == [False], timeout=POLL_WAIT)
    assert site.console_errors() == []


def test_group_member_is_told_when_the_ticket_is_taken_at_once(site, app):
    """A group's ticket asked for and taken between two of a member's updates, so
    their page never sees it waiting: they're still told."""
    staff_and_student_signed_in(site)
    fake_notifications(site)
    site.visit(COURSE + "/party")
    site.settle()
    ticket_id, _ = group_with_a_ticket(app, STUDENT.email)
    help_ticket(app, ticket_id)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    assert site.console_errors() == []


def test_name_called_when_staff_continue_a_ticket_on_hold(site, app):
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    help_ticket(app, ticket_id)
    set_ticket_status(app, ticket_id, TicketStatus.juggled)
    fake_notifications(site)
    site.visit(COURSE + "/")
    site.settle()
    set_ticket_status(app, ticket_id, TicketStatus.assigned)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    assert site.console_errors() == []


def test_name_called_again_when_the_ticket_is_handed_on(site, app):
    """A ticket already being helped when the page opens isn't announced; handed to
    someone else, it is, naming them."""
    site.log_in(ADMIN)
    site.visit(COURSE + "/")
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    help_ticket(app, ticket_id)
    fake_notifications(site)
    site.visit(COURSE + "/")
    site.settle()
    assert name_called(site) == []
    with app.app_context():
        db.session.get(Ticket, ticket_id).helper = User.query.filter_by(email=ADMIN.email).one()
        db.session.commit()
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    assert name_called_by(site) == [f"{ADMIN.name} is looking for you in Cory 247"]
    assert site.console_errors() == []


def test_name_called_again_when_the_ticket_moves_room(site, app):
    staff_and_student_signed_in(site)
    with app.app_context():
        db.session.add(Location(name="Soda 271", course="cs61a", visible=True, online=False, link=""))
        db.session.commit()
        soda_id = Location.query.filter_by(name="Soda 271").one().id
    ticket_id = add_ticket(app, STUDENT.email)
    help_ticket(app, ticket_id)
    fake_notifications(site)
    site.visit(COURSE + "/")
    site.settle()
    with app.app_context():
        db.session.get(Ticket, ticket_id).location_id = soda_id
        db.session.commit()
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    assert name_called_by(site) == [f"{STAFF.name} is looking for you in Soda 271"]
    assert site.console_errors() == []


def test_name_called_closes_when_handed_on_after_leaving_the_group(site, app):
    """Someone told their name was called who has left the group since isn't told
    of the new helper, and what they were told closes."""
    site.log_in(ADMIN)
    site.visit(COURSE + "/")
    staff_and_student_signed_in(site)
    ticket_id, group_id = group_with_a_ticket(app, STUDENT.email)
    fake_notifications(site)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Leave Group" in site.text())
    help_ticket(app, ticket_id)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: name_called(site) == [True], timeout=POLL_WAIT)
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.gone)
    # Once the page has heard they left (it no longer offers to leave)...
    site.wait(lambda: "Leave Group" not in site.text(), timeout=POLL_WAIT)
    with app.app_context():
        db.session.get(Ticket, ticket_id).helper = User.query.filter_by(email=ADMIN.email).one()
        db.session.commit()
    # ...staff hand the ticket on.
    site.wait(lambda: name_called(site) == [False], timeout=POLL_WAIT)
    assert site.console_errors() == []


def config_value(app, key):
    with app.app_context():
        return ConfigEntry.query.filter_by(course="cs61a", key=key).one().value


def test_admin_saves_settings(site, app):
    site.log_in(STAFF)
    site.visit(COURSE + "/admin")

    # a setting with a Save button: the hold delay
    delay = site.driver.find_element(By.CSS_SELECTOR, "input[type=number]")
    site.type_over(delay, "12")
    site.driver.find_elements(By.CSS_SELECTOR, "button[name=btn-submit]")[0].click()
    site.wait(lambda: config_value(app, "juggling_delay") == "12")
    # the button is disabled while saving, then back
    site.wait(lambda: site.driver.find_elements(By.CSS_SELECTOR, "button[name=btn-submit]")[0].is_enabled())

    # a switch: whether the queue is open
    switch = site.driver.find_element(By.CSS_SELECTOR, "input[role=switch]")
    switch.click()
    site.wait(lambda: config_value(app, "is_queue_open") == "false")
    label = site.driver.find_element(By.CSS_SELECTOR, f"label[for='{switch.get_attribute('id')}']").text
    # the setting's name, for screen readers, then the state shown
    assert label.startswith("Queue open to new tickets")
    assert label.endswith("Closed")
    switch.click()
    site.wait(lambda: config_value(app, "is_queue_open") == "true")
    assert site.console_errors() == []


def location_switches(site):
    """The Locations page's switches, by their labels' names."""
    switches = {}
    for switch in site.driver.find_elements(By.CSS_SELECTOR, "input[role=switch]"):
        label = site.driver.find_element(By.CSS_SELECTOR, f"label[for='{switch.get_attribute('id')}']")
        switches[label.get_attribute("textContent")] = switch
    return switches


def test_only_online_locations_say_who_sets_the_call_link(site, app):
    site.log_in(STAFF)
    site.visit(COURSE + "/admin/locations")
    site.wait(lambda: any(name.startswith("Cory 247 online") for name in location_switches(site)))
    assert not any(name.startswith("Who sets") for name in location_switches(site))
    assert "Not online" in site.driver.find_element(By.TAG_NAME, "table").get_attribute("textContent")

    next(switch for name, switch in location_switches(site).items() if name.startswith("Cory 247 online")).click()
    site.wait(lambda: any(name.startswith("Who sets Cory 247's call link") for name in location_switches(site)))
    next(switch for name, switch in location_switches(site).items() if name.startswith("Who sets")).click()

    def asks_call_link():
        with app.app_context():
            return Location.query.filter_by(name="Cory 247").one().asks_call_link

    site.wait(lambda: asks_call_link() is False)
    assert site.console_errors() == []


def ticket_description(app, ticket_id):
    """From a new session each time, so it isn't a copy the session already loaded."""
    with app.app_context():
        return db.session.get(Ticket, ticket_id).description


def test_ticket_description_is_saved(site, app):
    with app.app_context():
        student = student_in_cs61a(STUDENT.email, STUDENT.name)
        db.session.add(student)
        db.session.flush()
        ticket = Ticket(user=student, status=TicketStatus.pending, assignment_id=1, location_id=1,
                        question="3", description="Old description", course="cs61a")
        db.session.add(ticket)
        db.session.commit()
        ticket_id = ticket.id

    site.log_in(STUDENT)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    box = site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, "textarea.description-box"))
    assert box.get_attribute("value") == "Old description"
    site.type_over(box, "New description")
    site.button("Save Description").click()
    site.wait(lambda: ticket_description(app, ticket_id) == "New description")
    assert site.console_errors() == []


def test_error_page_home_button(site):
    site.log_in(STAFF)
    site.visit(COURSE + "/no_such_page")
    site.button("Home").click()
    site.wait(lambda: "Waiting (0)" in site.text())
    assert site.driver.current_url.rstrip("/").endswith(COURSE)


def test_signed_out_queue_goes_to_the_party_page(site, app):
    site.visit(COURSE + "/")  # sets up the course's settings
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="party_enabled").one().value = "true"
        db.session.commit()
    site.visit(COURSE + "/queue")
    site.wait(lambda: site.driver.current_url.rstrip("/").endswith(COURSE))
    assert "Page Not Found" not in site.text()
    assert site.console_errors() == []


def test_welcome_message_references_without_semicolons(site, app):
    """Messages written for react-markdown 4, which decoded `&nbsp` like `&nbsp;`."""
    site.log_in(STAFF)
    site.visit(COURSE + "/")  # sets up the course's settings
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="welcome").one().value = \
            "Office hours&nbsp&nbsp;today &copy CS 61A &amp `&nbsp` &#160!\n\n" \
            "[Zoom](https://berkeley.zoom.us/j/1?pwd=x&region=us)"
        db.session.commit()
    site.visit(COURSE + "/")
    site.wait(lambda: "Office hours" in site.text())
    # textContent, since Selenium's text turns non-breaking spaces into spaces
    text = site.driver.execute_script("return document.querySelector('.alert-info p').textContent")
    assert text == "Office hours\u00a0\u00a0today \u00a9 CS 61A & &nbsp \u00a0!"
    # but not in links' addresses
    link = site.driver.find_element(By.LINK_TEXT, "Zoom")
    assert link.get_attribute("href") == "https://berkeley.zoom.us/j/1?pwd=x&region=us"
    assert site.console_errors() == []


def test_group_that_does_not_exist(site):
    """Staff see that it isn't found, after asking for it once."""
    site.watch_requests()
    site.log_in(STAFF)
    site.visit(f"{COURSE}/groups/12345")
    site.wait(lambda: "Not found" in site.text(), timeout=POLL_WAIT)
    time.sleep(2)
    assert site.requests("load_group") == 1
    assert site.console_errors() == []


def test_group_page_with_an_id_that_is_not_a_number(site):
    site.log_in(STAFF)
    site.visit(f"{COURSE}/groups/abc")
    site.wait(lambda: "Not found" in site.text())


def test_group_page_asks_again_after_a_failed_request(site):
    """A group that doesn't exist: the first request fails, as if the network were down,
    and the page asks again once it's back online."""
    site.watch_requests(fail={"load_group": 1})
    site.log_in(STAFF)
    site.visit(f"{COURSE}/groups/12345")
    # the page's next poll (every second here) brings it back online
    site.wait(lambda: "Not found" in site.text())
    assert site.requests("load_group") == 2


def test_group_without_a_question(site, app):
    add_group(app, question="")
    site.log_in(STAFF)
    site.visit(COURSE + "/party")
    # the group's card, which shows its assignment, question and location
    card = site.wait(lambda: next(iter(site.driver.find_elements(By.CSS_SELECTOR, ".card-holder .card")), None))
    site.wait(lambda: "Hog" in card.text and "Cory 247" in card.text)
    assert "QNaN" not in card.text


def test_failed_setting_save_can_be_tried_again(site):
    site.watch_requests(fail={"update_config": 1})
    site.log_in(STAFF)
    site.visit(COURSE + "/admin")
    delay = site.driver.find_element(By.CSS_SELECTOR, "input[type=number]")
    site.type_over(delay, "12")
    save = site.driver.find_elements(By.CSS_SELECTOR, "button[name=btn-submit]")[0]
    save.click()
    site.wait(lambda: site.requests("update_config") == 1)
    site.wait(lambda: save.is_enabled() and "is-loading" not in save.get_attribute("class"))


def test_a_request_the_server_cant_read_shows_its_message(site):
    """A 400 is shown as a warning, as the request's answer, not as the page
    going offline."""
    # Saving a setting asks to change a location instead, with no id.
    site.scripts.append(site.add_script("""(() => {
        const fetch = window.fetch;
        window.fetch = (url, options) => {
          if (String(url).endsWith("/api/update_config")) {
            url = String(url).replace("update_config", "update_location");
            options = {...options, body: "{}"};
          }
          return fetch(url, options);
        };
    })();"""))
    site.log_in(STAFF)
    site.visit(COURSE + "/admin")
    site.driver.find_element(By.CSS_SELECTOR, "input[role=switch]").click()
    site.wait(lambda: "The request has no id." in site.text())
    # The page didn't take the answer for a lost connection.
    assert "Connection lost" not in site.text()


def test_next_ticket_shows_the_next_tickets_assignment(site, app):
    """Not the previous ticket's, left over from its page."""
    with app.app_context():
        maps = Assignment(name="Maps", course="cs61a", visible=True)
        db.session.add(maps)
        tickets = []
        for email, assignment_id, question in (("first@example.edu", 1, "3"), ("second@example.edu", 2, "7")):
            student = student_in_cs61a(email, email)
            db.session.add(student)
            db.session.flush()
            ticket = Ticket(user=student, status=TicketStatus.pending, assignment_id=assignment_id, location_id=1,
                            question=question, description="", course="cs61a")
            db.session.add(ticket)
            db.session.flush()
            tickets.append(ticket.id)
        db.session.commit()
    first, second = tickets

    site.log_in(STAFF)
    site.visit(f"{COURSE}/tickets/{first}")
    site.button("Help").click()
    site.wait(lambda: "Being helped by you" in site.text())
    site.button("Resolve").click()
    site.wait(lambda: "Resolved by" in site.text())
    site.button("Next Ticket").click()
    site.wait(lambda: site.driver.current_url.rstrip("/").endswith(f"/tickets/{second}"))
    site.wait(lambda: site.driver.find_element(By.ID, "question").get_attribute("value") == "7")
    assert Select(site.driver.find_element(By.ID, "assignment_id")).first_selected_option.text == "Maps"

    assert "Update Assignment" not in site.text()
    assert site.console_errors() == []


def test_staff_see_a_timed_magic_word(site, app):
    site.visit(COURSE + "/")  # sets up the course's settings
    with app.app_context():
        settings = {"queue_magic_word_mode": "timed_numeric", "queue_magic_word_data": "0123456789abcdef:60:1000:9999"}
        for key, value in settings.items():
            ConfigEntry.query.filter_by(course="cs61a", key=key).one().value = value
        db.session.commit()
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    # right away, not after the first ten-second refresh
    site.wait(lambda: "Magic word:" in site.text(), timeout=5)
    assert site.console_errors() == []


def test_description_is_asked_for_when_required(site, app):
    """When the course requires a description, the Request button asks for one in a dialog."""
    site.visit(COURSE + "/")  # sets up the course's settings
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="description_required").one().value = "true"
        db.session.commit()
    site.log_in(STUDENT)
    site.visit(COURSE + "/")
    Select(site.driver.find_element(By.ID, "assignment_id")).select_by_visible_text("Hog")
    Select(site.driver.find_element(By.ID, "location_id")).select_by_visible_text("Cory 247")
    site.driver.find_element(By.ID, "question").send_keys("3")
    site.button("Request").click()
    dialog = site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, "[role=dialog]"))
    box = dialog.find_element(By.ID, "description-box")
    # the dialog takes the focus, so it can be used from the keyboard
    site.wait(lambda: site.driver.execute_script("return arguments[0].contains(document.activeElement)", dialog))
    site.type_over(box, "My tests time out")
    dialog.find_element(By.CSS_SELECTOR, "button[type=submit]").click()
    site.wait(lambda: "/tickets/" in site.driver.current_url)
    with app.app_context():
        assert Ticket.query.one().description == "My tests time out"
    assert site.console_errors() == []


def test_account_menu_signs_out(site):
    site.log_in(STAFF)
    site.visit(COURSE + "/")
    menu = site.driver.find_element(By.ID, "account-menu")
    assert menu.get_attribute("aria-expanded") == "false"
    menu.click()
    site.wait(lambda: menu.get_attribute("aria-expanded") == "true")
    site.button("Log Out").click()
    # the landing page, signed out
    site.wait(lambda: site.driver.current_url == site.base_url + "/")
    site.visit(COURSE + "/")
    assert "Hi! Please sign in" in site.text()


def test_admin_makes_an_api_key_a_script_can_use(site, app):
    # TAs who aren't admins don't get the tab.
    site.log_in(STAFF)
    site.visit(COURSE + "/admin")
    assert "API Keys" not in site.text()
    # Nor the page, if they go to it directly.
    site.visit(COURSE + "/admin/api-keys")
    site.wait(lambda: "Lead TAs in bCourses can make API keys" in site.text())
    assert not site.driver.find_elements(By.ID, "api-key-name")

    site.log_in(ADMIN)
    site.visit(COURSE + "/admin")
    site.button("API Keys").click()
    site.wait(lambda: "No one has an API key" in site.text())
    site.driver.find_element(By.ID, "api-key-name").send_keys("Weekly stats")
    site.button("Create key").click()
    key = site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, "[aria-label='New API key']")
                    .get_attribute("value"))
    site.wait(lambda: "…" + key[-4:] in site.text())

    request = urllib.request.Request(f"{site.base_url}{COURSE}/api/sudo/get_assignments", method="POST",
                                     data=json.dumps({"args": {}}).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request) as response:
        body = json.load(response)
    assert body["success"] and [a["name"] for a in body["data"]] == ["Hog"]
    assert site.console_errors() == []


def test_leaving_a_group_with_your_ticket_asks_first(site, app):
    # The dialog is sweetalert2's, whose styles must come from the bundle: the
    # Content-Security-Policy refuses the <style> element it would add itself.
    site.log_in(STUDENT)
    site.visit(COURSE + "/")
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="party_enabled").one().value = "true"
        student = User.query.filter_by(email=STUDENT.email).one()
        group = Group(question="3", description="", assignment_id=1, location_id=1, course="cs61a",
                      group_status=GroupStatus.active)
        ticket = Ticket(user=student, status=TicketStatus.pending, question="3", description="",
                        assignment_id=1, location_id=1, course="cs61a")
        db.session.add_all([group, ticket])
        db.session.flush()
        db.session.add(GroupAttendance(group_id=group.id, user_id=student.id, course="cs61a",
                                       group_attendance_status=GroupAttendanceStatus.present))
        group.ticket_id = ticket.id
        db.session.commit()
        group_id = group.id
    site.visit(f"{COURSE}/groups/{group_id}")
    site.button("Leave Group").click()
    site.wait(lambda: "Are you sure?" in site.text())
    site.button("Cancel").click()
    site.wait(lambda: "Are you sure?" not in site.text())
    with app.app_context():
        assert GroupAttendance.query.one().group_attendance_status == GroupAttendanceStatus.present
    assert site.console_errors() == []


def test_group_page_once_party_mode_is_off(site, app):
    """Groups stay open when staff turn party mode off: their members are asked to
    leave, other students can't join, and staff can still join to help."""
    group_id = add_group(app)
    site.log_in(STUDENT)
    # Opening the course makes its settings, with party mode off.
    site.visit(COURSE + "/")
    with app.app_context():
        student_id = User.query.filter_by(email=STUDENT.email).one().id
        db.session.add(GroupAttendance(group_id=group_id, user_id=student_id, course="cs61a",
                                       group_attendance_status=GroupAttendanceStatus.present))
        db.session.commit()
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Staff have turned off groups" in site.text())
    assert "Ask for Help" not in site.text()
    site.button("Leave Group").click()
    site.wait(lambda: "Staff have turned off groups" not in site.text())
    with app.app_context():
        attendance = GroupAttendance.query.filter_by(group_id=group_id, user_id=student_id).one()
        assert attendance.group_attendance_status == GroupAttendanceStatus.gone
    # No longer a member, the student can't join again.
    site.visit(f"{COURSE}/groups/{group_id}")
    site.button("Return to Home")
    assert "Join Group" not in site.text()
    site.log_in(STAFF)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.button("Join Group").click()
    site.button("Leave Group")
    assert site.console_errors() == []


def test_joining_a_group_asks_for_the_magic_word(site, app):
    group_id = add_group(app)
    site.log_in(STUDENT)
    # Opening the course makes its settings.
    site.visit(COURSE + "/")
    with app.app_context():
        for key, value in (("party_enabled", "true"), ("queue_magic_word_mode", "text"),
                           ("queue_magic_word_data", "oski")):
            ConfigEntry.query.filter_by(course="cs61a", key=key).one().value = value
        db.session.commit()
    site.visit(f"{COURSE}/groups/{group_id}")
    site.button("Join Group").click()
    site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, ".swal2-input"))
    # Cancelling joins nothing.
    site.button("Cancel").click()
    site.wait(lambda: "Magic word" not in site.text())
    site.button("Join Group").click()
    field = site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, ".swal2-input"))
    # Not a password field, which browsers offer to save as a login.
    assert field.get_attribute("type") == "text"
    field.send_keys("oski")
    site.button("Join").click()
    site.button("Leave Group")
    with app.app_context():
        student = User.query.filter_by(email=STUDENT.email).one()
        assert GroupAttendance.query.filter_by(group_id=group_id, user_id=student.id).one()
    assert site.console_errors() == []


def staff_short_name(app):
    with app.app_context():
        return User.query.filter_by(email=STAFF.email).one().short_name


def chat_input(site):
    return site.driver.find_element(By.CSS_SELECTOR, ".chat-box input[aria-label=Message]")


def add_messages(app, *messages, **chat):
    """Chat messages, as (email of who sent it, body), in one commit, to the chat
    named by chat: ticket_id= or group_id=."""
    with app.app_context():
        for email, body in messages:
            user = User.query.filter_by(email=email).one()
            db.session.add(ChatMessage(body=body, user=user, course="cs61a", **chat))
        db.session.commit()


def test_chat_notifies_only_of_new_messages(site, app):
    """A ticket page opened in the background doesn't notify of the messages
    already there, or of one's own, only of others' that arrive later."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    add_messages(app, (STAFF.email, "Old message"), ticket_id=ticket_id)
    fake_notifications(site)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Old message" in site.text())
    assert notifications(site) == []
    from_staff = "New Chat Message from " + staff_short_name(app)

    # the page's next poll (every second here) brings the change
    add_messages(app, (STAFF.email, "New message"), ticket_id=ticket_id)
    site.wait(lambda: "New message" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == [from_staff]

    # Staff's reply, then the student's own message, arrive in one update.
    add_messages(app, (STAFF.email, "Reply"), (STUDENT.email, "Mine"), ticket_id=ticket_id)
    site.wait(lambda: "Mine" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == [from_staff, from_staff]

    add_messages(app, (STUDENT.email, "Only mine"), ticket_id=ticket_id)
    site.wait(lambda: "Only mine" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == [from_staff, from_staff]

    add_messages(app, (STAFF.email, "First"), (STAFF.email, "Second"), ticket_id=ticket_id)
    site.wait(lambda: "Second" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == [from_staff, from_staff, "2 New Chat Messages"]
    assert site.console_errors() == []


def test_chat_notifies_of_a_message_saved_after_a_later_one(site, app):
    """A message sent first but saved last arrives before one the page has seen, in
    the middle of the chat rather than at its end: it still notifies."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    fake_notifications(site)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    with app.app_context():
        student = User.query.filter_by(email=STUDENT.email).one()
        db.session.add(ChatMessage(id=100, body="Mine", user=student, ticket_id=ticket_id, course="cs61a"))
        db.session.commit()
    # the page's next poll (every second here) brings the change
    site.wait(lambda: "Mine" in site.text(), timeout=POLL_WAIT)
    with app.app_context():
        staff = User.query.filter_by(email=STAFF.email).one()
        db.session.add(ChatMessage(id=50, body="Sent first", user=staff, ticket_id=ticket_id, course="cs61a"))
        db.session.commit()
    site.wait(lambda: "Sent first" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == ["New Chat Message from " + staff_short_name(app)]
    assert site.console_errors() == []


def test_chat_when_the_group_goes_away(site, app):
    """Once a ticket's group is gone, its page shows the ticket's own chat, which is
    empty, in the background, rather than going blank, and its new messages notify."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    group_id = add_group_for_ticket(app, ticket_id, STUDENT.email)
    add_messages(app, (STAFF.email, "Group message"), group_id=group_id)
    fake_notifications(site)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Group message" in site.text())
    with app.app_context():
        db.session.get(Group, group_id).group_status = GroupStatus.resolved
        db.session.commit()
    # the page's next poll (every second here) brings the change
    site.wait(lambda: "Group message" not in site.text(), timeout=POLL_WAIT)
    assert chat_input(site).is_enabled()
    assert notifications(site) == []
    add_messages(app, (STAFF.email, "Ticket message"), ticket_id=ticket_id)
    site.wait(lambda: "Ticket message" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == ["New Chat Message from " + staff_short_name(app)]
    assert site.console_errors() == []


def test_chat_once_the_group_can_be_seen(site, app):
    """A student on a group's page in the background, who can't see its chat, joins
    it: the messages already there don't notify. Until then they can't send to it."""
    group_id = add_group(app)
    add_messages(app, ("grouped@example.edu", "Before you joined"), group_id=group_id)
    site.log_in(STUDENT)
    site.visit(COURSE + "/")
    fake_notifications(site)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: "Grouped Student" in site.text())
    assert "Before you joined" not in site.text()
    assert not chat_input(site).is_enabled()
    assert chat_input(site).get_attribute("placeholder") == "Join the group to chat"
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.present)
    # the page's next poll (every second here) brings the change
    site.wait(lambda: "Before you joined" in site.text(), timeout=POLL_WAIT)
    assert chat_input(site).is_enabled()
    assert notifications(site) == []
    assert site.console_errors() == []


def test_ticket_page_chat_once_the_group_can_be_seen_again(site, app):
    """The ticket's maker, on its page in the background, is out of its group for a
    while, so can't see the group's chat, then back: its old messages don't notify.
    Another student stays in the group: a group its last member leaves is closed."""
    staff_and_student_signed_in(site)
    ticket_id = add_ticket(app, STUDENT.email)
    with app.app_context():
        db.session.add(student_in_cs61a("other@example.edu", "Other Student"))
        db.session.commit()
    group_id = add_group_for_ticket(app, ticket_id, STUDENT.email, "other@example.edu")
    add_messages(app, (STAFF.email, "Group message"), group_id=group_id)
    fake_notifications(site)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    site.wait(lambda: "Group message" in site.text())
    # the page's next poll (every second here) brings the change
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.gone)
    site.wait(lambda: "Group message" not in site.text()
              and site.driver.find_elements(By.CSS_SELECTOR, ".chat-box input[aria-label=Message]"), timeout=POLL_WAIT)
    set_attendance(app, group_id, STUDENT.email, GroupAttendanceStatus.present)
    site.wait(lambda: "Group message" in site.text(), timeout=POLL_WAIT)
    assert notifications(site) == []
    assert site.console_errors() == []


def current_nav_link(site):
    """The text of the navbar's link to the page that's open, if it has one."""
    links = site.driver.find_elements(By.CSS_SELECTOR, "nav a[aria-current=page]")
    return links[0].text if links else None


def test_banners_stay_on_their_page(site, app):
    """A banner sent with a redirect shows on the page it goes to, and goes away when
    another page opens, including on going back."""
    group_id = add_group(app)
    site.log_in(STUDENT)
    # Opening the course makes its settings.
    site.visit(COURSE + "/")
    with app.app_context():
        for key, value in (("party_enabled", "true"), ("queue_magic_word_mode", "text"),
                           ("queue_magic_word_data", "oski")):
            ConfigEntry.query.filter_by(course="cs61a", key=key).one().value = value
        db.session.commit()
    site.visit(f"{COURSE}/groups/{group_id}")
    site.button("Join Group").click()
    field = site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, ".swal2-input"))
    field.send_keys("wrong")
    site.button("Join").click()
    # The refusal goes to the party page, the course's first page with party mode on.
    # The address changes before the page is drawn, so wait for the navbar's link to
    # the page to be the current one, which is drawn with it.
    site.wait(lambda: current_nav_link(site) == "Party")
    assert "Invalid magic_word" in site.text()
    site.button("Queue").click()
    site.wait(lambda: current_nav_link(site) == "Queue")
    assert "Invalid magic_word" not in site.text()
    site.driver.back()
    site.wait(lambda: current_nav_link(site) == "Party")
    assert "Invalid magic_word" not in site.text()
    assert site.console_errors() == []


def test_sign_in_expired_banner_goes_with_the_page_it_sends_people_to(site, app, monkeypatch):
    """A group page sends someone whose sign-in expired to the home page, by itself:
    the banner saying why goes with them."""
    group_id = add_group(app)
    site.log_in(STUDENT)
    monkeypatch.setitem(app.config, "SIGN_IN_MAX_AGE", -1)
    site.visit(f"{COURSE}/groups/{group_id}")
    site.wait(lambda: site.driver.current_url.rstrip("/") == f"{site.base_url}{COURSE}")
    # the home page as it's drawn for signed-out visitors
    site.button("Login")
    assert "Your sign-in expired" in site.text()
    assert site.console_errors() == []


def add_student_ticket(app):
    """A waiting ticket of the seeded student's, and its id."""
    with app.app_context():
        student = student_in_cs61a(STUDENT.email, STUDENT.name)
        ticket = Ticket(user=student, status=TicketStatus.pending, assignment_id=1, location_id=1,
                        question="3", description="", course="cs61a")
        db.session.add_all([student, ticket])
        db.session.commit()
        return ticket.id


def save_too_long_description(site):
    """Asks to save a description longer than the server takes, which it refuses
    without leaving the page. The box stops typing at the limit, so this goes
    around it."""
    site.wait(lambda: site.driver.find_element(By.CSS_SELECTOR, "textarea.description-box"))
    site.driver.execute_script("""
        const box = document.querySelector("textarea.description-box");
        box.removeAttribute("maxlength");
        const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
        setValue.call(box, "x".repeat(5001));
        box.dispatchEvent(new Event("input", { bubbles: true }));
    """)
    site.button("Save Description").click()


def test_banner_stays_on_a_page_linked_with_and_without_a_slash(site, app):
    """/tickets/5 and /tickets/5/ are the same page, so going from one to the other
    keeps its banners."""
    ticket_id = add_student_ticket(app)
    site.log_in(STUDENT)
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    save_too_long_description(site)
    site.wait(lambda: "That description is too long" in site.text())
    # the navbar's link to the ticket ends in a slash
    site.button("My Request").click()
    site.wait(lambda: site.driver.current_url.endswith(f"/tickets/{ticket_id}/"))
    # The page is the same either way, so there's no change to wait for.
    time.sleep(1)
    assert "That description is too long" in site.text()
    assert site.console_errors() == []


def test_late_refusal_shows_on_the_page_open_when_it_comes(site, app):
    """The refusal of a save that answers after someone has gone on to the queue
    shows there, so they know it wasn't saved, and goes when they leave the queue."""
    ticket_id = add_student_ticket(app)
    site.log_in(STUDENT)
    # Saves are answered two seconds late.
    site.scripts.append(site.add_script("""(() => {
        const fetch = window.fetch;
        window.fetch = (url, ...rest) => String(url).endsWith("/api/update_ticket")
          ? new Promise((resolve) => setTimeout(resolve, 2000)).then(() => fetch(url, ...rest))
          : fetch(url, ...rest);
    })();"""))
    site.visit(f"{COURSE}/tickets/{ticket_id}")
    save_too_long_description(site)
    site.button("Queue").click()
    site.wait(lambda: current_nav_link(site) == "Queue")
    site.wait(lambda: "That description is too long" in site.text())
    site.driver.back()
    site.wait(lambda: site.driver.find_elements(By.CSS_SELECTOR, "textarea.description-box"))
    assert "That description is too long" not in site.text()
    assert site.console_errors() == []


def test_a_hold_is_listed_once_for_staff(site, app):
    """A hold released to anyone, or one of your own, waits in Waiting for you to pick
    up; On Hold lists only what other staff are holding."""
    staff_and_student_signed_in(site)
    with app.app_context():
        other = User(email="other-ta@example.edu", name="Other TA")
        other.set_role("cs61a", is_staff=True)
        db.session.add_all([other, student_in_cs61a("mine@example.edu", "Mine"),
                            student_in_cs61a("theirs@example.edu", "Theirs")])
        db.session.commit()
        staff_id = User.query.filter_by(email=STAFF.email).one().id
        other_id = other.id
    released = add_ticket(app, STUDENT.email)
    mine = add_ticket(app, "mine@example.edu", helper_id=staff_id)
    theirs = add_ticket(app, "theirs@example.edu", helper_id=other_id)
    set_ticket_status(app, released, TicketStatus.juggled)
    set_ticket_status(app, mine, TicketStatus.juggled)
    set_ticket_status(app, theirs, TicketStatus.rerequested)

    site.log_in(STAFF)
    site.visit(COURSE + "/")
    site.wait(lambda: "Waiting (2)" in site.text() and "On Hold (1)" in site.text())
    assert site.console_errors() == []

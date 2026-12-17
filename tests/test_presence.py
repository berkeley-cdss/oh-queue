"""Who's on staff in the presence count: helpers with an active ticket and staff
with the queue open, read in a fixed number of queries however many there are."""

from oh_queue.models import ConfigEntry, Ticket, TicketStatus, User, db
from tests.test_chat_loading import connect, statements
from tests.test_ticket_permissions import api, people  # noqa: F401 (a fixture)


def helped_by(app, people, student, helper_email, status=TicketStatus.assigned):  # noqa: F811
    """A ticket of the student's, given to a helper who doesn't have the queue open."""
    redirect = api(people[student], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket_id = int(redirect.strip("/").split("/")[-1])
    with app.app_context():
        helper = User.query.filter_by(email=helper_email).one_or_none()
        if helper is None:
            helper = User(email=helper_email, name=helper_email.split("@")[0].title())
            db.session.add(helper)
            db.session.flush()
        ticket = db.session.get(Ticket, ticket_id)
        ticket.helper_id, ticket.status = helper.id, status
        db.session.commit()


def staff_poll(app, people):  # noqa: F811
    # The first poll after a change can do one-off work (a first heartbeat):
    # count the one after it.
    connect(people["staff"])
    with statements(app) as run:
        presence = connect(people["staff"])["presence"]
    return presence, len(run)


def test_helpers_count_once_each_with_staff_who_have_the_queue_open(app, people):  # noqa: F811
    helped_by(app, people, "alice", "h1@example.edu")
    helped_by(app, people, "bob", "h1@example.edu", TicketStatus.juggled)
    helped_by(app, people, "carol", "h2@example.edu")
    # Resolved: no longer helping anyone.
    helped_by(app, people, "dave", "h3@example.edu", TicketStatus.resolved)
    presence, _ = staff_poll(app, people)
    assert presence["staff"] == 3
    assert sorted(presence["staff_list"]) == [
        ["h1@example.edu", "H1"], ["h2@example.edu", "H2"], ["ta@example.edu", "TA Person"]]


def test_more_helpers_take_no_more_queries(app, people):  # noqa: F811
    helped_by(app, people, "alice", "h1@example.edu")
    one = staff_poll(app, people)[1]
    helped_by(app, people, "bob", "h2@example.edu")
    helped_by(app, people, "carol", "h3@example.edu")
    presence, three = staff_poll(app, people)
    assert presence["staff"] == 4
    assert three == one


def test_presence_turned_off_is_sent_only_to_staff(app, people):  # noqa: F811
    assert "presence" in connect(people["alice"])
    assert "presence" in connect(people["visitor"])
    api(people["staff"], "update_config", {"key": "show_presence", "value": "false"})
    assert "presence" not in connect(people["alice"])
    assert "presence" not in connect(people["visitor"])
    assert connect(people["staff"])["presence"]["staff"] == 1


def test_a_course_with_no_settings_saved_yet_shows_presence(app, people):  # noqa: F811
    """Settings are saved when someone loads the course's page; a poll can come first."""
    with app.app_context():
        ConfigEntry.query.delete()
        db.session.commit()
    assert "presence" in connect(people["alice"])
    assert "presence" in connect(people["visitor"])

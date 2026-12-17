"""How many tickets one request can name, and which a student's request locks."""

from unittest.mock import patch

import pytest
from flask_login import login_user
from sqlalchemy import text
from sqlalchemy.orm import Query

from oh_queue import views
from oh_queue.models import Group, Ticket, TicketStatus, User, db
from oh_queue.offering import load_offering
from tests.conftest import COURSE
from tests.test_ticket_permissions import api, group_ticket, people, refused, solo_ticket, status_of  # noqa: F401


def post(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload)


@pytest.mark.parametrize("name, payload", [
    ("delete", lambda ids: ids),
    ("resolve", lambda ids: {"ticket_ids": ids}),
    ("rerequest", lambda ids: {"ticket_ids": ids}),
    ("cancel_rerequest", lambda ids: {"ticket_ids": ids}),
])
def test_a_student_can_name_at_most_100_tickets(app, people, name, payload):  # noqa: F811
    ticket, _ = solo_ticket(app, people)
    many = [ticket] + list(range(10_000, 10_000 + views.MAX_STUDENT_TICKET_IDS))
    response = post(people["alice"], name, payload(many))
    assert response.status_code == 400
    assert b"at most 100 ids" in response.data
    assert status_of(app, ticket) == TicketStatus.pending
    # As many as the limit is an ordinary request.
    assert post(people["alice"], name, payload(many[:views.MAX_STUDENT_TICKET_IDS])).status_code == 200


def test_a_signed_out_visitor_gets_the_students_limit(app, people):  # noqa: F811
    many = list(range(1, views.MAX_STUDENT_TICKET_IDS + 2))
    assert post(people["visitor"], "delete", many).status_code == 400


def test_staff_can_name_the_whole_queue_but_not_more(app, people):  # noqa: F811
    ticket, _ = solo_ticket(app, people)
    queue = [ticket] + list(range(10_000, 10_000 + views.MAX_STUDENT_TICKET_IDS))
    assert post(people["staff"], "delete", queue).status_code == 200
    assert status_of(app, ticket) == TicketStatus.deleted
    too_many = list(range(1, views.MAX_STAFF_TICKET_IDS + 2))
    response = post(people["staff"], "unassign", too_many)
    assert response.status_code == 400
    assert b"at most 5000 ids" in response.data


def test_the_staff_limit_fits_in_one_postgres_query():
    # pg8000 sends at most 32,767 parameters; the course is one more.
    assert views.MAX_STAFF_TICKET_IDS < 32_767 - 1


def locks_taken(client, name, payload):
    """How many times the request locked tickets, and its answer."""
    real = Query.with_for_update
    calls = []

    def with_for_update(query, *args, **kwargs):
        calls.append(query)
        return real(query, *args, **kwargs)

    with patch.object(Query, "with_for_update", with_for_update):
        response = api(client, name, payload)
    return len(calls), response


@pytest.mark.parametrize("make_ticket", [solo_ticket, group_ticket], ids=["own", "group"])
def test_a_student_naming_someone_elses_ticket_locks_nothing(app, people, make_ticket):  # noqa: F811
    ticket, roles = make_ticket(app, people)
    mine = api(people["dave"], "create", {**people["ids"], "question": "3"})["redirect"]
    mine = int(mine.strip("/").split("/")[-1])
    locks, response = locks_taken(people["dave"], "delete", [mine, ticket])
    assert refused(response)
    assert locks == 0
    assert status_of(app, ticket) == status_of(app, mine) == TicketStatus.pending


@pytest.mark.parametrize("make_ticket", [solo_ticket, group_ticket], ids=["own", "group"])
def test_a_students_own_tickets_are_still_locked(app, people, make_ticket):  # noqa: F811
    ticket, roles = make_ticket(app, people)
    for student in (roles["owner"], roles["group_member"]) if make_ticket is group_ticket else (roles["owner"],):
        locks, response = locks_taken(people[student], "update_ticket", {"id": ticket, "description": "changed"})
        assert not refused(response)
        assert locks == 1
    locks, response = locks_taken(people[roles["owner"]], "delete", [ticket])
    assert not refused(response)
    assert locks == 1
    assert status_of(app, ticket) == TicketStatus.deleted


def test_a_student_who_left_the_group_cant_edit_its_ticket_or_lock_it(app, people):  # noqa: F811
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    api(people["carol"], "leave_group", group_id)
    locks, response = locks_taken(people["carol"], "update_ticket", {"id": ticket, "description": "changed"})
    assert refused(response)
    assert locks == 0
    with app.app_context():
        assert db.session.get(Ticket, ticket).description != "changed"


def test_membership_is_read_after_the_lock_not_before(app, people):  # noqa: F811
    """A member who left while their request waited for the lock is refused:
    the check before the lock leaves no group members for the endpoint to reuse."""
    ticket, _ = group_ticket(app, people)
    with app.test_request_context(f"{COURSE}/"):
        load_offering("101")
        login_user(User.query.filter_by(email="carol@example.edu").one())
        # What the request had read of the group before the lock.
        assert views.owns_ticket(db.session.get(Ticket, ticket))
        # Carol leaves meanwhile, in another request.
        db.session.execute(text(
            "UPDATE group_attendance SET group_attendance_status = 'gone' WHERE user_id = "
            "(SELECT id FROM users WHERE email = 'carol@example.edu')"))
        with pytest.raises(views.TicketsRefused):
            views.get_tickets([ticket])


@pytest.mark.parametrize("make_ticket", [solo_ticket, group_ticket], ids=["own", "group"])
@pytest.mark.parametrize("role", ["owner", "group_member", "other"])
def test_the_sql_ownership_check_agrees_with_owns_ticket(app, people, make_ticket, role):  # noqa: F811
    ticket, roles = make_ticket(app, people)
    email = f"{roles[role]}@example.edu"
    with app.test_request_context(f"{COURSE}/"):
        load_offering("101")
        login_user(User.query.filter_by(email=email).one())
        owned = Ticket.query.filter(Ticket.id == ticket, views.owned_by_current_user()).count() == 1
        assert owned == views.owns_ticket(db.session.get(Ticket, ticket))

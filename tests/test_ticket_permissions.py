"""Who may change a ticket: staff and the ticket's owner, which for a group's
ticket is everyone in the group. Asking for help again is only the owner's."""

import pytest

from oh_queue.models import Assignment, ChatMessage, Group, Location, Ticket, TicketStatus, db
from tests.conftest import COURSE, log_in

ROLES = ["staff", "owner", "group_member", "other", "visitor"]
# Who each action lets through, for a student's own ticket and a group's.
ALLOWED = {
    "delete": {"staff", "owner", "group_member"},
    "resolve": {"staff", "owner", "group_member"},
    "chat": {"staff", "owner", "group_member"},
    "update": {"staff", "owner", "group_member"},
    "rerequest": {"owner", "group_member"},
    "cancel_rerequest": {"owner", "group_member"},
}


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def refused(response):
    return bool(response) and "permission" in str(response.get("messages", ""))


@pytest.fixture()
def people(app):
    clients = {name: app.test_client() for name in ("staff", "alice", "bob", "carol", "dave", "visitor")}
    log_in(clients["staff"], "ta@example.edu", "TA Person", is_staff=True)
    for name in ("alice", "bob", "carol", "dave"):
        log_in(clients[name], f"{name}@example.edu", f"{name.title()} Student", is_staff=False)
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        location = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        db.session.add_all([assignment, location])
        db.session.commit()
        clients["ids"] = {"assignment_id": assignment.id, "location_id": location.id}
    api(clients["staff"], "update_config", {"key": "party_enabled", "value": "true"})
    api(clients["staff"], "update_config", {"key": "juggling_delay", "value": "0"})
    return clients


def solo_ticket(app, people):
    """Alice's ticket; "group_member" is nobody's, so Carol stands in as just another student."""
    redirect = api(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket = int(redirect.strip("/").split("/")[-1])
    return ticket, {"staff": "staff", "owner": "alice", "group_member": "carol", "other": "dave", "visitor": "visitor"}


def group_ticket(app, people):
    """Bob's group's ticket, which Carol joined the group for."""
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    api(people["carol"], "join_group", group_id)
    api(people["bob"], "create_group_ticket", {"id": group_id})
    with app.app_context():
        ticket = db.session.get(Group, group_id).ticket_id
    return ticket, {"staff": "staff", "owner": "bob", "group_member": "carol", "other": "dave", "visitor": "visitor"}


def set_status(app, ticket, status):
    with app.app_context():
        db.session.get(Ticket, ticket).status = status
        db.session.commit()


def status_of(app, ticket):
    with app.app_context():
        return db.session.get(Ticket, ticket).status


def act(app, people, action, client, ticket):
    """Do ``action`` as ``client``; return whether it changed the ticket."""
    if action == "delete":
        before = TicketStatus.pending
        set_status(app, ticket, before)
        response = api(client, "delete", [ticket])
    elif action == "resolve":
        before = TicketStatus.assigned
        set_status(app, ticket, before)
        response = api(client, "resolve", {"ticket_ids": [ticket]})
    elif action == "rerequest":
        api(people["staff"], "assign", [ticket])
        api(people["staff"], "juggle", {"ticket_ids": [ticket]})
        before = TicketStatus.juggled
        response = api(client, "rerequest", {"ticket_ids": [ticket]})
    elif action == "cancel_rerequest":
        before = TicketStatus.rerequested
        set_status(app, ticket, before)
        response = api(client, "cancel_rerequest", {"ticket_ids": [ticket]})
    elif action == "chat":
        response = api(client, "send_chat_message", {"mode": "ticket", "id": ticket, "content": "hi"})
        with app.app_context():
            sent = ChatMessage.query.filter_by(ticket_id=ticket).count() > 0
        assert refused(response) != sent
        return sent
    elif action == "update":
        response = api(client, "update_ticket", {"id": ticket, "description": "changed"})
        with app.app_context():
            changed = db.session.get(Ticket, ticket).description == "changed"
        assert refused(response) != changed
        return changed
    changed = status_of(app, ticket) != before
    assert refused(response) != changed
    return changed


@pytest.mark.parametrize("make_ticket", [solo_ticket, group_ticket], ids=["own", "group"])
@pytest.mark.parametrize("action", ALLOWED)
@pytest.mark.parametrize("role", ROLES)
def test_who_may_change_a_ticket(app, people, make_ticket, action, role):
    ticket, cast = make_ticket(app, people)
    allowed = role in ALLOWED[action]
    if make_ticket is solo_ticket and role == "group_member":
        allowed = False  # Alice's ticket has no group, so Carol is just another student.
    assert act(app, people, action, people[cast[role]], ticket) == allowed


def test_leaving_the_group_gives_up_its_ticket(app, people):
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    api(people["carol"], "leave_group", group_id)
    assert refused(api(people["carol"], "delete", [ticket]))
    assert status_of(app, ticket) == TicketStatus.pending


def test_the_creator_leaving_takes_the_ticket_off_the_queue(app, people):
    # owns_ticket leaves the creator out once they've left, so this is what
    # keeps them from being locked out of a ticket still on the queue.
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    api(people["bob"], "leave_group", group_id)
    assert status_of(app, ticket) == TicketStatus.deleted


def helper_of(app, ticket):
    with app.app_context():
        t = db.session.get(Ticket, ticket)
        return t.helper.email if t.helper else None


STAFF_ACTIONS = {
    "assign": lambda ticket: [ticket],
    "return_to": lambda ticket: [ticket],
    "juggle": lambda ticket: {"ticket_ids": [ticket]},
}


@pytest.mark.parametrize("action", STAFF_ACTIONS)
@pytest.mark.parametrize("status", [TicketStatus.resolved, TicketStatus.deleted])
def test_staff_actions_leave_a_closed_ticket_closed(app, people, action, status):
    """As from a page that hadn't caught up with another TA resolving it, or
    the student deleting it."""
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, status)
    response = api(people["staff"], action, STAFF_ACTIONS[action](ticket))
    assert response["messages"][0]["text"] == "This ticket has already been resolved or deleted."
    assert status_of(app, ticket) == status


def test_help_all_with_a_closed_ticket_among_them_changes_none(app, people):
    closed, _ = solo_ticket(app, people)
    set_status(app, closed, TicketStatus.resolved)
    redirect = api(people["dave"], "create", {**people["ids"], "question": "3"})["redirect"]
    pending = int(redirect.strip("/").split("/")[-1])
    response = api(people["staff"], "assign", [pending, closed])
    assert response["messages"][0]["text"] == (
        "One of these tickets has already been resolved or deleted, so none were changed.")
    assert (status_of(app, pending), status_of(app, closed)) == (TicketStatus.pending, TicketStatus.resolved)


def test_revive_still_brings_a_closed_ticket_back(app, people):
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, TicketStatus.resolved)
    api(people["staff"], "unassign", [ticket])
    assert status_of(app, ticket) == TicketStatus.pending


@pytest.mark.parametrize("status", [TicketStatus.juggled, TicketStatus.rerequested])
def test_continue_helping_a_held_ticket(app, people, status):
    ticket, _ = solo_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    set_status(app, ticket, status)
    api(people["staff"], "return_to", [ticket])
    assert status_of(app, ticket) == TicketStatus.assigned
    # Twice, as from a double click, is fine.
    assert "messages" not in (api(people["staff"], "return_to", [ticket]) or {})
    assert status_of(app, ticket) == TicketStatus.assigned


@pytest.fixture()
def other_ta(app):
    client = app.test_client()
    log_in(client, "ta2@example.edu", "Other TA", is_staff=True)
    return client


def held_ticket(app, people):
    """Alice's ticket, which the TA helped and then put on hold."""
    ticket, _ = solo_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    return ticket


def test_continue_helping_doesnt_take_a_ticket_another_ta_has_taken(app, people, other_ta):
    ticket = held_ticket(app, people)
    # The other TA takes it over (asked first, on the page) and helps.
    api(other_ta, "release_holds", {"ticket_ids": [ticket], "to_me": True})
    api(other_ta, "return_to", [ticket])
    response = api(people["staff"], "return_to", [ticket])
    assert response["messages"][0]["text"] == "This ticket has already been assigned to another staff member."
    assert helper_of(app, ticket) == "ta2@example.edu"


def test_continue_helping_is_only_for_your_own_hold(app, people, other_ta):
    """Another TA takes a hold over with Take over, which asks first."""
    ticket = held_ticket(app, people)
    response = api(other_ta, "return_to", [ticket])
    assert response["messages"][0]["text"] == "This ticket isn't on hold for you anymore."
    assert (status_of(app, ticket), helper_of(app, ticket)) == (TicketStatus.juggled, "ta@example.edu")


def test_continue_helping_a_ticket_put_back_on_the_queue_is_refused(app, people):
    ticket = held_ticket(app, people)
    api(people["staff"], "unassign", [ticket])
    response = api(people["staff"], "return_to", [ticket])
    assert response["messages"][0]["text"] == "This ticket isn't on hold for you anymore."
    assert status_of(app, ticket) == TicketStatus.pending


def test_come_back_later_is_only_for_the_ticket_youre_helping(app, people, other_ta):
    ticket, _ = solo_ticket(app, people)
    # Not one nobody is helping...
    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    assert response["messages"][0]["text"] == "This ticket isn't assigned to you anymore."
    assert status_of(app, ticket) == TicketStatus.pending
    # ...or one another TA has taken.
    api(other_ta, "assign", [ticket])
    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    assert response["messages"][0]["text"] == "This ticket has already been assigned to another staff member."
    assert (status_of(app, ticket), helper_of(app, ticket)) == (TicketStatus.assigned, "ta2@example.edu")


def test_help_all_with_a_ticket_another_ta_has_taken_changes_none(app, people, other_ta):
    first, _ = solo_ticket(app, people)
    redirect = api(people["dave"], "create", {**people["ids"], "question": "3"})["redirect"]
    taken = int(redirect.strip("/").split("/")[-1])
    api(other_ta, "assign", [taken])
    response = api(people["staff"], "assign", [first, taken])
    assert response["messages"][0]["text"] == (
        "One of these tickets has already been assigned to another staff member, so none were changed.")
    assert (status_of(app, first), helper_of(app, taken)) == (TicketStatus.pending, "ta2@example.edu")


def test_another_groups_members_cant_change_a_ticket(app, people):
    solo, _ = solo_ticket(app, people)
    grouped, _ = group_ticket(app, people)
    api(people["dave"], "create_group", {**people["ids"], "question": "4"})
    for ticket in (solo, grouped):
        assert refused(api(people["dave"], "delete", [ticket]))
        assert refused(api(people["dave"], "resolve", {"ticket_ids": [ticket]}))
        assert refused(api(people["dave"], "send_chat_message", {"mode": "ticket", "id": ticket, "content": "hi"}))
        assert status_of(app, ticket) == TicketStatus.pending


@pytest.mark.parametrize("action", ["delete", "resolve"])
@pytest.mark.parametrize("status", [TicketStatus.resolved, TicketStatus.deleted])
def test_students_leave_a_closed_ticket_as_it_is(app, people, action, status):
    # A second click, or a TA closing it first: not an error, and not a change.
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, status)
    payload = [ticket] if action == "delete" else {"ticket_ids": [ticket]}
    assert not refused(api(people["alice"], action, payload))
    assert status_of(app, ticket) == status
    # Someone else's closed ticket is still refused.
    assert refused(api(people["dave"], action, payload))


def test_both_group_members_deleting_the_ticket_is_not_an_error(app, people):
    ticket, _ = group_ticket(app, people)
    assert not refused(api(people["bob"], "delete", [ticket]))
    assert not refused(api(people["carol"], "delete", [ticket]))
    assert status_of(app, ticket) == TicketStatus.deleted


def test_staff_can_still_delete_a_resolved_ticket(app, people):
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, TicketStatus.resolved)
    api(people["staff"], "delete", [ticket])
    assert status_of(app, ticket) == TicketStatus.deleted


def test_resolving_sends_a_student_home_not_to_the_next_ticket(app, people):
    ticket, _ = solo_ticket(app, people)
    api(people["dave"], "create", {**people["ids"], "question": "3"})
    response = api(people["alice"], "resolve", {"ticket_ids": [ticket]})
    assert "/tickets/" not in response["redirect"]


def test_one_refused_ticket_changes_none_of_them(app, people):
    mine, _ = solo_ticket(app, people)
    redirect = api(people["dave"], "create", {**people["ids"], "question": "3"})["redirect"]
    theirs = int(redirect.strip("/").split("/")[-1])
    assert refused(api(people["alice"], "delete", [mine, theirs]))
    assert status_of(app, mine) == status_of(app, theirs) == TicketStatus.pending


def test_rerequesting_takes_a_juggled_ticket_past_its_wait(app, people):
    ticket, _ = solo_ticket(app, people)
    assert refused(api(people["alice"], "rerequest", {"ticket_ids": [ticket]}))
    api(people["staff"], "update_config", {"key": "juggling_delay", "value": "60"})
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    assert refused(api(people["alice"], "rerequest", {"ticket_ids": [ticket]}))
    assert status_of(app, ticket) == TicketStatus.juggled


@pytest.mark.parametrize("status", [TicketStatus.pending, TicketStatus.assigned, TicketStatus.juggled,
                                    TicketStatus.resolved, TicketStatus.deleted])
def test_only_a_rerequested_ticket_can_be_cancelled(app, people, status):
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, status)
    assert refused(api(people["alice"], "cancel_rerequest", {"ticket_ids": [ticket]}))
    assert status_of(app, ticket) == status


@pytest.mark.parametrize("mode", ["ticket", "group"])
def test_chatting_on_something_missing_is_refused_not_an_error(people, mode):
    response = api(people["alice"], "send_chat_message", {"mode": mode, "id": 999, "content": "hi"})
    assert refused(response)


@pytest.mark.parametrize("payload", [{"mode": "ticket", "content": "hi"}, {"mode": "ticket", "id": 1}])
def test_a_chat_message_missing_its_ticket_or_text_is_an_error_message(people, payload):
    response = api(people["alice"], "send_chat_message", payload)
    assert response["messages"][0]["category"] == "danger"


def test_a_resolved_ticket_names_who_resolved_it_not_just_its_helper(app, people):
    from flask import g

    from oh_queue.models import Offering
    from oh_queue.views import public_ticket_json

    def public_resolver():
        with app.test_request_context():
            g.offering = Offering.query.filter_by(key="cs61a").one()
            return public_ticket_json(db.session.get(Ticket, ticket))["resolver"]

    ticket, _ = solo_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    api(people["alice"], "resolve", {"ticket_ids": [ticket]})

    loaded = api(people["staff"], "load_ticket", ticket)
    assert loaded["helper"]["name"] == "TA Person"
    assert loaded["resolver"]["name"] == "Alice Student"
    # Someone who can't see the ticket isn't told which student closed it.
    assert public_resolver() is None

    # Resolved again by staff, the last resolve is the one that counts.
    api(people["staff"], "resolve", {"ticket_ids": [ticket]})
    assert api(people["staff"], "load_ticket", ticket)["resolver"]["name"] == "TA Person"
    assert public_resolver()["name"] == "TA Person"


def test_an_open_ticket_has_no_resolver(app, people):
    ticket, _ = solo_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    assert api(people["staff"], "load_ticket", ticket)["resolver"] is None


def test_the_last_resolve_counts_even_if_its_time_is_earlier(app, people):
    """An event's time is when its transaction began, so a resolve saved
    after another can carry an earlier time."""
    import datetime

    from oh_queue.models import TicketEvent, TicketEventType

    ticket, _ = solo_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    api(people["alice"], "resolve", {"ticket_ids": [ticket]})
    api(people["staff"], "resolve", {"ticket_ids": [ticket]})
    with app.app_context():
        events = TicketEvent.query.filter_by(ticket_id=ticket, event_type=TicketEventType.resolve).order_by(
            TicketEvent.id).all()
        events[-1].time = events[0].time - datetime.timedelta(seconds=5)
        db.session.commit()
    assert api(people["staff"], "load_ticket", ticket)["resolver"]["name"] == "TA Person"


def test_a_users_tickets_find_their_resolvers_in_one_query(app, people):
    from sqlalchemy import event

    tickets = []
    for resolver in ("alice", "staff", "alice"):
        ticket, _ = solo_ticket(app, people)
        api(people["staff"], "assign", [ticket])
        api(people[resolver], "resolve", {"ticket_ids": [ticket]})
        tickets.append(ticket)
    with app.app_context():
        alice = db.session.get(Ticket, tickets[0]).user_id

    statements = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        result = api(people["staff"], "get_user", alice)
    finally:
        event.remove(engine, "before_cursor_execute", record)

    resolvers = {t["id"]: t["resolver"]["name"] for t in result["tickets"]}
    assert resolvers == {tickets[0]: "Alice Student", tickets[1]: "TA Person", tickets[2]: "Alice Student"}
    assert sum("ticket_event" in statement for statement in statements) == 1

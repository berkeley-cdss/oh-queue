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


# Who gets a resolved ticket from load_ticket, which the ticket page asks for
# when it's off the queue, as one opened from a ticket history is.
LOADS_RESOLVED = {"staff", "owner", "group_member"}


@pytest.mark.parametrize("make_ticket", [solo_ticket, group_ticket], ids=["own", "group"])
@pytest.mark.parametrize("role", ROLES)
def test_who_may_load_a_resolved_ticket(app, people, make_ticket, role):
    ticket, cast = make_ticket(app, people)
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "resolve", {"ticket_ids": [ticket]})
    loaded = api(people[cast[role]], "load_ticket", ticket)
    allowed = role in LOADS_RESOLVED
    if make_ticket is solo_ticket and role == "group_member":
        allowed = False  # Carol is just another student here.
    if allowed:
        assert loaded["id"] == ticket
        assert loaded["user"]["email"] == f"{cast['owner']}@example.edu"
    elif role == "visitor":
        assert refused(loaded)
    else:
        # As for a ticket that doesn't exist, so it says nothing of whose it is.
        assert loaded is None
        assert api(people[cast[role]], "load_ticket", 10**6) is None


def test_a_groups_creator_still_loads_its_resolved_ticket_once_the_group_is_gone(app, people):
    """What a ticket history links to: Bob's, though he's no longer in its
    group. Carol, who wasn't its creator, sees it only while she's a member."""
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "resolve", {"ticket_ids": [ticket]})
    api(people["bob"], "leave_group", group_id)
    api(people["carol"], "leave_group", group_id)
    assert status_of(app, ticket) == TicketStatus.resolved
    assert api(people["bob"], "load_ticket", ticket)["id"] == ticket
    assert api(people["carol"], "load_ticket", ticket) is None


def test_a_ticket_is_looked_up_by_a_numeric_id(app, people):
    """The page sends the id from its URL; Postgres refuses it as text."""
    from tests.conftest import parameters_sent

    ticket, _ = solo_ticket(app, people)
    with parameters_sent(app, "ticket") as sent:
        api(people["alice"], "load_ticket", str(ticket))
    assert ticket in sent and str(ticket) not in sent


def tickets_of(app, email):
    from oh_queue.models import User

    with app.app_context():
        user = User.query.filter_by(email=email).one()
        return sorted(t.id for t in Ticket.query.filter_by(user_id=user.id))


@pytest.mark.parametrize("status", [TicketStatus.assigned, TicketStatus.juggled, TicketStatus.rerequested])
def test_a_student_with_a_ticket_on_hold_cant_make_another(app, people, status):
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, status)
    response = api(people["alice"], "create", {**people["ids"], "question": "5", "description": ""})
    assert response["messages"][0]["text"] == "You are already on the queue"
    assert response["redirect"] == f"/tickets/{ticket}/"
    # Nor one for a group.
    api(people["alice"], "create_group", {**people["ids"], "question": "5"})
    with app.app_context():
        group_id = Group.query.one().id
    response = api(people["alice"], "create_group_ticket", {"id": group_id})
    assert response["messages"][0]["text"] == "You are already on the queue"
    assert response["redirect"] == f"/tickets/{ticket}/"
    assert tickets_of(app, "alice@example.edu") == [ticket]


@pytest.mark.parametrize("status", [TicketStatus.pending, TicketStatus.juggled])
def test_asking_for_a_group_that_has_a_ticket_goes_to_it(app, people, status):
    ticket, _ = group_ticket(app, people)
    set_status(app, ticket, status)
    with app.app_context():
        group_id = Group.query.one().id
    response = api(people["carol"], "create_group_ticket", {"id": group_id})
    assert response["messages"][0]["text"] == "You are already on the queue"
    assert response["redirect"] == f"/tickets/{ticket}/"


@pytest.mark.parametrize("status", [TicketStatus.pending, TicketStatus.juggled])
def test_a_group_member_cant_also_make_a_ticket_of_their_own(app, people, status):
    """The group's ticket is Carol's too, though Bob made it."""
    ticket, _ = group_ticket(app, people)
    set_status(app, ticket, status)
    response = api(people["carol"], "create", {**people["ids"], "question": "5", "description": ""})
    assert response["messages"][0]["text"] == "You are already on the queue"
    assert response["redirect"] == f"/tickets/{ticket}/"
    assert tickets_of(app, "carol@example.edu") == []


def test_a_student_who_left_the_group_can_ask_on_their_own(app, people):
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    api(people["carol"], "leave_group", group_id)
    assert status_of(app, ticket) == TicketStatus.pending  # Bob's group still has it.
    response = api(people["carol"], "create", {**people["ids"], "question": "5", "description": ""})
    assert "messages" not in response
    assert len(tickets_of(app, "carol@example.edu")) == 1


def test_a_group_member_can_ask_once_the_groups_ticket_is_resolved(app, people):
    ticket, _ = group_ticket(app, people)
    set_status(app, ticket, TicketStatus.resolved)
    response = api(people["carol"], "create", {**people["ids"], "question": "5", "description": ""})
    assert "messages" not in response
    assert len(tickets_of(app, "carol@example.edu")) == 1


@pytest.mark.parametrize("status", [TicketStatus.resolved, TicketStatus.deleted])
def test_a_student_whose_ticket_is_closed_can_ask_again(app, people, status):
    ticket, _ = solo_ticket(app, people)
    set_status(app, ticket, status)
    response = api(people["alice"], "create", {**people["ids"], "question": "5", "description": ""})
    assert "messages" not in response
    assert len(tickets_of(app, "alice@example.edu")) == 2


def test_a_student_already_holding_two_tickets_is_pointed_to_the_oldest(app, people):
    """Students the old check let make a second ticket get a warning, not an error."""
    import datetime

    newer, _ = solo_ticket(app, people)
    set_status(app, newer, TicketStatus.juggled)
    with app.app_context():
        held = db.session.get(Ticket, newer)
        # Made earlier, though added later, so neither the id nor the order
        # rows come back in picks it.
        older = Ticket(user_id=held.user_id, status=TicketStatus.pending, question="6", description="",
                       assignment_id=held.assignment_id, location_id=held.location_id, course=held.course,
                       created=held.created - datetime.timedelta(minutes=5))
        db.session.add(older)
        db.session.commit()
        older = older.id
    response = api(people["alice"], "create", {**people["ids"], "question": "7", "description": ""})
    assert response["messages"][0]["text"] == "You are already on the queue"
    assert response["redirect"] == f"/tickets/{older}/"


def close_group(app, people, how):
    with app.app_context():
        group_id = Group.query.one().id
    if how == "creator_leaves":
        api(people["bob"], "leave_group", group_id)
    elif how == "last_member_leaves":
        # The creator first, so the last member leaving is what closes it.
        api(people["bob"], "leave_group", group_id)
        api(people["carol"], "leave_group", group_id)
    else:
        api(people["staff"], "delete_group", group_id)


@pytest.mark.parametrize("how", ["creator_leaves", "last_member_leaves", "staff_closes"])
@pytest.mark.parametrize("status, after", [
    (TicketStatus.resolved, TicketStatus.resolved),
    (TicketStatus.deleted, TicketStatus.deleted),
    (TicketStatus.juggled, TicketStatus.deleted),
])
def test_closing_a_group_only_takes_a_ticket_still_on_the_queue_off_it(app, people, how, status, after):
    """A group's resolved ticket is its record of being helped: the group
    closing, or its creator leaving, doesn't turn it into a deleted one."""
    from oh_queue.models import TicketEvent, TicketEventType, active_statuses

    ticket, _ = group_ticket(app, people)
    set_status(app, ticket, status)
    close_group(app, people, how)
    assert status_of(app, ticket) == after
    with app.app_context():
        deletes = TicketEvent.query.filter_by(ticket_id=ticket, event_type=TicketEventType.delete).count()
    # One delete for a ticket this took off the queue; none for one already closed.
    assert deletes == (1 if status in active_statuses else 0)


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


@pytest.mark.parametrize("sender", ["alice", "staff"])
@pytest.mark.parametrize("status", [TicketStatus.resolved, TicketStatus.deleted])
def test_a_closed_tickets_chat_takes_no_new_messages(app, people, sender, status):
    ticket, _ = solo_ticket(app, people)
    api(people["alice"], "send_chat_message", {"mode": "ticket", "id": ticket, "content": "before"})
    set_status(app, ticket, status)
    response = api(people[sender], "send_chat_message", {"mode": "ticket", "id": ticket, "content": "after"})
    assert "closed" in str(response["messages"])
    with app.app_context():
        assert [m.body for m in ChatMessage.query.filter_by(ticket_id=ticket)] == ["before"]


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


def ticket_of(people, student):
    """A ticket of the student's own: each student can have only one."""
    redirect = api(people[student], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    return int(redirect.strip("/").split("/")[-1])


def test_help_all_refused_partway_assigns_none_of_the_tickets(app, people):
    """Help all checks every ticket before taking any, so one already taken by
    another TA leaves the others on the queue."""
    first, second = ticket_of(people, "alice"), ticket_of(people, "dave")
    other_ta = app.test_client()
    log_in(other_ta, "ta2@example.edu", "Other TA", is_staff=True)
    api(other_ta, "assign", [second])

    response = api(people["staff"], "assign", [first, second])

    assert "already been assigned" in str(response["messages"])
    assert status_of(app, first) == TicketStatus.pending
    with app.app_context():
        assert db.session.get(Ticket, second).helper.name == "Other TA"


def test_help_all_commits_once_and_sends_each_ticket_with_its_helper(app, people):
    """One transaction, so the tickets stay locked until all are taken; the
    events still show each ticket as the database has it."""
    from sqlalchemy import event

    alone = ticket_of(people, "bob")
    tickets = [ticket_of(people, student) for student in ("alice", "carol", "dave")]
    commits = []

    def record(conn):
        commits.append(conn)

    def help_all(ticket_ids):
        commits.clear()
        body = people["staff"].post(f"{COURSE}/api/assign", json=ticket_ids).get_json()
        return body, len(commits)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "commit", record)
    try:
        _, commits_for_one = help_all([alone])
        api(people["staff"], "resolve", {"ticket_ids": [alone]})
        body, commits_for_three = help_all(tickets)
    finally:
        event.remove(engine, "commit", record)
    # The request's own bookkeeping may commit too, but no more for more tickets.
    assert commits_for_three == commits_for_one
    sent = [payload["ticket"] for kind, payload in body["updates"] if kind == "event"]
    assert [ticket["id"] for ticket in sent] == tickets
    assert all(ticket["helper"]["name"] == "TA Person" for ticket in sent)
    assert all(status_of(app, ticket) == TicketStatus.assigned for ticket in tickets)


@pytest.mark.parametrize("action", ["assign", "resolve"])
def test_bulk_actions_read_as_much_for_many_tickets_as_for_one(app, people, action):
    """The tickets stay locked until the action commits, so it reloads and
    sends them all in one pass rather than reading again for each. Only the
    reads while they're locked: what's next after resolving depends on the queue."""
    from sqlalchemy import event

    alone = ticket_of(people, "bob")
    tickets = [ticket_of(people, student) for student in ("alice", "carol", "dave")]
    if action == "resolve":
        api(people["staff"], "assign", [alone, *tickets])
    reads = []
    committed = []

    def record(conn, cursor, statement, *args):
        if not committed and statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement)

    def commit(conn):
        committed.append(conn)

    def run(ticket_ids):
        reads.clear()
        committed.clear()
        body = {"ticket_ids": ticket_ids} if action == "resolve" else ticket_ids
        result = people["staff"].post(f"{COURSE}/api/{action}", json=body).get_json()
        return result, len(reads)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", record)
    event.listen(engine, "commit", commit)
    try:
        _, for_one = run([alone])
        if action == "assign":
            api(people["staff"], "resolve", {"ticket_ids": [alone]})
        result, for_three = run(tickets)
    finally:
        event.remove(engine, "before_cursor_execute", record)
        event.remove(engine, "commit", commit)
    assert for_three == for_one
    sent = [payload["ticket"] for kind, payload in result["updates"] if kind == "event"]
    assert [ticket["id"] for ticket in sent] == tickets
    assert all(ticket["helper"]["name"] == "TA Person" for ticket in sent)
    if action == "resolve":
        assert all(ticket["resolver"]["name"] == "TA Person" for ticket in sent)


def test_help_all_wont_reopen_a_closed_ticket(app, people):
    """A page that hasn't caught up may still list a ticket the student deleted."""
    open_ticket, closed = ticket_of(people, "alice"), ticket_of(people, "dave")
    api(people["dave"], "delete", [closed])

    response = api(people["staff"], "assign", [open_ticket, closed])

    assert "already been closed" in str(response["messages"])
    assert status_of(app, open_ticket) == TicketStatus.pending
    assert status_of(app, closed) == TicketStatus.deleted


def test_continue_helping_wont_take_a_ticket_someone_else_took_over(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    other_ta = app.test_client()
    log_in(other_ta, "ta2@example.edu", "Other TA", is_staff=True)
    api(other_ta, "release_holds", {"ticket_ids": [ticket], "to_me": True})

    response = api(people["staff"], "return_to", [ticket])

    assert "no longer yours" in str(response["messages"])
    with app.app_context():
        held = db.session.get(Ticket, ticket)
        assert held.status == TicketStatus.juggled
        assert held.helper.name == "Other TA"


def test_continue_helping_a_ticket_you_put_on_hold(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})

    assert api(people["staff"], "return_to", [ticket]) is None

    with app.app_context():
        helped = db.session.get(Ticket, ticket)
        assert helped.status == TicketStatus.assigned
        assert helped.helper.name == "TA Person"


def test_a_second_juggle_click_changes_nothing_and_reads_no_settings(app, people):
    """A double click finds the ticket already on hold: it's left as it is,
    without looking up how long holds last."""
    from oh_queue.models import ConfigEntry, TicketEvent

    def history(held):
        events = TicketEvent.query.filter_by(ticket_id=held.id).count()
        return held.status, held.hold_time, held.rerequest_threshold, events

    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    with app.app_context():
        held = db.session.get(Ticket, ticket)
        before = history(held)
        ConfigEntry.query.filter_by(key="juggling_delay").delete()
        db.session.commit()

    response = people["staff"].post(f"{COURSE}/api/juggle", json={"ticket_ids": [ticket]})

    assert response.status_code == 200
    with app.app_context():
        assert history(db.session.get(Ticket, ticket)) == before


def test_revive_still_puts_a_closed_ticket_back_on_the_queue(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "resolve", {"ticket_ids": [ticket]})
    api(people["staff"], "unassign", [ticket])
    assert status_of(app, ticket) == TicketStatus.pending


def other_staff(app):
    client = app.test_client()
    log_in(client, "ta2@example.edu", "Other TA", is_staff=True)
    return client


def test_help_wont_take_a_ticket_another_staff_member_has_on_hold(app, people):
    """Taking over someone's hold is Take over, which asks first."""
    ticket = ticket_of(people, "alice")
    other_ta = other_staff(app)
    api(other_ta, "assign", [ticket])
    api(other_ta, "juggle", {"ticket_ids": [ticket]})

    response = api(people["staff"], "assign", [ticket])

    assert "already been assigned" in str(response["messages"])
    with app.app_context():
        held = db.session.get(Ticket, ticket)
        assert held.status == TicketStatus.juggled
        assert held.helper.name == "Other TA"


def test_come_back_later_wont_reopen_a_closed_ticket(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["alice"], "resolve", {"ticket_ids": [ticket]})

    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})

    assert "no longer yours" in str(response["messages"])
    assert status_of(app, ticket) == TicketStatus.resolved


def test_come_back_later_wont_hold_a_ticket_someone_else_took(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    other_staff(app)
    # Another TA took it while this TA's page still showed it as theirs.
    with app.app_context():
        from oh_queue.models import User

        other_ta = User.query.filter_by(email="ta2@example.edu").one()
        db.session.get(Ticket, ticket).helper_id = other_ta.id
        db.session.commit()

    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})

    assert "no longer yours" in str(response["messages"])
    assert status_of(app, ticket) == TicketStatus.assigned


def test_continue_helping_twice_records_it_once(app, people):
    from oh_queue.models import TicketEvent, TicketEventType

    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})

    assert api(people["staff"], "return_to", [ticket]) is None
    assert api(people["staff"], "return_to", [ticket]) is None

    with app.app_context():
        assert TicketEvent.query.filter_by(
            ticket_id=ticket, event_type=TicketEventType.return_to).count() == 1


def test_come_back_later_twice_wont_undo_a_rerequest(app, people):
    """A second Come back later skips the ticket already on hold, and refuses
    once the student has asked for help again."""
    from oh_queue.models import TicketEvent, TicketEventType

    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    with app.app_context():
        assert TicketEvent.query.filter_by(
            ticket_id=ticket, event_type=TicketEventType.juggle).count() == 1

    api(people["alice"], "rerequest", {"ticket_ids": [ticket]})
    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})

    assert "asked for help again" in str(response["messages"])
    assert status_of(app, ticket) == TicketStatus.rerequested


def test_come_back_later_wont_hold_a_ticket_nobody_has(app, people):
    """As when another TA requeued it while this TA's page still showed it."""
    ticket = ticket_of(people, "alice")
    response = api(people["staff"], "juggle", {"ticket_ids": [ticket]})
    assert "no longer yours" in str(response["messages"])
    assert status_of(app, ticket) == TicketStatus.pending


def test_help_twice_records_it_once(app, people):
    from oh_queue.models import TicketEvent, TicketEventType

    ticket = ticket_of(people, "alice")
    assert api(people["staff"], "assign", [ticket]) is None
    assert api(people["staff"], "assign", [ticket]) is None
    with app.app_context():
        assert TicketEvent.query.filter_by(
            ticket_id=ticket, event_type=TicketEventType.assign).count() == 1


def test_a_refused_continue_counts_every_ticket_chosen(app, people):
    """The several-ticket wording, though one was skipped as already back."""
    back, taken = ticket_of(people, "alice"), ticket_of(people, "dave")
    api(people["staff"], "assign", [back, taken])
    api(people["staff"], "juggle", {"ticket_ids": [taken]})
    other_staff(app)
    with app.app_context():
        from oh_queue.models import User

        db.session.get(Ticket, taken).helper_id = User.query.filter_by(email="ta2@example.edu").one().id
        db.session.commit()

    response = api(people["staff"], "return_to", [back, taken])

    assert "None of them were changed" in str(response["messages"])


def staff_id(app, email):
    with app.app_context():
        from oh_queue.models import User

        return User.query.filter_by(email=email).one().id


def test_reassign_takes_a_ticket_from_the_staff_member_helping_it(app, people):
    """Reassign asks first, then takes the ticket, as Help won't."""
    ticket = ticket_of(people, "alice")
    other_ta = other_staff(app)
    api(other_ta, "assign", [ticket])
    other_id = staff_id(app, "ta2@example.edu")

    assert "already been assigned" in str(api(people["staff"], "assign", [ticket])["messages"])
    assert "already been assigned" in str(
        api(people["staff"], "assign", {"ticket_ids": [ticket]})["messages"])
    assert api(people["staff"], "assign", {"ticket_ids": [ticket], "take_over_from": other_id}) is None

    with app.app_context():
        helped = db.session.get(Ticket, ticket)
        assert helped.status == TicketStatus.assigned
        assert helped.helper.name == "TA Person"


def test_reassign_wont_take_a_ticket_that_changed_hands(app, people):
    """The page showed Other TA helping, but a third TA has it now."""
    ticket = ticket_of(people, "alice")
    api(other_staff(app), "assign", [ticket])
    other_id = staff_id(app, "ta2@example.edu")
    third_ta = app.test_client()
    log_in(third_ta, "ta3@example.edu", "Third TA", is_staff=True)
    api(third_ta, "assign", {"ticket_ids": [ticket], "take_over_from": other_id})

    response = api(people["staff"], "assign", {"ticket_ids": [ticket], "take_over_from": other_id})

    assert "changed hands" in str(response["messages"])
    with app.app_context():
        assert db.session.get(Ticket, ticket).helper.name == "Third TA"


def test_reassign_wont_take_a_ticket_put_on_hold(app, people):
    """Taking a hold is Take over, which asks first."""
    ticket = ticket_of(people, "alice")
    other_ta = other_staff(app)
    api(other_ta, "assign", [ticket])
    api(other_ta, "juggle", {"ticket_ids": [ticket]})

    response = api(
        people["staff"], "assign",
        {"ticket_ids": [ticket], "take_over_from": staff_id(app, "ta2@example.edu")})

    assert "gone on hold" in str(response["messages"])
    with app.app_context():
        held = db.session.get(Ticket, ticket)
        assert held.status == TicketStatus.juggled
        assert held.helper.name == "Other TA"


def test_reassign_wont_reopen_a_closed_ticket(app, people):
    ticket = ticket_of(people, "alice")
    api(people["staff"], "assign", [ticket])
    api(people["alice"], "delete", [ticket])
    response = api(
        people["staff"], "assign",
        {"ticket_ids": [ticket], "take_over_from": staff_id(app, "ta@example.edu")})
    assert "already been closed" in str(response["messages"])
    assert status_of(app, ticket) == TicketStatus.deleted


@pytest.fixture()
def lock_log(monkeypatch):
    """What create and create_group_ticket lock, and when they look for a
    ticket already on the queue, in order. SQLite has no row locks, so this
    is what the tests can check of them."""
    from oh_queue import views
    from oh_queue.models import Ticket as TicketModel

    log = []
    lock_rows, for_user = views.lock_rows, TicketModel.for_user.__func__

    def logged_lock(model, row_id):
        log.append(model.__name__)
        lock_rows(model, row_id)

    def logged_for_user(cls, user):
        log.append("for_user")
        return for_user(cls, user)

    monkeypatch.setattr(views, "lock_rows", logged_lock)
    monkeypatch.setattr(TicketModel, "for_user", classmethod(logged_for_user))
    return log


def test_making_a_ticket_locks_the_student_before_checking_theyre_not_on_the_queue(app, people, lock_log):
    """So a double submit can't add two tickets."""
    ticket_of(people, "alice")
    assert lock_log == ["User", "for_user"]


def test_asking_for_a_group_ticket_locks_the_student_then_the_group_first(app, people, lock_log):
    """So two members asking at once can't add two tickets for the group."""
    ticket, _ = group_ticket(app, people)
    assert lock_log[-3:] == ["User", "Group", "for_user"]
    with app.app_context():
        group = Group.query.one()
        assert group.ticket_id == ticket
        assert db.session.get(Ticket, ticket).status == TicketStatus.pending


@pytest.fixture()
def while_waiting_for_the_group(monkeypatch):
    """Run a change, committed on a connection of its own, when
    create_group_ticket locks the group: what another request finishing
    while this one waited on the lock would leave. The group's ticket is
    loaded into the session first, and held, as an earlier read in the
    request might: the session only keeps objects something refers to."""
    from oh_queue import views

    changes, held = [], []
    lock_rows = views.lock_rows

    def lock_after_changes(model, row_id):
        if model is Group:
            held.append(db.session.get(Group, row_id).ticket)
            with db.engine.connect() as connection:
                for change in changes:
                    connection.execute(change)
                connection.commit()
        lock_rows(model, row_id)

    monkeypatch.setattr(views, "lock_rows", lock_after_changes)
    return changes


def test_a_group_closed_while_asking_for_its_ticket_gets_none(app, people, while_waiting_for_the_group):
    from oh_queue.models import GroupStatus

    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    while_waiting_for_the_group.append(
        db.update(Group).where(Group.id == group_id).values(group_status=GroupStatus.resolved))

    response = api(people["bob"], "create_group_ticket", {"id": group_id})

    assert response["messages"][0]["text"] == "That group has closed."
    assert tickets_of(app, "bob@example.edu") == []


def test_a_group_ticket_resolved_while_asking_again_lets_the_group_ask(app, people, while_waiting_for_the_group):
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    while_waiting_for_the_group.append(
        db.update(Ticket).where(Ticket.id == ticket).values(status=TicketStatus.resolved))

    response = api(people["carol"], "create_group_ticket", {"id": group_id})

    assert response is None
    with app.app_context():
        new = db.session.get(Group, group_id).ticket
        assert new.id != ticket and new.status == TicketStatus.pending


def test_the_lock_leaves_rows_that_refer_to_the_locked_one_writable():
    from sqlalchemy.dialects import postgresql

    from oh_queue.models import User

    from oh_queue.views import row_lock

    compiled = str(row_lock(User, 1).compile(dialect=postgresql.dialect()))
    assert compiled.endswith("FOR NO KEY UPDATE")


def members_of(app, group_id):
    with app.app_context():
        return sorted(
            attendance.user.email
            for attendance in db.session.get(Group, group_id).attendees
            if attendance.group_attendance_status.name == "present"
        )


def test_a_student_with_a_ticket_cant_join_a_group_that_has_one(app, people):
    """The group's ticket would be theirs too, so they'd be on the queue twice."""
    group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    own = ticket_of(people, "dave")

    response = api(people["dave"], "join_group", group_id)

    assert "already on the queue" in response["messages"][0]["text"]
    assert response["redirect"] == f"/tickets/{own}/"
    assert "dave@example.edu" not in members_of(app, group_id)


def test_a_student_with_a_ticket_can_join_a_group_without_one(app, people):
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    ticket_of(people, "dave")

    assert api(people["dave"], "join_group", group_id)["redirect"] == f"/groups/{group_id}/"
    assert "dave@example.edu" in members_of(app, group_id)


def test_a_student_whose_ticket_was_resolved_can_join_a_group_that_has_one(app, people):
    group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    set_status(app, ticket_of(people, "dave"), TicketStatus.resolved)

    api(people["dave"], "join_group", group_id)

    assert "dave@example.edu" in members_of(app, group_id)


def test_staff_with_a_ticket_can_still_join_a_group_to_help(app, people):
    group_ticket(app, people)
    with app.app_context():
        group_id = Group.query.one().id
    ticket_of(people, "staff")

    api(people["staff"], "join_group", group_id)

    assert "ta@example.edu" in members_of(app, group_id)


def test_a_group_cant_ask_for_help_while_a_member_has_a_ticket(app, people):
    """Dave joined before the group asked, so its ticket would put him on twice."""
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    own = ticket_of(people, "dave")
    api(people["dave"], "join_group", group_id)

    response = api(people["bob"], "create_group_ticket", {"id": group_id})

    assert response["messages"][0]["text"].startswith("Dave Student is already on the queue")
    with app.app_context():
        assert db.session.get(Group, group_id).ticket is None
        assert Ticket.query.filter(Ticket.id != own).count() == 0


def test_a_group_can_ask_for_help_once_the_member_resolves_theirs(app, people):
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    own = ticket_of(people, "dave")
    api(people["dave"], "join_group", group_id)
    set_status(app, own, TicketStatus.resolved)

    api(people["bob"], "create_group_ticket", {"id": group_id})

    with app.app_context():
        assert db.session.get(Group, group_id).ticket is not None


def test_staff_with_a_ticket_dont_stop_a_group_asking_for_help(app, people):
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    ticket_of(people, "staff")
    api(people["staff"], "join_group", group_id)

    api(people["bob"], "create_group_ticket", {"id": group_id})

    with app.app_context():
        assert db.session.get(Group, group_id).ticket is not None


def group_of(app, email):
    """The ids of the groups the student is in now."""
    from oh_queue.models import GroupAttendance, GroupAttendanceStatus, User

    with app.app_context():
        user = User.query.filter_by(email=email).one()
        return sorted(
            attendance.group_id for attendance in GroupAttendance.query.filter_by(
                user_id=user.id, group_attendance_status=GroupAttendanceStatus.present)
        )


def user_id(app, email):
    return staff_id(app, email)


def new_group(app, people, who):
    api(people[who], "create_group", {**people["ids"], "question": who})
    return group_of(app, f"{who}@example.edu")[0]


@pytest.fixture()
def locked_rows(monkeypatch):
    """The rows each request locks, as (model, id), in order."""
    from oh_queue import views

    log = []
    lock_rows = views.lock_rows

    def logged_lock(model, row_id):
        log.append((model.__name__, row_id))
        lock_rows(model, row_id)

    monkeypatch.setattr(views, "lock_rows", logged_lock)
    return log


def test_joining_a_group_locks_the_student_then_both_groups_in_order(app, people, locked_rows):
    """So two tabs can't each put them in a group, and two students swapping
    groups wait on each other rather than deadlock."""
    first = new_group(app, people, "alice")
    second = new_group(app, people, "bob")
    bob = user_id(app, "bob@example.edu")
    locked_rows.clear()

    api(people["bob"], "join_group", first)

    assert locked_rows == [("User", bob), ("Group", first), ("Group", second)]
    assert group_of(app, "bob@example.edu") == [first]


@pytest.mark.parametrize("action", ["create_group", "leave_group"])
def test_making_or_leaving_a_group_locks_the_student_then_their_group(app, people, locked_rows, action):
    group = new_group(app, people, "alice")
    locked_rows.clear()

    api(people["alice"], action, {**people["ids"], "question": "again"})

    assert locked_rows == [("User", user_id(app, "alice@example.edu")), ("Group", group)]


def test_leaving_for_another_group_doesnt_commit(app, people, monkeypatch):
    """Committing on leaving would let the locks go before they're in the next one."""
    from sqlalchemy import event

    from oh_queue import views

    first = new_group(app, people, "alice")
    new_group(app, people, "bob")
    commits = []
    leave = views.leave_current_groups

    def leave_watching_commits():
        listener = lambda connection: commits.append(connection)  # noqa: E731
        event.listen(db.engine, "commit", listener)
        try:
            leave()
        finally:
            event.remove(db.engine, "commit", listener)

    monkeypatch.setattr(views, "leave_current_groups", leave_watching_commits)
    api(people["bob"], "join_group", first)

    assert commits == []
    assert group_of(app, "bob@example.edu") == [first]


@pytest.mark.parametrize("action", ["create_group", "join_group", "leave_group"])
def test_a_student_left_in_two_groups_can_still_change_groups(app, people, action):
    """As a race from before the locks could leave them. They leave both."""
    from oh_queue.models import GroupAttendance, GroupStatus

    first = new_group(app, people, "alice")
    second = new_group(app, people, "bob")
    other = new_group(app, people, "carol")
    with app.app_context():
        db.session.add(GroupAttendance(
            group_id=second, user_id=user_id(app, "alice@example.edu"), course="cs61a"))
        db.session.commit()

    payload = {"id": other} if action == "join_group" else {**people["ids"], "question": "again"}
    api(people["alice"], action, payload)

    now = group_of(app, "alice@example.edu")
    assert first not in now and second not in now and len(now) == (0 if action == "leave_group" else 1)
    with app.app_context():
        assert db.session.get(Group, first).group_status == GroupStatus.resolved
        assert db.session.get(Group, second).group_status == GroupStatus.active


def test_a_group_closed_while_joining_it_cant_be_joined(app, people, monkeypatch):
    """Its last member left while this waited for the group's lock."""
    from oh_queue import views
    from oh_queue.models import GroupStatus

    group = new_group(app, people, "alice")
    lock_rows = views.lock_rows

    def close_first(model, row_id):
        if model is Group:
            with db.engine.connect() as connection:
                connection.execute(
                    db.update(Group).where(Group.id == group).values(group_status=GroupStatus.resolved))
                connection.commit()
        lock_rows(model, row_id)

    monkeypatch.setattr(views, "lock_rows", close_first)
    response = api(people["bob"], "join_group", group)

    assert response["messages"][0]["text"] == "That group has closed."
    assert group_of(app, "bob@example.edu") == []


@pytest.mark.parametrize("action, payload", [
    ("delete_group", lambda group: group),
    ("update_group", lambda group: {"id": group, "description": "new"}),
])
def test_staff_lock_the_group_before_changing_it_or_its_ticket(app, people, locked_rows, action, payload):
    """Group first, then its ticket, as a member leaving it locks them: the
    other way round, the two would wait on each other forever."""
    ticket, _ = group_ticket(app, people)
    with app.app_context():
        group = Group.query.one().id
    locked_rows.clear()

    api(people["staff"], action, payload(group))

    assert locked_rows == [("Group", group)]


def test_rejoining_your_own_group_keeps_it_and_its_ticket(app, people):
    """As from a second tab, by its only member, who asked for its ticket."""
    from oh_queue.models import GroupStatus

    group = new_group(app, people, "alice")
    api(people["alice"], "create_group_ticket", {"id": group})
    with app.app_context():
        ticket = db.session.get(Group, group).ticket_id

    response = api(people["alice"], "join_group", group)

    assert response["redirect"] == f"/groups/{group}/"
    assert group_of(app, "alice@example.edu") == [group]
    assert members_of(app, group) == ["alice@example.edu"]
    with app.app_context():
        assert db.session.get(Group, group).group_status == GroupStatus.active
        assert db.session.get(Ticket, ticket).status == TicketStatus.pending

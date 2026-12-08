"""Chats are loaded only for the tickets and groups whose chat goes out, so a
poll doesn't read every message on the queue to send most tickets without one."""

import contextlib

from sqlalchemy import event

from oh_queue.models import Group, db
from tests.conftest import COURSE
from tests.test_ticket_permissions import api, people  # noqa: F401 (a fixture)


def connect(client):
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    assert response.status_code == 200
    return {key: value for _, state in response.get_json()["updates"] for key, value in state.items()}


@contextlib.contextmanager
def statements(app):
    """The SQL run inside the block."""
    run = []

    def record(conn, cursor, statement, *args):
        run.append(statement)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield run
    finally:
        event.remove(engine, "before_cursor_execute", record)


def chat_queries(run, kind=None):
    """The queries that read messages, on their own or joined onto something
    else; with kind ("ticket" or "group"), only those reading that kind's chats."""
    queries = [s for s in run if s.lstrip().upper().startswith("SELECT") and "chat_message" in s]
    if kind:
        queries = [s for s in queries if f"chat_message.{kind}_id" in s]
    return queries


def ticket_with_chat(people, student, *texts):  # noqa: F811
    redirect = api(people[student], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket = int(redirect.strip("/").split("/")[-1])
    for text in texts:
        api(people[student], "send_chat_message", {"mode": "ticket", "id": ticket, "content": text})
    return ticket


def bodies(item):
    return [message["body"] for message in item["messages"]]


def test_a_students_poll_reads_no_one_elses_chat(app, people):  # noqa: F811
    alice = ticket_with_chat(people, "alice", "help", "still stuck")
    ticket_with_chat(people, "bob", "hi")
    with statements(app) as run:
        state = connect(people["dave"])
    assert chat_queries(run) == []
    tickets = {ticket["id"]: ticket for ticket in state["tickets"]}
    assert len(tickets) == 2
    assert all(ticket["messages"] == [] for ticket in tickets.values())
    assert tickets[alice]["user"] is None


def test_a_student_still_gets_their_own_chat(app, people):  # noqa: F811
    alice = ticket_with_chat(people, "alice", "help", "still stuck")
    api(people["staff"], "send_chat_message", {"mode": "ticket", "id": alice, "content": "on my way"})
    ticket_with_chat(people, "bob", "hi")
    with statements(app) as run:
        state = connect(people["alice"])
    # One query for her chat, its senders joined on: not one more per sender.
    [chat] = chat_queries(run)
    assert "JOIN users" in chat
    tickets = {ticket["id"]: ticket for ticket in state["tickets"]}
    assert bodies(tickets[alice]) == ["help", "still stuck", "on my way"]
    assert [m["user"]["email"] for m in tickets[alice]["messages"]] == ["alice@example.edu"] * 2 + ["ta@example.edu"]
    assert all(ticket["messages"] == [] for id_, ticket in tickets.items() if id_ != alice)


def test_staff_get_every_chat_in_one_query(app, people):  # noqa: F811
    texts = {student: [f"{student} 1", f"{student} 2"] for student in ("alice", "bob", "carol", "dave")}
    ids = {student: ticket_with_chat(people, student, *texts[student]) for student in texts}
    with statements(app) as run:
        state = connect(people["staff"])
    # One for the tickets' messages, with their senders: not one per ticket or
    # message. Any active groups' chats would take one more, of their own.
    assert len(chat_queries(run, "ticket")) == 1
    tickets = {ticket["id"]: ticket for ticket in state["tickets"]}
    for student, ticket in ids.items():
        assert bodies(tickets[ticket]) == texts[student]
        assert {m["user"]["email"] for m in tickets[ticket]["messages"]} == {f"{student}@example.edu"}


def test_group_chats_go_to_members_and_staff_only(app, people):  # noqa: F811
    api(people["bob"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    api(people["carol"], "join_group", group_id)
    for text in ("anyone?", "me"):
        api(people["bob"], "send_chat_message", {"mode": "group", "id": group_id, "content": text})

    def group_in(state):
        return next(group for group in state["groups"] if group["id"] == group_id)

    with statements(app) as run:
        assert group_in(connect(people["dave"]))["messages"] == []
    assert chat_queries(run) == []
    assert bodies(group_in(connect(people["carol"]))) == ["anyone?", "me"]
    with statements(app) as run:
        assert bodies(group_in(connect(people["staff"]))) == ["anyone?", "me"]
    assert len(chat_queries(run, "group")) == 1


def test_a_users_page_sends_their_tickets_chats(app, people):  # noqa: F811
    alice = ticket_with_chat(people, "alice", "help")
    api(people["staff"], "send_chat_message", {"mode": "ticket", "id": alice, "content": "on my way"})
    with app.app_context():
        from oh_queue.models import Ticket

        user_id = db.session.get(Ticket, alice).user_id
    result = api(people["staff"], "get_user", user_id)
    assert bodies(result["tickets"][0]) == ["help", "on my way"]

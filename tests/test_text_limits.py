"""Text that's too long, or isn't text, gets a warning instead of being saved
(or of a 500 from the database), and request bodies are capped at 1 MB."""

import pytest

from oh_queue.models import Assignment, ChatMessage, ConfigEntry, Group, Location, Ticket, User, db
from oh_queue.views import MAX_CHAT_MESSAGES, MAX_DESCRIPTION_LENGTH, MAX_TEXT_LENGTH
from tests.conftest import COURSE, log_in


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def warning(response):
    return " ".join(m["text"] for m in (response or {}).get("messages", []))


@pytest.fixture()
def people(app):
    staff, alice = app.test_client(), app.test_client()
    log_in(staff, "ta@example.edu", "TA Person", is_staff=True)
    log_in(alice, "alice@example.edu", "Alice Student", is_staff=False)
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        location = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        db.session.add_all([assignment, location])
        db.session.commit()
        ids = {"assignment_id": assignment.id, "location_id": location.id}
    api(staff, "update_config", {"key": "party_enabled", "value": "true"})
    api(staff, "update_config", {"key": "allow_private_party_tickets", "value": "true"})
    return {"staff": staff, "alice": alice, "ids": ids}


def ticket_count(app):
    with app.app_context():
        return Ticket.query.count()


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("question", "q" * (MAX_TEXT_LENGTH + 1), "too long"),
        ("description", "d" * (MAX_DESCRIPTION_LENGTH + 1), "too long"),
        ("question", ["not", "text"], "must be text"),
        ("description", {"not": "text"}, "must be text"),
    ],
)
def test_create_refuses_bad_text(app, people, field, value, message):
    form = {**people["ids"], "question": "1", "description": "bug", field: value}
    assert message in warning(api(people["alice"], "create", form))
    assert ticket_count(app) == 0


def test_create_accepts_text_at_the_limits(app, people):
    form = {**people["ids"], "question": "q" * MAX_TEXT_LENGTH, "description": "d" * MAX_DESCRIPTION_LENGTH}
    assert "redirect" in api(people["alice"], "create", form)
    assert ticket_count(app) == 1


def test_update_ticket_refuses_long_description(app, people):
    redirect = api(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket_id = int(redirect.strip("/").split("/")[-1])
    too_long = "d" * (MAX_DESCRIPTION_LENGTH + 1)

    response = api(people["alice"], "update_ticket", {"id": ticket_id, "description": too_long})
    assert "too long" in warning(response)
    # The warning leaves the student on their ticket.
    assert response["redirect"] == f"/tickets/{ticket_id}/"
    with app.app_context():
        assert db.session.get(Ticket, ticket_id).description == "bug"


def test_groups_refuse_long_text(app, people):
    long_question = "q" * (MAX_TEXT_LENGTH + 1)
    assert "too long" in warning(api(people["alice"], "create_group", {**people["ids"], "question": long_question}))
    with app.app_context():
        assert Group.query.count() == 0

    api(people["alice"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group = Group.query.one()
        group_id, description = group.id, group.description
    long_description = "d" * (MAX_TEXT_LENGTH + 1)
    response = api(people["alice"], "update_group", {"id": group_id, "description": long_description})
    assert "too long" in warning(response)
    assert response["redirect"] == f"/groups/{group_id}/"
    response = api(people["alice"], "update_group", {"id": group_id, "question": long_question})
    assert "too long" in warning(response)
    with app.app_context():
        group = db.session.get(Group, group_id)
        assert (group.description, group.question) == (description, "2")


def test_chat_refuses_long_message(app, people):
    redirect = api(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket_id = int(redirect.strip("/").split("/")[-1])
    message = {"mode": "ticket", "id": ticket_id, "content": "m" * (MAX_TEXT_LENGTH + 1)}
    assert "too long" in warning(api(people["alice"], "send_chat_message", message))
    with app.app_context():
        assert ChatMessage.query.count() == 0


def fill_chat(app, mode, chat_id, count):
    """Add ``count`` of Alice's messages to a ticket's or group's chat."""
    with app.app_context():
        alice = User.query.filter_by(email="alice@example.edu").one()
        db.session.add_all(
            ChatMessage(user=alice, course="cs61a", body="m", **{f"{mode}_id": chat_id}) for _ in range(count)
        )
        db.session.commit()


def chat_count(app, mode, chat_id):
    with app.app_context():
        return ChatMessage.query.filter_by(**{f"{mode}_id": chat_id}).count()


def new_chat(app, people, mode):
    if mode == "ticket":
        redirect = api(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
        return int(redirect.strip("/").split("/")[-1])
    api(people["alice"], "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        return Group.query.one().id


@pytest.mark.parametrize("mode", ["ticket", "group"])
def test_a_full_chat_refuses_students_but_not_staff(app, people, mode):
    chat_id = new_chat(app, people, mode)
    fill_chat(app, mode, chat_id, MAX_CHAT_MESSAGES - 1)
    message = {"mode": mode, "id": chat_id, "content": "hi"}

    # The last message that fits is accepted.
    assert "full" not in warning(api(people["alice"], "send_chat_message", message))
    assert chat_count(app, mode, chat_id) == MAX_CHAT_MESSAGES

    assert "full" in warning(api(people["alice"], "send_chat_message", message))
    assert chat_count(app, mode, chat_id) == MAX_CHAT_MESSAGES

    # Staff can still reply to a full chat.
    assert "full" not in warning(api(people["staff"], "send_chat_message", message))
    assert chat_count(app, mode, chat_id) == MAX_CHAT_MESSAGES + 1


def test_names_refuse_long_text(app, people):
    long_name = "n" * (MAX_TEXT_LENGTH + 1)
    staff, ids = people["staff"], people["ids"]
    with app.app_context():
        locations = Location.query.count()
    assert "too long" in warning(api(staff, "add_assignment", {"name": long_name}))
    assert "too long" in warning(api(staff, "add_location", {"name": long_name}))
    assert "too long" in warning(api(staff, "update_assignment", {"id": ids["assignment_id"], "name": long_name}))
    assert "too long" in warning(api(staff, "update_location", {"id": ids["location_id"], "name": long_name}))
    with app.app_context():
        assert Assignment.query.count() == 1 and Location.query.count() == locations
        assert db.session.get(Assignment, ids["assignment_id"]).name == "Hog"
        assert db.session.get(Location, ids["location_id"]).name == "Cory"


def test_huge_requests_are_refused(people):
    form = {**people["ids"], "question": "1", "description": "d" * (1024 * 1024)}
    response = people["alice"].post(f"{COURSE}/api/create", json=form)
    assert response.status_code == 413


@pytest.mark.parametrize("key", ["default_description", "welcome", "ticket_prompt"])
def test_long_messages_from_staff_are_limited(app, people, key):
    staff = people["staff"]
    with app.app_context():
        before = ConfigEntry.query.filter_by(key=key).one().value
    too_long = "m" * (MAX_DESCRIPTION_LENGTH + 1)
    assert "too long" in warning(api(staff, "update_config", {"key": key, "value": too_long}))
    assert "too long" in warning(api(staff, "update_config", {"keys": [key, "is_queue_open"], "values": [too_long, "true"]}))
    # (Saving several keys skips nulls, so only saving one can send one.)
    assert "must be text" in warning(api(staff, "update_config", {"key": key, "value": None}))
    assert "messages" not in api(staff, "update_config", {"key": key, "value": "m" * MAX_DESCRIPTION_LENGTH})
    with app.app_context():
        assert ConfigEntry.query.filter_by(key=key).one().value == "m" * MAX_DESCRIPTION_LENGTH != before


def test_description_template_is_limited(app, people):
    staff, alice = people["staff"], people["alice"]
    too_long = "d" * (MAX_DESCRIPTION_LENGTH + 1)
    for request in ({"key": "default_description", "value": too_long},
                    {"keys": ["default_description"], "values": [too_long]}):
        assert "too long" in warning(api(staff, "update_config", request))
    with app.app_context():
        assert ConfigEntry.query.filter_by(key="default_description").one().value == ""

    # One saved before the limit isn't stored for a student who leaves theirs blank.
    with app.app_context():
        ConfigEntry.query.filter_by(key="default_description").one().value = too_long
        db.session.commit()
    form = {**people["ids"], "question": "1", "description": ""}
    assert "too long" in warning(api(alice, "create", form))
    assert ticket_count(app) == 0


def test_settings_must_be_text(app, people):
    staff = people["staff"]
    for value in (None, ["true"], 1):
        assert "must be text" in warning(api(staff, "update_config", {"key": "is_queue_open", "value": value}))
    assert "must be text" in warning(api(staff, "update_config", {"keys": ["is_queue_open"], "values": [True]}))
    with app.app_context():
        assert ConfigEntry.query.filter_by(key="is_queue_open").one().value == "true"


def test_null_is_refused_where_the_column_needs_text(app, people):
    alice, staff = people["alice"], people["staff"]
    redirect = api(alice, "create", {**people["ids"], "question": "1", "description": "bug"})["redirect"]
    ticket_id = int(redirect.strip("/").split("/")[-1])
    assert "must be text" in warning(api(alice, "update_ticket", {"id": ticket_id, "question": None}))
    # A ticket's description may be empty.
    assert api(alice, "update_ticket", {"id": ticket_id, "description": None})["description"] is None

    api(staff, "update_config", {"key": "party_enabled", "value": "true"})
    api(alice, "create_group", {**people["ids"], "question": "2"})
    with app.app_context():
        group_id = Group.query.one().id
    assert "must be text" in warning(api(alice, "update_group", {"id": group_id, "description": None}))
    assert "must be text" in warning(api(staff, "update_assignment", {"id": people["ids"]["assignment_id"], "name": None}))
    with app.app_context():
        assert db.session.get(Ticket, ticket_id).question == "1"
        assert db.session.get(Group, group_id).description

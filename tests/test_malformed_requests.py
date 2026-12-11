"""A request of the wrong shape, missing a field, or naming a row the course
doesn't have gets a 4xx or a warning, never a 500."""

import pytest
from sqlalchemy import event

from oh_queue.models import Assignment, Group, GroupStatus, Location, Offering, Ticket, TicketStatus, User, db
from tests.conftest import COURSE, log_in

ENDPOINTS = [
    "connect", "refresh_magic_word", "create", "next", "delete", "resolve", "juggle", "assign",
    "return_to", "rerequest", "cancel_rerequest", "release_holds", "unassign", "shuffle_tickets",
    "unshuffle_tickets", "load_ticket", "update_ticket", "add_assignment", "update_assignment",
    "add_location", "update_location", "update_config", "update_staff_online_setup",
    "send_chat_message", "list_users", "get_user", "create_group", "load_group", "join_group",
    "leave_group", "update_group", "create_group_ticket", "delete_group", "list_api_keys",
    "create_api_key", "revoke_api_key", "rotate_api_key",
]
MALFORMED = [
    {"junk": 1}, [1, 2], ["x"], "text", 5, None, {"id": "abc"}, {"id": [1]}, {"id": None},
    {"ticket_ids": "abc"}, {"ticket_ids": ["x"]}, {"ticket_ids": 5}, {"url": 5},
    {"key": "welcome"}, {"name": "x"}, {"location_id": "x"}, {"assignment_id": [1]},
]


def post(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload)


def warning(response):
    return " ".join(m["text"] for m in (response.get_json()["action"] or {}).get("messages", []))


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
    post(staff, "update_config", {"key": "party_enabled", "value": "true"})
    return {"staff": staff, "alice": alice, "ids": ids}


@pytest.fixture()
def other_course(app):
    """Another course's assignment, location, ticket and group."""
    with app.app_context():
        db.session.add(Offering(canvas_id=202, key="cs61b", name="COMPSCI 61B - LEC 001", code="CS 61B"))
        assignment = Assignment(name="Gitlet", visible=True, course="cs61b")
        location = Location(name="Soda", visible=True, online=False, link="", course="cs61b")
        db.session.add_all([assignment, location])
        db.session.flush()
        user = User.query.first()
        ticket = Ticket(user=user, assignment=assignment, location=location, question="1", status=TicketStatus.pending,
                        description="", course="cs61b")
        group = Group(assignment=assignment, location=location, question="1", description="",
                      group_status=GroupStatus.active, course="cs61b")
        db.session.add_all([ticket, group])
        db.session.commit()
        return {"assignment": assignment.id, "location": location.id, "ticket": ticket.id, "group": group.id}


@pytest.mark.parametrize("who", ["staff", "alice"])
def test_no_malformed_request_is_a_server_error(app, people, who):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        for name in ENDPOINTS:
            for payload in MALFORMED:
                status = post(people[who], name, payload).status_code
                assert status < 500, (name, payload, status)
    finally:
        app.config["PROPAGATE_EXCEPTIONS"] = None


@pytest.mark.parametrize("payload, message", [
    ({"href": "http://localhost/"}, "The request has no url."),
    ({"url": 5}, "The url must be text."),
    ([1, 2], "Send a JSON object."),
])
def test_connect_needs_its_url(people, payload, message):
    response = post(people["alice"], "connect", payload)
    assert response.status_code == 400
    assert response.get_json()["message"] == message


def test_connect_ignores_a_path_that_ends_in_a_digit_that_isnt_a_number(people):
    assert post(people["alice"], "connect", {"url": f"http://localhost{COURSE}/tickets/²/"}).status_code == 200


@pytest.mark.parametrize("name", ["delete", "unassign", "assign", "shuffle_tickets"])
@pytest.mark.parametrize("ticket_ids", ["1", [None], ["abc"], {"ticket_ids": "1"}])
def test_ticket_ids_must_be_a_list_of_ids(people, name, ticket_ids):
    assert post(people["staff"], name, ticket_ids).status_code == 400


@pytest.mark.parametrize("name", ["resolve", "juggle", "rerequest", "cancel_rerequest", "release_holds"])
def test_ticket_ids_in_an_object_must_be_a_list_of_ids(people, name):
    assert post(people["staff"], name, {"ticket_ids": "1"}).status_code == 400
    assert post(people["staff"], name, {}).status_code == 400


def test_an_endpoint_that_takes_nothing_ignores_what_its_sent(people):
    response = post(people["staff"], "list_users", {"page": 2})
    assert response.status_code == 200
    assert len(response.get_json()["action"]) == 2


@pytest.mark.parametrize("name, field", [("update_assignment", "assignment"), ("update_location", "location")])
def test_another_courses_item_is_not_found(app, people, other_course, name, field):
    for item_id in (other_course[field], 999999, "abc"):
        response = post(people["staff"], name, {"id": item_id, "name": "Renamed"})
        assert response.status_code == 404
    with app.app_context():
        assert db.session.get(Assignment, other_course["assignment"]).name == "Gitlet"
        assert db.session.get(Location, other_course["location"]).name == "Soda"


@pytest.mark.parametrize("name", ["update_assignment", "update_location"])
def test_an_item_update_needs_an_id(people, name):
    response = post(people["staff"], name, {"name": "Renamed"})
    assert response.status_code == 400
    assert response.get_json()["message"] == "The request has no id."


def test_another_courses_group_cant_be_deleted(app, people, other_course):
    assert post(people["staff"], "delete_group", other_course["group"]).status_code == 404
    with app.app_context():
        assert db.session.get(Group, other_course["group"]).group_status == GroupStatus.active


def test_another_courses_ticket_cant_be_changed(app, people, other_course):
    staff = people["staff"]
    assert warning(post(staff, "update_ticket", {"id": other_course["ticket"], "question": "2"})) \
        == "You don't have permission to do that"
    assert post(staff, "delete", [other_course["ticket"]]).get_json()["action"] is None
    with app.app_context():
        ticket = db.session.get(Ticket, other_course["ticket"])
        assert (ticket.question, ticket.status.name) == ("1", "pending")


@pytest.mark.parametrize("name", ["update_ticket", "update_group", "create_group_ticket"])
@pytest.mark.parametrize("item_id", [None, "abc", [1]])
def test_a_ticket_or_group_update_needs_its_id(people, name, item_id):
    assert post(people["staff"], name, {"id": item_id}).status_code == 400


@pytest.mark.parametrize("name, item_id", [("load_ticket", "abc"), ("load_group", "abc"), ("get_user", "abc")])
def test_a_page_whose_url_names_no_row_gets_an_answer(people, name, item_id):
    """These ids come from the page's URL, so the page shows it found nothing."""
    response = post(people["staff"], name, item_id)
    assert response.status_code == 200


@pytest.mark.parametrize("name, field", [
    ("update_assignment", "visible"), ("update_location", "visible"), ("update_location", "online"),
])
def test_flags_must_be_true_or_false(app, people, name, field):
    item_id = people["ids"]["assignment_id" if name == "update_assignment" else "location_id"]
    response = post(people["staff"], name, {"id": item_id, field: "yes"})
    assert warning(response) == f"{field} must be true or false."


@pytest.mark.parametrize("link", [None, 5])
def test_a_locations_link_must_be_text(people, link):
    response = post(people["staff"], "update_location", {"id": people["ids"]["location_id"], "link": link})
    assert warning(response) == "The link must be text."


def ticket_id(app):
    with app.app_context():
        return Ticket.query.one().id


def test_a_sort_key_must_be_a_time(app, people):
    post(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})
    response = post(people["staff"], "update_ticket", {"id": ticket_id(app), "sort_key": "soon"})
    assert response.status_code == 400


@pytest.mark.parametrize("sort_key", [
    "2026-08-19T17:00:00Z", "2026-08-19T10:00:00-07:00",
    # Without a time zone, in UTC, as the database stores it.
    "2026-08-19T17:00:00",
])
def test_a_sort_key_is_stored_in_utc(app, people, sort_key):
    post(people["alice"], "create", {**people["ids"], "question": "1", "description": "bug"})
    response = post(people["staff"], "update_ticket", {"id": ticket_id(app), "sort_key": sort_key})
    assert response.status_code == 200
    with app.app_context():
        assert Ticket.query.one().sort_key.isoformat() == "2026-08-19T17:00:00"


def test_staff_rename_and_hide_an_assignment(app, people):
    assignment_id = people["ids"]["assignment_id"]
    response = post(people["staff"], "update_assignment", {"id": str(assignment_id), "name": "Cats", "visible": False})
    assert response.get_json()["action"] == {"id": assignment_id, "name": "Cats", "visible": False}
    with app.app_context():
        assignment = db.session.get(Assignment, assignment_id)
        assert (assignment.name, assignment.visible) == ("Cats", False)


@pytest.mark.parametrize("name, payload", [
    ("delete_group", "1" * 5000),
    ("delete_group", 2**70),
    ("load_ticket", "9" * 30),
    ("connect", {"url": "http://localhost/tickets/" + "1" * 5000}),
    ("delete", ["1" * 5000]),
])
def test_ids_too_big_for_a_column_are_refused(app, people, name, payload):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    try:
        assert post(people["staff"], name, payload).status_code < 500
    finally:
        app.config["PROPAGATE_EXCEPTIONS"] = None


@pytest.fixture()
def lookups(app):
    """The parameters of each query of the assignment or location table, as
    sent to the database. Postgres refuses to compare text with an id column,
    failing the request, but SQLite, which the tests use, compares them anyway:
    so tests of ids sent as text check these rather than only the answer."""
    sent = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("SELECT") and (
            "FROM assignment" in statement or "FROM location" in statement
        ):
            sent.extend(parameters)

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", record)
    yield sent
    event.remove(engine, "before_cursor_execute", record)


def assert_looked_up_as_numbers(sent, *ids):
    for row_id in ids:
        assert row_id in sent
        assert str(row_id) not in sent


def as_text(ids):
    return {field: str(row_id) for field, row_id in ids.items()}


@pytest.mark.parametrize("name, model", [("create", Ticket), ("create_group", Group)])
def test_a_new_ticket_or_groups_ids_sent_as_text_are_looked_up_as_numbers(app, people, lookups, name, model):
    """As the page's form sends them: production failed every new ticket."""
    ids = people["ids"]
    response = post(people["alice"], name, {**as_text(ids), "question": "1", "description": "d"})
    assert warning(response) == ""
    assert_looked_up_as_numbers(lookups, ids["assignment_id"], ids["location_id"])
    with app.app_context():
        item = model.query.one()
        assert (item.assignment_id, item.location_id) == (ids["assignment_id"], ids["location_id"])


@pytest.mark.parametrize("name, create, model", [
    ("update_ticket", "create", Ticket),
    ("update_group", "create_group", Group),
])
def test_a_ticket_or_group_moved_by_ids_sent_as_text_looks_them_up_as_numbers(
        app, people, lookups, name, create, model):
    post(people["alice"], create, {**people["ids"], "question": "1", "description": "d"})
    with app.app_context():
        other = Assignment(name="Cats", visible=True, course="cs61a")
        db.session.add(other)
        db.session.commit()
        item_id, other_id = model.query.one().id, other.id
    lookups.clear()
    response = post(people["staff"], name, {"id": str(item_id), **as_text({"assignment_id": other_id})})
    assert warning(response) == ""
    assert_looked_up_as_numbers(lookups, other_id)
    with app.app_context():
        assert db.session.get(model, item_id).assignment_id == other_id


def test_a_group_can_be_joined_by_an_id_sent_as_text(app, people):
    post(people["alice"], "create_group", {**people["ids"], "question": "1", "description": "d"})
    with app.app_context():
        group_id = Group.query.one().id
    response = post(people["staff"], "join_group", {"id": str(group_id)})
    assert response.get_json()["action"]["redirect"] == f"/groups/{group_id}/"


@pytest.mark.parametrize("name, message", [
    ("create_api_key", "Give the key a name, e.g. what it's for."),
    ("revoke_api_key", "That API key doesn't exist or was already revoked."),
    ("rotate_api_key", "That API key doesn't exist or was already revoked."),
])
def test_api_key_requests_that_arent_objects_get_the_keys_warning(people, name, message):
    response = post(people["staff"], name, [1])
    assert response.status_code == 200
    assert message in warning(response)

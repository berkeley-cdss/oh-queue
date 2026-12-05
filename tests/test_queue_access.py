"""What the queue sends each viewer: staff see everything; a student sees their
own tickets and groups in full, and only what the queue lists about anyone
else's; signed-out visitors see only how many tickets there are."""

import pytest

from oh_queue.models import Assignment, Group, Location, Ticket, db
from tests.conftest import COURSE, log_in

PRIVATE_TICKET_FIELDS = {"description", "call_url", "doc_url", "rerequest_threshold"}


def state(client):
    response = client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    return {key: value for _, s in response.get_json()["updates"] for key, value in s.items()}


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


@pytest.fixture()
def queue(app):
    """A queue with one ticket from each of two students, the first being
    helped by a TA and holding a chat message, and a group from the second."""
    staff, alice, bob, visitor = (app.test_client() for _ in range(4))
    staff.get(COURSE + "/")
    log_in(staff, "ta@example.edu", "TA Person", is_staff=True)
    log_in(alice, "alice@example.edu", "Alice Student", is_staff=False)
    log_in(bob, "bob@example.edu", "Bob Student", is_staff=False)
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        # Online, so the request form asks for links there.
        location = Location(name="Cory", visible=True, online=True, link="", course="cs61a")
        db.session.add_all([assignment, location])
        db.session.commit()
        ids = {"assignment_id": assignment.id, "location_id": location.id}

    redirect = api(alice, "create", {**ids, "question": "1", "description": "my secret bug",
                                     "call-link": "meet.google.com/alice"})["redirect"]
    alice_ticket = int(redirect.strip("/").split("/")[-1])
    api(alice, "send_chat_message", {"mode": "ticket", "id": alice_ticket, "content": "hello"})
    api(staff, "update_staff_online_setup", {"staff-call-link": "meet.google.com/ta", "staff-doc-link": ""})
    api(staff, "assign", [alice_ticket])
    redirect = api(bob, "create", {**ids, "question": "2", "description": "bob's bug"})["redirect"]
    bob_ticket = int(redirect.strip("/").split("/")[-1])

    api(staff, "update_config", {"key": "party_enabled", "value": "true"})
    api(bob, "create_group", {**ids, "question": "3", "call-link": "meet.google.com/bobgroup"})
    with app.app_context():
        group_id = Group.query.one().id
    api(bob, "update_group", {"id": group_id, "description": "study group"})
    api(bob, "send_chat_message", {"mode": "group", "id": group_id, "content": "group chat"})

    return {"staff": staff, "alice": alice, "bob": bob, "visitor": visitor,
            "alice_ticket": alice_ticket, "bob_ticket": bob_ticket, "group": group_id}


def tickets(client):
    return {t["id"]: t for t in state(client)["tickets"]}


def assert_public(ticket):
    assert ticket["user"] is None
    assert ticket["messages"] == []
    assert not PRIVATE_TICKET_FIELDS & set(ticket)
    if ticket["helper"]:
        assert set(ticket["helper"]) == {"id", "name", "shortName", "pronouns", "isStaff"}


def test_staff_see_every_ticket_in_full(queue):
    seen = tickets(queue["staff"])
    assert seen[queue["alice_ticket"]]["user"]["email"] == "alice@example.edu"
    assert seen[queue["alice_ticket"]]["description"] == "my secret bug"
    assert seen[queue["alice_ticket"]]["messages"][0]["body"] == "hello"
    assert seen[queue["bob_ticket"]]["description"] == "bob's bug"


def test_students_see_their_own_ticket_in_full(queue):
    mine = tickets(queue["alice"])[queue["alice_ticket"]]
    assert mine["user"]["email"] == "alice@example.edu"
    assert mine["description"] == "my secret bug"
    assert mine["messages"][0]["body"] == "hello"
    # The helper's call link, to join the call.
    assert mine["helper"]["call_url"].endswith("meet.google.com/ta")


def test_students_see_only_what_the_queue_lists_about_other_tickets(queue):
    theirs = tickets(queue["bob"])[queue["alice_ticket"]]
    assert_public(theirs)
    assert (theirs["status"], theirs["question"], theirs["helper"]["name"]) == ("assigned", "1", "TA Person")


def test_signed_out_visitors_see_how_long_the_queue_is_but_no_tickets(queue):
    seen = state(queue["visitor"])
    assert seen["tickets"] == []
    assert seen["ticket_counts"] == {"pending": 1, "assigned": 1, "juggled": 0, "rerequested": 0}
    # Not even through a ticket's address.
    response = queue["visitor"].post(
        COURSE + "/api/connect", json={"url": f"http://localhost{COURSE}/tickets/{queue['alice_ticket']}/"})
    assert [t for _, s in response.get_json()["updates"] for t in s.get("tickets", [])] == []


def test_signed_in_people_get_tickets_not_counts(queue):
    assert "ticket_counts" not in state(queue["bob"])


def test_only_staff_see_who_is_online(queue):
    assert state(queue["staff"])["presence"]["staff_list"] == [["ta@example.edu", "TA Person"]]
    for viewer in ("alice", "visitor"):
        presence = state(queue[viewer])["presence"]
        assert "staff_list" not in presence
        assert presence["staff"] == 1


def put_group_in(app, group_id, location_id):
    """Puts a group in a location, as if it had been made there: groups can't move."""
    with app.app_context():
        db.session.get(Group, group_id).location_id = location_id
        db.session.commit()


def add_location(app, name, link, visible):
    with app.app_context():
        location = Location(name=name, visible=visible, online=True, link=link, course="cs61a")
        db.session.add(location)
        db.session.commit()
        return location.id


def location_links(client):
    return {location["name"]: location["link"] for location in state(client)["locations"]}


def test_signed_out_visitors_see_no_location_links(app, queue):
    add_location(app, "Zoom", "https://zoom.example.edu/open", visible=True)
    add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    links = location_links(queue["visitor"])
    # They still see the locations, as the queue lists them.
    assert (links["Zoom"], links["Old Zoom"]) == ("", "")


def test_staff_see_every_location_link(app, queue):
    add_location(app, "Zoom", "https://zoom.example.edu/open", visible=True)
    add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    links = location_links(queue["staff"])
    assert (links["Zoom"], links["Old Zoom"]) == ("https://zoom.example.edu/open", "https://zoom.example.edu/hidden")


def test_students_see_visible_location_links_and_their_own(app, queue):
    add_location(app, "Zoom", "https://zoom.example.edu/open", visible=True)
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    assert location_links(queue["alice"])["Old Zoom"] == ""
    # A hidden location that Alice's ticket is in, as when staff hide it while
    # she's there, still gives her its link.
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "location_id": hidden})
    links = location_links(queue["alice"])
    assert (links["Zoom"], links["Old Zoom"]) == ("https://zoom.example.edu/open", "https://zoom.example.edu/hidden")
    assert location_links(queue["bob"])["Old Zoom"] == ""
    # And once her ticket is resolved, it doesn't.
    api(queue["alice"], "resolve", {"ticket_ids": [queue["alice_ticket"]]})
    assert location_links(queue["alice"])["Old Zoom"] == ""


def test_group_members_see_their_group_location_link(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    put_group_in(app, queue["group"], hidden)
    assert location_links(queue["bob"])["Old Zoom"] == "https://zoom.example.edu/hidden"
    assert location_links(queue["alice"])["Old Zoom"] == ""


def test_students_cant_move_a_ticket_to_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    # A warning, as the create form gets, not an error that reloads the page.
    response = api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": hidden})
    assert response["messages"][0]["text"] == f"Unknown location (id: {hidden})"
    assert location_links(queue["bob"])["Old Zoom"] == ""


def test_students_cant_open_a_ticket_or_group_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    with app.app_context():
        assignment_id = Assignment.query.one().id
    form = {"assignment_id": assignment_id, "location_id": hidden, "question": "4"}
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    for name in ("create", "create_group"):
        response = api(queue["alice"], name, form)
        assert response["messages"][0]["text"] == f"Unknown location (id: {hidden})"
    assert location_links(queue["alice"])["Old Zoom"] == ""


def test_students_can_keep_a_ticket_in_a_location_hidden_since(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "location_id": hidden})
    # The ticket's form sends its location along with other changes.
    response = queue["alice"].post(f"{COURSE}/api/update_ticket",
                                   json={"id": queue["alice_ticket"], "location_id": hidden, "description": "new"})
    assert response.get_json()["action"]["description"] == "new"


def test_students_cant_join_a_group_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    put_group_in(app, queue["group"], hidden)
    response = api(queue["alice"], "join_group", queue["group"])
    assert response["messages"][0]["text"] == "That group's location is closed, so it can't be joined."
    assert location_links(queue["alice"])["Old Zoom"] == ""
    assert [a["user"]["name"] for a in state(queue["bob"])["groups"][0]["attendees"]] == ["Bob Student"]


def test_students_cant_join_a_group_whose_ticket_is_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    group_ticket = [t for t in state(queue["bob"])["tickets"] if t["group_id"] == queue["group"]][0]["id"]
    # A group's ticket can't move now, but older data can have one elsewhere.
    with app.app_context():
        db.session.get(Ticket, group_ticket).location_id = hidden
        db.session.commit()
    assert location_links(queue["bob"])["Old Zoom"] == "https://zoom.example.edu/hidden"
    response = api(queue["alice"], "join_group", queue["group"])
    assert response["messages"][0]["text"] == "That group's location is closed, so it can't be joined."
    assert location_links(queue["alice"])["Old Zoom"] == ""


def add_present_group(app, email, location_id, status):
    """A group with ``email`` present in it, as older data can have alongside
    their current group."""
    from oh_queue.models import GroupAttendance, GroupAttendanceStatus, GroupStatus, User

    with app.app_context():
        user = User.query.filter_by(email=email).one()
        group = Group(group_status=getattr(GroupStatus, status), location_id=location_id, question="5",
                      course="cs61a")
        db.session.add_all([group, GroupAttendance(group=group, user=user, course="cs61a",
                                                   group_attendance_status=GroupAttendanceStatus.present)])
        db.session.commit()


def test_two_groups_at_once_dont_break_the_queue(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    add_present_group(app, "bob@example.edu", hidden, "active")
    assert location_links(queue["bob"])["Old Zoom"] == "https://zoom.example.edu/hidden"


def test_a_closed_group_doesnt_give_its_location_link(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    add_present_group(app, "bob@example.edu", hidden, "resolved")
    assert location_links(queue["bob"])["Old Zoom"] == ""


def test_group_members_see_their_group_in_full(queue):
    group = state(queue["bob"])["groups"][0]
    assert group["call_url"].endswith("meet.google.com/bobgroup")
    assert group["messages"][0]["body"] == "group chat"
    assert group["attendees"][0]["user"]["email"] == "bob@example.edu"


def test_other_students_see_only_what_a_group_card_and_page_show(queue):
    group = state(queue["alice"])["groups"][0]
    assert (group["description"], group["question"]) == ("study group", "3")
    assert group["messages"] == []
    assert "call_url" not in group and "doc_url" not in group
    # The group's page lists who's in it, without their emails or links.
    member = group["attendees"][0]["user"]
    assert {k: member[k] for k in ("name", "shortName", "isStaff")} == {
        "name": "Bob Student", "shortName": "Bob", "isStaff": False}
    assert set(member) == {"id", "name", "shortName", "pronouns", "isStaff"}


def test_signed_out_visitors_see_no_groups(queue):
    # They can't join one, so they don't see who's in one.
    assert state(queue["visitor"])["groups"] == []


def test_signed_out_visitors_cant_change_a_group(queue, app):
    response = api(queue["visitor"], "update_group", {"id": queue["group"], "description": "changed"})
    assert "permission" in response["messages"][0]["text"]
    response = api(queue["visitor"], "create_group_ticket", {"id": queue["group"]})
    assert "permission" in response["messages"][0]["text"]
    with app.app_context():
        group = db.session.get(Group, queue["group"])
        assert group.description == "study group"
        assert group.ticket_id is None


@pytest.mark.parametrize("viewer", ["alice", "visitor"])
def test_others_cant_open_a_closed_group_by_its_address(queue, viewer):
    # A closed group isn't in the active list, so only its address could add it.
    api(queue["staff"], "delete_group", queue["group"])
    response = queue[viewer].post(COURSE + "/api/connect", json={"url": f"http://localhost{COURSE}/groups/{queue['group']}/"})
    groups = [g for _, s in response.get_json()["updates"] for g in s.get("groups", [])]
    assert groups == []
    group_url = f"http://localhost{COURSE}/groups/{queue['group']}/"
    staff_view = queue["staff"].post(COURSE + "/api/connect", json={"url": group_url})
    assert [g["id"] for _, s in staff_view.get_json()["updates"] for g in s.get("groups", [])] == [queue["group"]]


def test_joining_a_group_sends_its_ticket_in_full(queue):
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    group_ticket = [t for t in state(queue["alice"])["tickets"] if t["group_id"] == queue["group"]][0]
    assert group_ticket["user"] is None
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    response = queue["alice"].post(COURSE + "/api/join_group", json=queue["group"]).get_json()
    sent = [update["ticket"] for event, update in response["updates"]
            if event == "event" and update["type"] == "group_joined"]
    assert [(t["id"], t["user"]["shortName"]) for t in sent] == [(group_ticket["id"], "Bob")]


def test_students_keep_seeing_their_group_ticket_after_leaving(queue):
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    group_ticket = [t for t in state(queue["bob"])["tickets"] if t["group_id"] == queue["group"]][0]["id"]
    api(queue["bob"], "leave_group", queue["group"])
    bob_id = state(queue["bob"])["current_user"]["id"]
    history = {t["id"]: t for t in api(queue["bob"], "get_user", bob_id)["tickets"]}
    assert history[group_ticket]["user"]["email"] == "bob@example.edu"
    # Its page, too: the ticket's address adds it, in full.
    response = queue["bob"].post(COURSE + "/api/connect", json={"url": f"http://localhost{COURSE}/tickets/{group_ticket}/"})
    page = [t for _, s in response.get_json()["updates"] for t in s.get("tickets", []) if t["id"] == group_ticket]
    assert page and page[0]["description"] == "This ticket is associated with a group."
    # Seeing it isn't changing it: that still takes being in the group.
    response = api(queue["bob"], "update_ticket", {"id": group_ticket, "description": "changed"})
    assert "permission" in response["messages"][0]["text"]


def test_a_missing_ticket_is_refused_not_an_error(queue):
    response = api(queue["alice"], "update_ticket", {"id": 999, "description": "x"})
    assert "permission" in response["messages"][0]["text"]


def test_links_typed_without_a_scheme_are_saved_with_https(app, queue):
    from oh_queue.models import Ticket, User

    with app.app_context():
        assert User.query.filter_by(email="ta@example.edu").one().call_url == "https://meet.google.com/ta"
        assert db.session.get(Ticket, queue["alice_ticket"]).call_url == "https://meet.google.com/alice"
        assert Group.query.one().call_url == "https://meet.google.com/bobgroup"


def test_links_too_long_are_refused_with_a_warning(app, queue):
    from oh_queue.models import Location, User

    long_link = "meet.google.com/" + "a" * 232  # 256 characters once https:// is added
    response = api(queue["staff"], "update_staff_online_setup",
                   {"staff-call-link": long_link, "staff-doc-link": ""})
    assert response["messages"][0]["category"] == "warning"
    assert "too long" in response["messages"][0]["text"]
    with app.app_context():
        assert User.query.filter_by(email="ta@example.edu").one().call_url == "https://meet.google.com/ta"
        location_id = Location.query.filter_by(name="Cory").one().id

    response = api(queue["staff"], "update_location", {"id": location_id, "link": long_link})
    assert "too long" in response["messages"][0]["text"]
    response = api(queue["alice"], "create_group", {"assignment_id": 1, "location_id": location_id,
                                                    "question": "4", "doc-link": long_link})
    assert "too long" in response["messages"][0]["text"]
    with app.app_context():
        assert Location.query.filter_by(name="Cory").one().link == ""


def test_a_location_link_of_only_spaces_leaves_it_in_person(app, queue):
    from oh_queue.models import Location

    with app.app_context():
        location_id = Location.query.filter_by(name="Cory").one().id
    api(queue["staff"], "update_location", {"id": location_id, "online": False})
    api(queue["staff"], "update_location", {"id": location_id, "link": "   "})
    with app.app_context():
        location = db.session.get(Location, location_id)
        assert (location.link, location.online) == ("", False)


def test_links_can_be_255_characters_but_not_256(app, queue):
    from oh_queue.models import User

    for length, saved in [(255, True), (256, False)]:
        link = "https://meet.google.com/" + "a" * (length - len("https://meet.google.com/"))
        response = api(queue["staff"], "update_staff_online_setup", {"staff-call-link": link, "staff-doc-link": ""})
        assert (response is None) == saved
        with app.app_context():
            assert (User.query.filter_by(email="ta@example.edu").one().call_url == link) == saved


@pytest.fixture()
def breakout_location(app):
    """A location with its own link, where a call link is a breakout room."""
    with app.app_context():
        location = Location(name="Zoom", visible=True, online=True, link="https://zoom.us/j/1", course="cs61a")
        db.session.add(location)
        db.session.commit()
        return location.id


@pytest.mark.parametrize("room, saved", [
    ("6", "Breakout Room 6"),
    ("Breakout Room 6", "Breakout Room 6"),
    ("Table 3: by the window", "Table 3: by the window"),
    ("Room:5", "Room:5"),
    ("Room: 5 (back)", "Room: 5 (back)"),
    ("https://zoom.us/j/1?room=6", "https://zoom.us/j/1?room=6"),
])
def test_breakout_rooms_are_saved_as_typed(app, queue, breakout_location, room, saved):
    from oh_queue.models import Ticket

    api(queue["alice"], "delete", [queue["alice_ticket"]])
    response = api(queue["alice"], "create", {"assignment_id": assignment_id(app), "location_id": breakout_location,
                                              "question": "q", "call-link": room})
    assert "messages" not in response
    with app.app_context():
        ticket = Ticket.query.filter_by(location_id=breakout_location).one()
        assert ticket.call_url == saved


@pytest.mark.parametrize("room", ["javascript:alert(1)", " JavaScript:x", "java\tscript:x", "\x01javascript:x",
                                  "javascript:1", "data:text/html,x", "ftp://example.edu",
                                  # Unicode spaces, which are stripped before the room is saved
                                  "\u00a0javascript:x", "\u3000data:text/html,x", "\x01\u2028javascript:x",
                                  # Schemes without //
                                  "intent:#Intent;scheme=x;end", "view-source:https://example.edu",
                                  "ms-settings:privacy", "search-ms:query=x"])
@pytest.mark.parametrize("endpoint", ["create", "create_group"])
def test_breakout_rooms_cant_be_other_kinds_of_link(app, queue, breakout_location, room, endpoint):
    from oh_queue.models import Ticket

    api(queue["alice"], "delete", [queue["alice_ticket"]])
    response = api(queue["alice"], endpoint, {"assignment_id": assignment_id(app), "location_id": breakout_location,
                                              "question": "q", "call-link": room})
    assert response["messages"][0]["text"] == "Type the breakout room's name or number, not a link."
    with app.app_context():
        assert Ticket.query.filter_by(location_id=breakout_location).count() == 0
        assert Group.query.filter_by(location_id=breakout_location).count() == 0


@pytest.mark.parametrize("link", [["6"], [], 0, False, {"x": 1}])
@pytest.mark.parametrize("field, name", [("call-link", "call link"), ("doc-link", "shared document link")])
@pytest.mark.parametrize("endpoint", ["create", "create_group"])
def test_links_must_be_text(app, queue, breakout_location, link, field, name, endpoint):
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    response = api(queue["alice"], endpoint, {"assignment_id": assignment_id(app), "location_id": breakout_location,
                                              "question": "q", field: link})
    assert response["messages"][0]["text"] == f"The {name} must be text."
    with app.app_context():
        assert Group.query.filter_by(location_id=breakout_location).count() == 0


@pytest.mark.parametrize("field, name", [("staff-call-link", "call link"), ("staff-doc-link", "shared document link")])
def test_staff_links_must_be_text(app, queue, field, name):
    from oh_queue.models import User

    response = api(queue["staff"], "update_staff_online_setup", {field: ["meet.google.com/x"]})
    assert response["messages"][0]["text"] == f"The {name} must be text."
    with app.app_context():
        assert User.query.filter_by(email="ta@example.edu").one().call_url == "https://meet.google.com/ta"


def test_a_breakout_room_is_dropped_when_its_ticket_moves_to_a_location_without_a_link(app, queue, breakout_location):
    from oh_queue.models import Ticket

    api(queue["alice"], "delete", [queue["alice_ticket"]])
    api(queue["alice"], "create", {"assignment_id": assignment_id(app), "location_id": breakout_location,
                                   "question": "q", "call-link": "Room:5"})
    with app.app_context():
        ticket_id = Ticket.query.filter_by(location_id=breakout_location).one().id
        cory = Location.query.filter_by(name="Cory").one().id
    api(queue["staff"], "update_ticket", {"id": ticket_id, "location_id": cory})
    with app.app_context():
        assert db.session.get(Ticket, ticket_id).call_url is None


def test_a_call_link_is_kept_when_it_still_fits_after_a_move(app, queue, breakout_location):
    from oh_queue.models import Ticket

    # An https link is a room as typed at a location with its own link.
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "location_id": breakout_location})
    with app.app_context():
        assert db.session.get(Ticket, queue["alice_ticket"]).call_url == "https://meet.google.com/alice"


def call_url(app, ticket_id):
    from oh_queue.models import Ticket

    with app.app_context():
        return db.session.get(Ticket, ticket_id).call_url


def test_a_student_can_set_a_breakout_room_when_moving_online(app, queue, breakout_location):
    response = api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": breakout_location,
                                                   "call-link": "6"})
    assert response["call_url"] == call_url(app, queue["bob_ticket"]) == "Breakout Room 6"


@pytest.mark.parametrize("room, saved", [("7", "Breakout Room 7"), ("Room: 5 (back)", "Room: 5 (back)"), ("", "")])
def test_a_student_can_change_their_breakout_room(app, queue, breakout_location, room, saved):
    api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": breakout_location,
                                        "call-link": "6"})
    response = api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "call-link": room})
    assert response["call_url"] == call_url(app, queue["bob_ticket"]) == saved


@pytest.mark.parametrize("move", [True, False])
def test_an_updated_breakout_room_cant_be_another_kind_of_link(app, queue, breakout_location, move):
    if not move:
        api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": breakout_location,
                                            "call-link": "6"})
    update = {"id": queue["bob_ticket"], "call-link": " javascript:alert(1)"}
    if move:
        update["location_id"] = breakout_location
    response = api(queue["bob"], "update_ticket", update)
    assert response["messages"][0]["text"] == "Type the breakout room's name or number, not a link."
    assert call_url(app, queue["bob_ticket"]) == ("" if move else "Breakout Room 6")
    with app.app_context():
        from oh_queue.models import Ticket
        assert (db.session.get(Ticket, queue["bob_ticket"]).location_id == breakout_location) != move


def test_an_updated_call_link_is_checked_at_the_location_it_moves_to(app, queue, breakout_location):
    # At Cory, a call link gets https://; at the breakout location, it's a room as typed.
    api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "call-link": "meet.google.com/bob"})
    assert call_url(app, queue["bob_ticket"]) == "https://meet.google.com/bob"
    api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": breakout_location,
                                        "call-link": "Room 3"})
    assert call_url(app, queue["bob_ticket"]) == "Room 3"


@pytest.mark.parametrize("link, text", [
    (["6"], "The call link must be text."),
    ("https://zoom.us/" + "a" * 250, "That link is too long: links can be at most 255 characters."),
])
def test_an_updated_call_link_must_be_text_and_not_too_long(app, queue, breakout_location, link, text):
    response = api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "call-link": link})
    assert response["messages"][0]["text"] == text
    assert call_url(app, queue["bob_ticket"]) == ""


def test_staff_bulk_updates_check_call_links_too(app, queue, breakout_location):
    response = api(queue["staff"], "update_tickets", [{"id": queue["bob_ticket"], "location_id": breakout_location,
                                                       "call-link": "data:text/html,x"}])
    assert response["messages"][0]["text"] == "Type the breakout room's name or number, not a link."
    assert call_url(app, queue["bob_ticket"]) == ""


def test_a_student_cant_set_another_students_call_link(app, queue, breakout_location):
    api(queue["alice"], "update_ticket", {"id": queue["bob_ticket"], "call-link": "meet.google.com/evil"})
    assert call_url(app, queue["bob_ticket"]) == ""


def test_a_group_member_cant_set_their_group_tickets_call_link(app, queue):
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    with app.app_context():
        ticket = db.session.get(Group, queue["group"]).ticket
        ticket_id, saved = ticket.id, ticket.call_url
    response = api(queue["bob"], "update_ticket", {"id": ticket_id, "call-link": "meet.google.com/other"})
    assert response["messages"][0]["text"] == "Change your group's call link on the group's page."
    assert call_url(app, ticket_id) == saved


def group_call_url(app, group_id):
    with app.app_context():
        return db.session.get(Group, group_id).call_url


@pytest.mark.parametrize("room, saved", [("6", "Breakout Room 6"), ("Room: 5 (back)", "Room: 5 (back)"), ("", "")])
def test_a_group_can_set_its_breakout_room(app, queue, breakout_location, room, saved):
    put_group_in(app, queue["group"], breakout_location)
    response = api(queue["bob"], "update_group", {"id": queue["group"], "call-link": room})
    assert response["call_url"] == group_call_url(app, queue["group"]) == saved


@pytest.mark.parametrize("endpoint", ["update_group", "update_groups"])
def test_a_group_cant_move(app, queue, breakout_location, endpoint):
    """Nothing on the site moves a group, and its ticket and links are made
    for its location, so update_group and update_groups refuse a move."""
    with app.app_context():
        before = db.session.get(Group, queue["group"]).location_id
    update = {"id": queue["group"], "location_id": breakout_location, "description": "moved"}
    client = queue["staff"] if endpoint == "update_groups" else queue["bob"]
    response = api(client, endpoint, [update] if endpoint == "update_groups" else update)
    assert response["messages"][0]["text"] == "A group can't change its location."
    with app.app_context():
        group = db.session.get(Group, queue["group"])
        assert (group.location_id, group.description) == (before, "study group")


@pytest.mark.parametrize("form", [int, str, lambda i: f"0{i}", lambda i: f" {i} ", float])
def test_a_group_update_can_send_its_own_location(app, queue, form):
    with app.app_context():
        here = form(db.session.get(Group, queue["group"]).location_id)
    response = api(queue["bob"], "update_group", {"id": queue["group"], "location_id": here, "description": "same"})
    assert response["description"] == "same"


@pytest.mark.parametrize("endpoint", ["update_group", "update_groups"])
def test_a_groups_breakout_room_cant_be_another_kind_of_link(app, queue, breakout_location, endpoint):
    put_group_in(app, queue["group"], breakout_location)
    api(queue["bob"], "update_group", {"id": queue["group"], "call-link": "6"})
    update = {"id": queue["group"], "call-link": "javascript:alert(1)"}
    client = queue["staff"] if endpoint == "update_groups" else queue["bob"]
    response = api(client, endpoint, [update] if endpoint == "update_groups" else update)
    assert response["messages"][0]["text"] == "Type the breakout room's name or number, not a link."
    assert group_call_url(app, queue["group"]) == "Breakout Room 6"


@pytest.mark.parametrize("link, text", [
    ({"x": 1}, "The call link must be text."),
    ("https://zoom.us/" + "a" * 250, "That link is too long: links can be at most 255 characters."),
])
def test_a_groups_call_link_must_be_text_and_not_too_long(app, queue, link, text):
    response = api(queue["bob"], "update_group", {"id": queue["group"], "call-link": link})
    assert response["messages"][0]["text"] == text
    assert group_call_url(app, queue["group"]) == "https://meet.google.com/bobgroup"


def test_only_a_groups_members_and_staff_can_set_its_call_link(app, queue):
    api(queue["alice"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/evil"})
    assert group_call_url(app, queue["group"]) == "https://meet.google.com/bobgroup"
    api(queue["staff"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/staff"})
    assert group_call_url(app, queue["group"]) == "https://meet.google.com/staff"


def test_a_groups_open_ticket_gets_its_new_call_link(app, queue):
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    with app.app_context():
        ticket_id = db.session.get(Group, queue["group"]).ticket.id
    api(queue["bob"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/new"})
    assert call_url(app, ticket_id) == "https://meet.google.com/new"
    # Not once the ticket is resolved.
    api(queue["staff"], "assign", [ticket_id])
    api(queue["staff"], "resolve", {"ticket_ids": [ticket_id]})
    api(queue["bob"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/later"})
    assert call_url(app, ticket_id) == "https://meet.google.com/new"


@pytest.mark.parametrize("endpoint", ["update_ticket", "update_group"])
def test_a_call_link_cant_be_emptied_online_without_a_location_link(app, queue, endpoint):
    discord = add_location(app, "Discord", "", visible=True)
    item = queue["bob_ticket"] if endpoint == "update_ticket" else queue["group"]
    saved = call_url if endpoint == "update_ticket" else group_call_url
    if endpoint == "update_group":
        put_group_in(app, item, discord)
        api(queue["bob"], endpoint, {"id": item, "call-link": "meet.google.com/bob"})
    else:
        api(queue["bob"], endpoint, {"id": item, "location_id": discord, "call-link": "meet.google.com/bob"})
    assert saved(app, item) == "https://meet.google.com/bob"
    for empty in ["", "   ", None]:
        response = api(queue["bob"], endpoint, {"id": item, "call-link": empty})
        assert response["messages"][0]["text"] == "Type the video call link."
    assert saved(app, item) == "https://meet.google.com/bob"


def test_staff_bulk_group_updates_record_the_tickets_new_call_link(app, queue):
    from oh_queue.models import TicketEvent, TicketEventType

    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    with app.app_context():
        ticket_id = db.session.get(Group, queue["group"]).ticket.id
    api(queue["staff"], "update_groups", [{"id": queue["group"], "call-link": "meet.google.com/bulk"}])
    assert call_url(app, ticket_id) == "https://meet.google.com/bulk"
    with app.app_context():
        events = TicketEvent.query.filter_by(ticket_id=ticket_id, event_type=TicketEventType.update).count()
    assert events == 1


def test_a_staff_bulk_ticket_update_with_one_refused_call_link_changes_nothing(app, queue, breakout_location):
    response = api(queue["staff"], "update_tickets", [
        {"id": queue["alice_ticket"], "call-link": "meet.google.com/new"},
        {"id": queue["bob_ticket"], "location_id": breakout_location, "call-link": "javascript:x"},
    ])
    assert response["messages"][0]["text"] == "Type the breakout room's name or number, not a link."
    assert call_url(app, queue["alice_ticket"]) == "https://meet.google.com/alice"
    assert call_url(app, queue["bob_ticket"]) == ""


def test_a_call_link_sent_with_a_move_to_a_hidden_location_is_refused_with_the_move(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    response = api(queue["bob"], "update_ticket", {"id": queue["bob_ticket"], "location_id": hidden,
                                                   "call-link": "6"})
    assert response["messages"][0]["text"] == f"Unknown location (id: {hidden})"
    assert call_url(app, queue["bob_ticket"]) == ""


def test_staff_bulk_group_updates_set_each_groups_call_link(app, queue):
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    api(queue["alice"], "create_group", {"assignment_id": assignment_id(app), "location_id": queue_location(app),
                                         "question": "4", "call-link": "meet.google.com/alicegroup"})
    with app.app_context():
        bob_ticket = db.session.get(Group, queue["group"]).ticket.id
        alice_group = Group.query.filter(Group.id != queue["group"]).one().id
    api(queue["staff"], "update_groups", [{"id": queue["group"], "call-link": "meet.google.com/b2"},
                                          {"id": alice_group, "call-link": "meet.google.com/a2"}])
    assert group_call_url(app, queue["group"]) == call_url(app, bob_ticket) == "https://meet.google.com/b2"
    assert group_call_url(app, alice_group) == "https://meet.google.com/a2"


def test_a_staff_bulk_call_link_update_to_an_unknown_location_gets_a_warning(app, queue):
    # (Groups can't move at all: see test_a_group_cant_move.)
    response = api(queue["staff"], "update_tickets", [{"id": queue["bob_ticket"], "location_id": 99999,
                                                       "call-link": "6"}])
    assert response["messages"][0]["text"] == "Unknown location (id: 99999)"


def queue_location(app):
    with app.app_context():
        return Location.query.filter_by(name="Cory").one().id


def assignment_id(app):
    with app.app_context():
        return Assignment.query.filter_by(name="Hog").one().id


def group_ticket_id(app, queue):
    """The ticket Bob makes for his group, after deleting his own."""
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    with app.app_context():
        return db.session.get(Group, queue["group"]).ticket.id


@pytest.mark.parametrize("endpoint", ["update_ticket", "update_tickets"])
def test_staff_cant_move_a_groups_ticket_away_from_its_group(app, queue, breakout_location, endpoint):
    ticket_id = group_ticket_id(app, queue)
    with app.app_context():
        before = db.session.get(Ticket, ticket_id).location_id
    update = {"id": ticket_id, "location_id": breakout_location}
    response = api(queue["staff"], endpoint, [update] if endpoint == "update_tickets" else update)
    assert response["messages"][0]["text"] == "A group's ticket stays at its group's location."
    with app.app_context():
        assert db.session.get(Ticket, ticket_id).location_id == before
    # Where it is, it can still be changed, and the group's call link reaches it.
    response = api(queue["staff"], "update_ticket", {"id": ticket_id, "location_id": str(before), "question": "9"})
    assert response["question"] == "9"
    api(queue["bob"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/later"})
    assert call_url(app, ticket_id) == "https://meet.google.com/later"


@pytest.mark.parametrize("endpoint", ["update_ticket", "update_tickets", "update_group", "update_groups"])
def test_an_update_naming_an_unknown_assignment_gets_a_warning(app, queue, endpoint):
    item = queue["group"] if "group" in endpoint else queue["bob_ticket"]
    update = {"id": item, "assignment_id": 424242, "question": "changed"}
    client = queue["staff"] if endpoint.endswith("s") else queue["bob"]
    response = api(client, endpoint, [update] if endpoint.endswith("s") else update)
    assert response["messages"][0]["text"] == "Unknown assignment (id: 424242)"
    with app.app_context():
        model = Group if "group" in endpoint else Ticket
        assert db.session.get(model, item).question != "changed"


@pytest.mark.parametrize("endpoint, kind", [("update_tickets", "ticket"), ("update_groups", "group")])
def test_a_bulk_update_naming_an_unknown_item_gets_a_warning(app, queue, endpoint, kind):
    item = queue["group"] if kind == "group" else queue["bob_ticket"]
    response = api(queue["staff"], endpoint, [{"id": item, "question": "changed"}, {"id": 999999, "question": "x"}])
    assert response["messages"][0]["text"] == f"Unknown {kind} (id: 999999)"
    with app.app_context():
        assert db.session.get(Group if kind == "group" else Ticket, item).question != "changed"


def test_a_groups_ticket_left_elsewhere_can_move_back_to_its_group(app, queue, breakout_location):
    ticket_id = group_ticket_id(app, queue)
    with app.app_context():
        home = db.session.get(Group, queue["group"]).location_id
        db.session.get(Ticket, ticket_id).location_id = breakout_location
        db.session.commit()
    response = api(queue["staff"], "update_ticket", {"id": ticket_id, "location_id": home})
    assert response["location_id"] == home
    api(queue["bob"], "update_group", {"id": queue["group"], "call-link": "meet.google.com/back"})
    assert call_url(app, ticket_id) == "https://meet.google.com/back"


@pytest.mark.parametrize("value, read", [
    (5, 5), (5.0, 5), ("5", 5), ("05", 5), (" 5 ", 5),
    (None, None), ("abc", None), (5.5, None), (True, None), ("", None), ("５", None), ([5], None),
])
def test_ids_are_read_as_numbers(value, read):
    from oh_queue.views import as_id

    assert as_id(value) == read


@pytest.mark.parametrize("endpoint", ["update_group", "update_groups"])
def test_a_group_update_naming_a_location_that_isnt_an_id_gets_an_unknown_location_warning(app, queue, endpoint):
    update = {"id": queue["group"], "location_id": None}
    client = queue["staff"] if endpoint == "update_groups" else queue["bob"]
    response = api(client, endpoint, [update] if endpoint == "update_groups" else update)
    assert response["messages"][0]["text"] == "Unknown location (id: None)"


@pytest.mark.parametrize("endpoint", ["update_ticket", "update_group"])
def test_an_assignment_id_that_isnt_a_number_gets_a_warning(app, queue, endpoint):
    item = queue["group"] if endpoint == "update_group" else queue["bob_ticket"]
    response = api(queue["bob"], endpoint, {"id": item, "assignment_id": "abc"})
    assert response["messages"][0]["text"] == "Unknown assignment (id: abc)"


@pytest.mark.parametrize("endpoint", ["update_tickets", "update_groups"])
def test_a_bulk_update_can_name_items_by_ids_sent_as_text(app, queue, endpoint):
    item = queue["group"] if endpoint == "update_groups" else queue["bob_ticket"]
    with app.app_context():
        assignment = str(Assignment.query.one().id)
    response = api(queue["staff"], endpoint, [{"id": str(item), "assignment_id": assignment, "question": "7"}])
    assert not (response or {}).get("messages"), response
    with app.app_context():
        assert db.session.get(Group if endpoint == "update_groups" else Ticket, item).question == "7"


def test_a_bulk_ticket_move_to_an_unknown_location_gets_a_warning(app, queue):
    response = api(queue["staff"], "update_tickets", [{"id": queue["bob_ticket"], "location_id": 99999}])
    assert response["messages"][0]["text"] == "Unknown location (id: 99999)"

"""What the queue sends each viewer: staff see everything; a student sees their
own tickets and groups in full, and only what the queue lists about anyone
else's; signed-out visitors see only how many tickets there are."""

import pytest

from oh_queue.models import Assignment, Group, Location, db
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
        location = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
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
    # They still see the visible locations, as the queue lists them.
    assert links["Zoom"] == ""
    assert "Old Zoom" not in links


def test_staff_see_every_location_link(app, queue):
    add_location(app, "Zoom", "https://zoom.example.edu/open", visible=True)
    add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    links = location_links(queue["staff"])
    assert (links["Zoom"], links["Old Zoom"]) == ("https://zoom.example.edu/open", "https://zoom.example.edu/hidden")


def test_students_see_visible_location_links_and_their_own(app, queue):
    add_location(app, "Zoom", "https://zoom.example.edu/open", visible=True)
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    assert "Old Zoom" not in location_links(queue["alice"])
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
    api(queue["staff"], "update_group", {"id": queue["group"], "location_id": hidden})
    assert location_links(queue["bob"])["Old Zoom"] == "https://zoom.example.edu/hidden"
    assert location_links(queue["alice"])["Old Zoom"] == ""


def test_students_cant_move_a_ticket_or_group_to_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    for name, payload in (("update_ticket", {"id": queue["bob_ticket"], "location_id": hidden}),
                          ("update_group", {"id": queue["group"], "location_id": hidden})):
        # A warning, as the create form gets, not an error that reloads the page.
        response = api(queue["bob"], name, payload)
        assert response["messages"][0]["text"] == f"Unknown location (id: {hidden})"
    assert "Old Zoom" not in location_links(queue["bob"])
    with app.app_context():
        assert db.session.get(Group, queue["group"]).location_id != hidden


def test_students_cant_open_a_ticket_or_group_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    with app.app_context():
        assignment_id = Assignment.query.one().id
    form = {"assignment_id": assignment_id, "location_id": hidden, "question": "4"}
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    for name in ("create", "create_group"):
        response = api(queue["alice"], name, form)
        assert response["messages"][0]["text"] == f"Unknown location (id: {hidden})"
    assert "Old Zoom" not in location_links(queue["alice"])


def test_students_can_keep_a_ticket_in_a_location_hidden_since(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "location_id": hidden})
    # The ticket's form sends its location along with other changes.
    response = queue["alice"].post(f"{COURSE}/api/update_ticket",
                                   json={"id": queue["alice_ticket"], "location_id": hidden, "description": "new"})
    assert response.get_json()["action"]["description"] == "new"


def test_students_cant_join_a_group_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_group", {"id": queue["group"], "location_id": hidden})
    response = api(queue["alice"], "join_group", queue["group"])
    assert response["messages"][0]["text"] == "That group's location is closed, so it can't be joined."
    assert location_links(queue["alice"])["Old Zoom"] == ""
    assert [a["user"]["name"] for a in state(queue["bob"])["groups"][0]["attendees"]] == ["Bob Student"]


def test_students_cant_join_a_group_whose_ticket_is_in_a_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    group_ticket = [t for t in state(queue["bob"])["tickets"] if t["group_id"] == queue["group"]][0]["id"]
    api(queue["staff"], "update_ticket", {"id": group_ticket, "location_id": hidden})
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


def assignment_names(client):
    return {assignment["name"] for assignment in state(client)["assignments"]}


def add_hidden_assignment(app):
    with app.app_context():
        assignment = Assignment(name="Midterm review", visible=False, course="cs61a")
        db.session.add(assignment)
        db.session.commit()
        return assignment.id


def test_hidden_assignments_and_locations_go_only_to_staff_until_used(app, queue):
    add_hidden_assignment(app)
    add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    assert "Midterm review" in assignment_names(queue["staff"])
    assert "Old Zoom" in location_links(queue["staff"])
    for viewer in ("alice", "bob", "visitor"):
        assert "Midterm review" not in assignment_names(queue[viewer])
        assert "Old Zoom" not in location_links(queue[viewer])
        assert "Hog" in assignment_names(queue[viewer])


def test_hidden_ones_used_by_live_tickets_and_groups_go_to_students_who_see_them(app, queue):
    assignment = add_hidden_assignment(app)
    location = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    # A live ticket's: the queue lists it to every student.
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "assignment_id": assignment,
                                          "location_id": location})
    for student in ("alice", "bob"):
        assert "Midterm review" in assignment_names(queue[student])
        assert "Old Zoom" in location_links(queue[student])
    # Signed-out visitors see no tickets, so get neither.
    assert "Midterm review" not in assignment_names(queue["visitor"])
    assert "Old Zoom" not in location_links(queue["visitor"])
    # Once resolved, only its student, whose page still lists it, gets them.
    api(queue["staff"], "resolve", {"ticket_ids": [queue["alice_ticket"]]})
    assert "Midterm review" in assignment_names(queue["alice"])
    assert location_links(queue["alice"])["Old Zoom"] == ""
    assert "Midterm review" not in assignment_names(queue["bob"])
    assert "Old Zoom" not in location_links(queue["bob"])


def test_hidden_ones_used_by_an_active_group_go_to_every_student(app, queue):
    assignment = add_hidden_assignment(app)
    location = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_group", {"id": queue["group"], "assignment_id": assignment, "location_id": location})
    # Every student sees the group's card.
    assert "Midterm review" in assignment_names(queue["alice"])
    assert location_links(queue["alice"])["Old Zoom"] == ""
    api(queue["staff"], "delete_group", queue["group"])
    assert "Midterm review" not in assignment_names(queue["alice"])
    assert "Old Zoom" not in location_links(queue["alice"])


def test_a_groupmates_closed_group_ticket_comes_with_its_hidden_location_and_assignment(app, queue):
    # Alice joins Bob's group, Bob asks for help, and staff move the ticket
    # somewhere hidden and resolve it, while the group stays open.
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    api(queue["bob"], "delete", [queue["bob_ticket"]])
    api(queue["alice"], "join_group", queue["group"])
    api(queue["bob"], "create_group_ticket", {"id": queue["group"]})
    group_ticket = [t for t in state(queue["bob"])["tickets"] if t["group_id"] == queue["group"]][0]["id"]
    assignment = add_hidden_assignment(app)
    location = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_ticket", {"id": group_ticket, "assignment_id": assignment, "location_id": location})
    api(queue["staff"], "resolve", {"ticket_ids": [group_ticket]})
    # Alice can open the ticket's page, so she gets the names it shows.
    response = queue["alice"].post(COURSE + "/api/connect", json={"url": f"http://localhost/tickets/{group_ticket}/"})
    sent = {key: value for _, s in response.get_json()["updates"] for key, value in s.items()}
    assert group_ticket in {t["id"] for t in sent["tickets"]}
    assert "Midterm review" in {a["name"] for a in sent["assignments"]}
    assert "Old Zoom" in {loc["name"] for loc in sent["locations"]}
    # Carol, who isn't in the group, doesn't.
    carol = app.test_client()
    log_in(carol, "carol@example.edu", "Carol Student", is_staff=False)
    assert "Midterm review" not in assignment_names(carol)
    assert "Old Zoom" not in location_links(carol)


def test_a_closed_group_someone_is_still_in_comes_with_its_hidden_location(app, queue):
    hidden = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    add_present_group(app, "bob@example.edu", hidden, "resolved")
    assert location_links(queue["bob"])["Old Zoom"] == ""
    assert "Old Zoom" not in location_links(queue["alice"])


def test_students_cant_put_a_ticket_or_group_under_a_hidden_assignment(app, queue):
    hidden = add_hidden_assignment(app)
    for name, payload in (("update_ticket", {"id": queue["bob_ticket"], "assignment_id": hidden}),
                          ("update_group", {"id": queue["group"], "assignment_id": hidden})):
        response = api(queue["bob"], name, payload)
        assert response["messages"][0]["text"] == f"Unknown assignment (id: {hidden})"
    with app.app_context():
        location_id = Location.query.filter_by(name="Cory").one().id
    api(queue["alice"], "delete", [queue["alice_ticket"]])
    for name in ("create", "create_group"):
        response = api(queue["alice"], name, {"assignment_id": hidden, "location_id": location_id, "question": "4"})
        assert response["messages"][0]["text"] == f"Unknown assignment (id: {hidden})"
    assert "Midterm review" not in assignment_names(queue["alice"])
    assert "Midterm review" not in assignment_names(queue["bob"])


def test_students_can_keep_a_ticket_under_an_assignment_hidden_since(app, queue):
    hidden = add_hidden_assignment(app)
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "assignment_id": hidden})
    # The ticket's form sends its assignment along with its question.
    response = api(queue["alice"], "update_ticket", {"id": queue["alice_ticket"], "assignment_id": hidden,
                                                     "question": "new"})
    assert response["question"] == "new"


def test_the_tickets_sent_come_with_their_assignments_and_locations(app, queue, monkeypatch):
    # As when a ticket changes between being read and its assignments being
    # looked up: whatever is sent has its names.
    from oh_queue import views

    assignment = add_hidden_assignment(app)
    location = add_location(app, "Old Zoom", "https://zoom.example.edu/hidden", visible=False)
    api(queue["staff"], "update_ticket", {"id": queue["alice_ticket"], "assignment_id": assignment,
                                          "location_id": location})
    monkeypatch.setattr(views, "ids_in_use", lambda: (set(), set()))
    assert "Midterm review" in assignment_names(queue["bob"])
    assert location_links(queue["bob"])["Old Zoom"] == ""

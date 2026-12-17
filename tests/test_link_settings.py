"""Students' call and document links are saved only where the request form asks
for them: in online locations, and, for tickets, as the location (for the call
link) and the course (for the document link) allow."""

import pytest

from oh_queue.models import Assignment, Group, Location, Ticket, db
from tests.conftest import COURSE, log_in

CALL, DOC = "https://meet.google.com/abc", "https://docs.google.com/abc"


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


@pytest.fixture()
def course(app):
    """A TA, a student, an assignment, and three locations: in person, online
    with no link of its own, and online where helpers give the call link."""
    staff, student = app.test_client(), app.test_client()
    log_in(staff, "ta@example.edu", "TA Person", is_staff=True)
    log_in(student, "alice@example.edu", "Alice Student", is_staff=False)
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        cory = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        zoom = Location(name="Zoom", visible=True, online=True, link="", course="cs61a")
        online = Location(name="Online", visible=True, online=True, link="", asks_call_link=False,
                          course="cs61a")
        db.session.add_all([assignment, cory, zoom, online])
        db.session.commit()
        ids = {"assignment": assignment.id, "Cory": cory.id, "Zoom": zoom.id, "Online": online.id}
    return {"staff": staff, "student": student, "ids": ids}


def set_config(course, **settings):
    for key, value in settings.items():
        api(course["staff"], "update_config", {"key": key, "value": value})


def asks_call_link(course, location, asks):
    """Sets whether location asks students for a call link, as the Locations page does."""
    response = api(course["staff"], "update_location", {"id": course["ids"][location], "asks_call_link": asks})
    assert "messages" not in response, response


def request_help(app, course, location):
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"][location],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    response = api(course["student"], "create", form)
    assert "messages" not in response, response
    with app.app_context():
        ticket = Ticket.query.one()
        return ticket.call_url, ticket.doc_url


@pytest.mark.parametrize("call", [False, True])
@pytest.mark.parametrize("doc", ["false", "true"])
def test_tickets_in_online_locations_get_the_links_their_settings_allow(app, course, call, doc):
    asks_call_link(course, "Zoom", call)
    set_config(course, students_set_online_doc=doc)
    assert request_help(app, course, "Zoom") == (CALL if call else "", DOC if doc == "true" else "")


def test_online_locations_ask_for_a_call_link_until_told_not_to(app):
    with app.app_context():
        location = Location(name="Zoom", online=True, link="", course="cs61a")
        db.session.add(location)
        db.session.commit()
        assert location.asks_call_link


def test_tickets_in_person_get_no_links(app, course):
    set_config(course, students_set_online_doc="true")
    assert request_help(app, course, "Cory") == ("", "")


@pytest.mark.parametrize("location, links", [("Zoom", (CALL, DOC)), ("Cory", ("", ""))])
def test_groups_get_links_only_in_online_locations(app, course, location, links):
    # Party mode's form asks for both links in online locations, whatever the settings.
    asks_call_link(course, "Zoom", False)
    set_config(course, party_enabled="true", students_set_online_doc="false")
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"][location],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    response = api(course["student"], "create_group", form)
    assert "messages" not in response, response
    with app.app_context():
        group = Group.query.one()
        assert (group.call_url, group.doc_url) == links


def test_a_ticket_moved_keeps_only_the_links_it_could_have_been_made_with(app, course):
    set_config(course, students_set_online_doc="true")
    request_help(app, course, "Zoom")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    # To a location that isn't asking students for a call link.
    api(course["student"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == ("", DOC)
    # In person, by staff: no links.
    api(course["staff"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Cory"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == ("", "")


def test_a_ticket_edited_where_it_is_keeps_its_links(app, course):
    asks_call_link(course, "Online", True)
    set_config(course, students_set_online_doc="true")
    request_help(app, course, "Online")
    asks_call_link(course, "Online", False)
    set_config(course, students_set_online_doc="false")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    api(course["student"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"],
                                             "description": "new"})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == (CALL, DOC)


def message(response):
    """The warning a request was answered with, or None."""
    messages = (response or {}).get("messages")
    return messages[0]["text"] if messages else None


def test_a_call_link_sent_where_none_is_asked_for_is_refused(app, course):
    set_config(course, students_set_online_doc="false", party_enabled="true")
    request_help(app, course, "Online")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    # Not asked for, so it may be left empty, but not set.
    assert message(api(course["student"], "update_ticket", {"id": ticket_id, "call-link": ""})) is None
    response = api(course["student"], "update_ticket", {"id": ticket_id, "call-link": CALL})
    assert message(response) == "This location doesn't take a call link."
    with app.app_context():
        assert not Ticket.query.one().call_url
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"]["Cory"], "question": "q"}
    api(course["staff"], "create_group", form)
    with app.app_context():
        group_id = Group.query.one().id
    response = api(course["staff"], "update_group", {"id": group_id, "call-link": CALL})
    assert message(response) == "This location doesn't take a call link."
    with app.app_context():
        assert not Group.query.one().call_url


def group_ticket(app, course, location):
    """A group's ticket at location, made by its student, with both links."""
    set_config(course, party_enabled="true", is_queue_open="true")
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"][location],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    api(course["student"], "create_group", form)
    with app.app_context():
        group_id = Group.query.one().id
    assert message(api(course["student"], "create_group_ticket", {"id": group_id})) is None
    with app.app_context():
        return Ticket.query.one().id


def test_a_groups_ticket_keeps_the_groups_links_whatever_the_settings_say_now(app, course):
    ticket_id = group_ticket(app, course, "Zoom")
    asks_call_link(course, "Zoom", False)
    set_config(course, students_set_online_doc="false")
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == (CALL, DOC)
    # Staff can change its call link where it is.
    new = "https://meet.google.com/new"
    assert message(api(course["staff"], "update_ticket", {"id": ticket_id, "call-link": new})) is None
    with app.app_context():
        assert Ticket.query.one().call_url == new


def test_a_ticket_moved_between_online_locations_keeps_its_document_link(app, course):
    asks_call_link(course, "Online", True)
    set_config(course, students_set_online_doc="true")
    request_help(app, course, "Zoom")
    set_config(course, students_set_online_doc="false")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    api(course["student"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == (CALL, DOC)


def test_a_group_needs_a_call_link_where_it_is_how_helpers_join(app, course):
    # Online with no link of its own, the call link is how helpers join a
    # group, whatever the location asks of tickets.
    asks_call_link(course, "Online", False)
    set_config(course, party_enabled="true")
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"]["Online"], "question": "q"}
    assert message(api(course["student"], "create_group", form)) == "You must fill out all the fields"
    form["call-link"] = CALL
    assert message(api(course["student"], "create_group", form)) is None

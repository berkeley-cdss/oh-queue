"""Students' call and document links are saved only where the request form asks
for them: in online locations, and, for tickets, as the Online Setup settings
allow."""

import pytest

from oh_queue.models import Assignment, Group, Location, Ticket, db
from tests.conftest import COURSE, log_in

CALL, DOC = "https://meet.google.com/abc", "https://docs.google.com/abc"


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


@pytest.fixture()
def course(app):
    """A TA, a student, an assignment, and three locations: in person, online
    with no link of its own, and the course's Online location."""
    staff, student = app.test_client(), app.test_client()
    log_in(staff, "ta@example.edu", "TA Person", is_staff=True)
    log_in(student, "alice@example.edu", "Alice Student", is_staff=False)
    api(staff, "update_config", {"key": "online_active", "value": "true"})
    # Connecting makes the Online location.
    staff.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        cory = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        zoom = Location(name="Zoom", visible=True, online=True, link="", course="cs61a")
        db.session.add_all([assignment, cory, zoom])
        db.session.commit()
        online = Location.query.filter_by(name="Online").one()
        assert online.online and online.visible
        ids = {"assignment": assignment.id, "Cory": cory.id, "Zoom": zoom.id, "Online": online.id}
    return {"staff": staff, "student": student, "ids": ids}


def set_config(course, **settings):
    for key, value in settings.items():
        api(course["staff"], "update_config", {"key": key, "value": value})


def request_help(app, course, location):
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"][location],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    response = api(course["student"], "create", form)
    assert "messages" not in response, response
    with app.app_context():
        ticket = Ticket.query.one()
        return ticket.call_url, ticket.doc_url


@pytest.mark.parametrize("call, doc", [("false", "false"), ("true", "false"), ("false", "true"), ("true", "true")])
def test_tickets_in_the_online_location_get_the_links_its_settings_allow(app, course, call, doc):
    set_config(course, students_set_online_link=call, students_set_online_doc=doc)
    assert request_help(app, course, "Online") == (CALL if call == "true" else "", DOC if doc == "true" else "")


@pytest.mark.parametrize("doc", ["false", "true"])
def test_tickets_in_other_online_locations_always_get_a_call_link(app, course, doc):
    set_config(course, students_set_online_link="false", students_set_online_doc=doc)
    assert request_help(app, course, "Zoom") == (CALL, DOC if doc == "true" else "")


def test_tickets_in_person_get_no_links(app, course):
    set_config(course, students_set_online_link="true", students_set_online_doc="true")
    assert request_help(app, course, "Cory") == ("", "")


@pytest.mark.parametrize("location, links", [("Zoom", (CALL, DOC)), ("Cory", ("", ""))])
def test_groups_get_links_only_in_online_locations(app, course, location, links):
    # Party mode's form asks for both links in online locations, whatever the settings.
    set_config(course, party_enabled="true", students_set_online_link="false", students_set_online_doc="false")
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"][location],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    response = api(course["student"], "create_group", form)
    assert "messages" not in response, response
    with app.app_context():
        group = Group.query.one()
        assert (group.call_url, group.doc_url) == links


def test_a_ticket_moved_keeps_only_the_links_it_could_have_been_made_with(app, course):
    set_config(course, students_set_online_link="false", students_set_online_doc="true")
    request_help(app, course, "Zoom")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    # To the Online location, which isn't asking students for a call link.
    api(course["student"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == ("", DOC)
    # In person, by staff: no links.
    api(course["staff"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Cory"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == ("", "")


def test_a_group_moved_in_person_loses_its_links(app, course):
    set_config(course, party_enabled="true")
    form = {"assignment_id": course["ids"]["assignment"], "location_id": course["ids"]["Zoom"],
            "question": "q", "call-link": CALL, "doc-link": DOC}
    api(course["student"], "create_group", form)
    with app.app_context():
        group_id = Group.query.one().id
    api(course["student"], "update_group", {"id": group_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Group.query.one().call_url, Group.query.one().doc_url) == (CALL, DOC)
    api(course["student"], "update_group", {"id": group_id, "location_id": course["ids"]["Cory"]})
    with app.app_context():
        assert (Group.query.one().call_url, Group.query.one().doc_url) == ("", "")


def test_a_ticket_edited_where_it_is_keeps_its_links(app, course):
    set_config(course, students_set_online_link="true", students_set_online_doc="true")
    request_help(app, course, "Online")
    set_config(course, students_set_online_link="false", students_set_online_doc="false")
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
    set_config(course, students_set_online_link="false", students_set_online_doc="false", party_enabled="true")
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


def test_a_groups_ticket_keeps_the_groups_links_in_any_online_location(app, course):
    ticket_id = group_ticket(app, course, "Zoom")
    set_config(course, students_set_online_link="false", students_set_online_doc="false")
    api(course["staff"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == (CALL, DOC)
    # Staff can change its call link there.
    new = "https://meet.google.com/new"
    assert message(api(course["staff"], "update_ticket", {"id": ticket_id, "call-link": new})) is None
    with app.app_context():
        assert Ticket.query.one().call_url == new


def test_a_ticket_moved_between_online_locations_keeps_its_document_link(app, course):
    set_config(course, students_set_online_link="true", students_set_online_doc="true")
    request_help(app, course, "Zoom")
    set_config(course, students_set_online_doc="false")
    with app.app_context():
        ticket_id = Ticket.query.one().id
    api(course["student"], "update_ticket", {"id": ticket_id, "location_id": course["ids"]["Online"]})
    with app.app_context():
        assert (Ticket.query.one().call_url, Ticket.query.one().doc_url) == (CALL, DOC)

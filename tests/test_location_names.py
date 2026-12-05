"""Staff can't name a location "Online": the course's Online location is found
by that name, so a second one would be taken for it."""

import pytest

from oh_queue.models import Location, db
from tests.conftest import COURSE, log_in

REFUSED = "Online is the course's own online location: choose another name."


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def warning(response):
    messages = (response or {}).get("messages")
    return messages[0]["text"] if messages else None


@pytest.fixture()
def staff(app):
    """A TA, with the course's Online location and an in-person one."""
    client = app.test_client()
    log_in(client, "ta@example.edu", "TA Person", is_staff=True)
    # Connecting makes the Online location.
    client.post(COURSE + "/api/connect", json={"url": "http://localhost/"})
    with app.app_context():
        cory = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        db.session.add(cory)
        db.session.commit()
        online = Location.query.filter_by(name="Online").one()
        return {"client": client, "Cory": cory.id, "Online": online.id}


def names(app):
    with app.app_context():
        return sorted(location.name for location in Location.query.all())


@pytest.mark.parametrize("name", ["Online", "online", " Online ", "ONLINE\t"])
def test_a_new_location_cant_be_called_online(app, staff, name):
    assert warning(api(staff["client"], "add_location", {"name": name})) == REFUSED
    assert names(app) == ["Cory", "Online"]


@pytest.mark.parametrize("name", ["Online", "online", " Online "])
def test_a_location_cant_be_renamed_online(app, staff, name):
    response = api(staff["client"], "update_location", {"id": staff["Cory"], "name": name, "online": True})
    assert warning(response) == REFUSED
    with app.app_context():
        cory = db.session.get(Location, staff["Cory"])
        assert (cory.name, cory.online) == ("Cory", False)


def test_the_online_location_cant_be_changed_from_the_locations_page(app, staff):
    response = api(staff["client"], "update_location", {"id": staff["Online"], "name": "Zoom", "link": "zoom.us/x"})
    assert warning(response) == "The Online location can't be changed here."
    with app.app_context():
        online = db.session.get(Location, staff["Online"])
        assert (online.name, online.link) == ("Online", "")


def test_other_names_with_online_in_them_are_fine(app, staff):
    assert warning(api(staff["client"], "add_location", {"name": "Online (Zoom)"})) is None
    assert warning(api(staff["client"], "update_location", {"id": staff["Cory"], "name": "Cory online"})) is None
    assert names(app) == ["Cory online", "Online", "Online (Zoom)"]

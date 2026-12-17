"""A location named Online is an ordinary location: the course's own Online
location, which the queue made and staff couldn't change, became one."""

from oh_queue.models import Location, db
from tests.conftest import COURSE, log_in


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def warning(response):
    messages = (response or {}).get("messages")
    return messages[0]["text"] if messages else None


def test_a_location_named_online_can_be_made_and_changed(app):
    client = app.test_client()
    log_in(client, "ta@example.edu", "TA Person", is_staff=True)
    assert warning(api(client, "add_location", {"name": "Online"})) is None
    with app.app_context():
        location_id = Location.query.filter_by(name="Online").one().id
    response = api(client, "update_location", {"id": location_id, "name": "Zoom", "link": "zoom.us/x",
                                               "asks_call_link": False, "visible": True})
    assert warning(response) is None
    with app.app_context():
        location = db.session.get(Location, location_id)
        assert (location.name, location.link, location.online, location.asks_call_link, location.visible) == \
            ("Zoom", "https://zoom.us/x", True, False, True)


def test_loading_the_queue_makes_no_location(app):
    client = app.test_client()
    log_in(client, "ta@example.edu", "TA Person", is_staff=True)
    assert client.post(COURSE + "/api/connect", json={"url": "http://localhost/"}).status_code == 200
    with app.app_context():
        assert Location.query.count() == 0

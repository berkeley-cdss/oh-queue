"""New assignments are visible to students straight away. New locations start
hidden, so staff can add a link or mark them online before students see them."""

from oh_queue.models import Assignment, Location
from tests.conftest import COURSE, log_in


def test_new_assignments_start_visible_and_new_locations_hidden(app):
    client = app.test_client()
    log_in(client, "ta@example.edu", "TA Person", is_staff=True)
    for name in ("add_assignment", "add_location"):
        client.post(f"{COURSE}/api/{name}", json={"name": "Lab 1"})
    with app.app_context():
        assert Assignment.query.filter_by(name="Lab 1").one().visible is True
        assert Location.query.filter_by(name="Lab 1").one().visible is False

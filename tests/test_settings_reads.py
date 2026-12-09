"""A request reads its course's settings once, however many it checks, and a
saved setting is what the rest of the request sees."""

from tests.conftest import COURSE
from tests.test_chat_loading import connect, statements
from tests.test_ticket_permissions import api, people, ticket_of  # noqa: F401 (a fixture)


def settings_reads(run):
    return [s for s in run if s.lstrip().upper().startswith("SELECT") and "FROM config_entries" in s]


def test_making_a_ticket_reads_the_settings_once(app, people):  # noqa: F811
    with statements(app) as run:
        api(people["alice"], "create", {**people["ids"], "question": "1", "description": ""})
    assert len(settings_reads(run)) == 1


def test_putting_tickets_on_hold_reads_the_settings_once(app, people):  # noqa: F811
    tickets = [ticket_of(people, student) for student in ("alice", "bob", "carol")]
    api(people["staff"], "assign", tickets)
    with statements(app) as run:
        api(people["staff"], "juggle", {"ticket_ids": tickets})
    assert len(settings_reads(run)) == 1


def test_a_poll_reads_the_settings_once(app, people):  # noqa: F811
    connect(people["staff"])
    with statements(app) as run:
        connect(people["staff"])
    assert len(settings_reads(run)) == 1


def test_a_saved_setting_is_what_the_rest_of_the_request_sees(app, people):  # noqa: F811
    # Read before the save (the online location's visibility), then sent back after it.
    with statements(app) as run:
        response = people["staff"].post(f"{COURSE}/api/update_config", json={"key": "welcome", "value": "Hi"})
    # The locked read, and no more: not one per setting after the commit.
    assert len(settings_reads(run)) == 1
    assert response.get_json()["action"]["welcome"] == "Hi"
    updates = {key: value for _, state in response.get_json()["updates"] for key, value in state.items()}
    assert updates["config"]["welcome"] == "Hi"
    assert connect(people["alice"])["config"]["welcome"] == "Hi"


def test_a_closed_queue_still_refuses_tickets(app, people):  # noqa: F811
    api(people["staff"], "update_config", {"key": "is_queue_open", "value": "false"})
    refused = api(people["alice"], "create", {**people["ids"], "question": "1", "description": ""})
    assert "The queue is closed" in str(refused)


def test_each_request_reads_the_settings_again_in_a_shared_app_context(app, people):  # noqa: F811
    # A request in an app context that's already open, as in a test or a
    # shell, shares its g: the settings aren't kept from one request to the next.
    from oh_queue.models import ConfigEntry, db

    with app.app_context():
        assert connect(people["staff"])["config"]["welcome"] != "Changed"
        ConfigEntry.query.filter_by(course="cs61a", key="welcome").one().value = "Changed"
        db.session.commit()
        assert connect(people["staff"])["config"]["welcome"] == "Changed"

"""Answers say when, by the database's clock, a poll began reading and an
action's changes were saved, so the page can tell whether a poll's state is
older than an action it already showed (src/socket.js)."""

from tests.conftest import COURSE
from tests.test_ticket_permissions import people, ticket_of  # noqa: F401 (a fixture)


def answer(client, endpoint, payload):
    return client.post(f"{COURSE}/api/{endpoint}", json=payload).get_json()


def test_a_poll_says_when_it_began_reading(app, people):  # noqa: F811
    polled = answer(people["staff"], "connect", {"url": "http://localhost/"})
    assert isinstance(polled["read_from"], float)
    assert "saved_at" not in polled


def test_an_action_says_when_it_was_saved_after_an_earlier_poll(app, people):  # noqa: F811
    ticket = ticket_of(people, "alice")
    polled = answer(people["staff"], "connect", {"url": "http://localhost/"})
    assigned = answer(people["staff"], "assign", [ticket])
    assert assigned["updates"]
    assert assigned["saved_at"] >= polled["read_from"]
    assert "read_from" not in assigned
    # And a poll after it began reading after it was saved.
    assert answer(people["staff"], "connect", {"url": "http://localhost/"})["read_from"] >= assigned["saved_at"]


def test_an_answer_that_changes_nothing_says_neither(app, people):  # noqa: F811
    ticket = ticket_of(people, "alice")
    loaded = answer(people["staff"], "load_ticket", ticket)
    assert loaded["updates"] == []
    assert "saved_at" not in loaded and "read_from" not in loaded

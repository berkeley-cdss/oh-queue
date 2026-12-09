"""Answers say when, by the database's clock, a poll or a load began reading
and an action's changes were saved, so the page can tell whether a poll's state is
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


def test_loading_a_ticket_or_group_says_when_it_began_reading(app, people):  # noqa: F811
    ticket = ticket_of(people, "alice")
    assigned = answer(people["staff"], "assign", [ticket])
    loaded = answer(people["staff"], "load_ticket", ticket)
    assert loaded["updates"] == []
    assert loaded["read_from"] >= assigned["saved_at"]
    assert "saved_at" not in loaded
    polled = answer(people["staff"], "connect", {"url": "http://localhost/"})
    assert polled["read_from"] >= loaded["read_from"]
    # Read even when there's no such group, which the page shows as missing.
    assert isinstance(answer(people["staff"], "load_group", 999999)["read_from"], float)


def test_an_answer_that_reads_and_changes_nothing_says_neither(app, people):  # noqa: F811
    listed = answer(people["staff"], "list_users", {})
    assert listed["updates"] == []
    assert "saved_at" not in listed and "read_from" not in listed

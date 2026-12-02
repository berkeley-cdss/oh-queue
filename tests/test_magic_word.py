"""Wrong magic words are limited per person in each course, so a script can't try codes until one works."""

import time
import zlib

import pytest

from oh_queue.models import Assignment, Location, Offering, Ticket, db
from oh_queue.views import MAGIC_WORD_FAILURE_LIMIT, MAGIC_WORD_FAILURE_WINDOW, wait_text
from tests.conftest import COURSE, canvas_sign_in, log_in, role


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def warning(response):
    return " ".join(m["text"] for m in (response or {}).get("messages", []))


@pytest.fixture()
def people(app):
    staff, alice, bob = app.test_client(), app.test_client(), app.test_client()
    log_in(staff, "ta@example.edu", "TA Person", is_staff=True)
    log_in(alice, "alice@example.edu", "Alice Student", is_staff=False)
    log_in(bob, "bob@example.edu", "Bob Student", is_staff=False)
    with app.app_context():
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        location = Location(name="Cory", visible=True, online=False, link="", course="cs61a")
        db.session.add_all([assignment, location])
        db.session.commit()
        ids = {"assignment_id": assignment.id, "location_id": location.id, "question": "1", "description": ""}
    api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"})
    api(staff, "update_config", {"key": "queue_magic_word_data", "value": "oski"})
    return {"staff": staff, "alice": alice, "bob": bob, "ids": ids}


def create(people, who, magic_word):
    return api(people[who], "create", {**people["ids"], "magic_word": magic_word})


def created(response):
    """Whether create made the ticket: refusals also redirect, but with a message."""
    return "redirect" in response and not warning(response)


def tickets(app):
    with app.app_context():
        return Ticket.query.count()


def test_wrong_magic_words_are_limited(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        assert warning(create(people, "alice", "wrong")) == "Invalid magic_word"
    # Even the right word is refused until the oldest wrong one is 15 minutes old.
    assert warning(create(people, "alice", "oski")) == "Too many wrong magic words. Try again in 15 minutes."
    assert tickets(app) == 0
    # Other students aren't held up.
    assert created(create(people, "bob", "oski"))
    assert tickets(app) == 1


def test_people_can_try_again_after_the_window(app, people, monkeypatch):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    later = time.monotonic() + MAGIC_WORD_FAILURE_WINDOW + 1
    monkeypatch.setattr(time, "monotonic", lambda: later)
    assert created(create(people, "alice", "oski"))
    assert tickets(app) == 1


def test_the_right_magic_word_works_until_the_limit(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT - 1):
        create(people, "alice", "wrong")
    assert created(create(people, "alice", "oski"))
    assert tickets(app) == 1


@pytest.mark.parametrize("missing", [None, ""])
def test_no_magic_word_isnt_counted(app, people, missing):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT + 1):
        assert warning(create(people, "alice", missing)) == "Invalid magic_word"
    assert created(create(people, "alice", "oski"))


def test_timed_numeric_codes_are_limited(app, people):
    api(people["staff"], "update_config", {"key": "queue_magic_word_mode", "value": "timed_numeric"})
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        # Never one of the codes, which are all digits.
        assert warning(create(people, "alice", "wrong")) == "Invalid magic_word"
    assert "Too many wrong magic words" in warning(create(people, "alice", "wrong"))


@pytest.mark.parametrize("seconds, text", [
    (1, "1 second"), (45, "45 seconds"), (60, "1 minute"), (61, "2 minutes"), (900, "15 minutes"),
])
def test_wait_text(seconds, text):
    assert wait_text(seconds) == text


def test_changing_the_magic_word_lets_everyone_try_again(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    api(people["staff"], "update_config", {"key": "queue_magic_word_data", "value": "bear"})
    assert created(create(people, "alice", "bear"))


def test_other_settings_dont_let_people_try_again(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    api(people["staff"], "update_config", {"key": "is_queue_open", "value": "true"})
    assert "Too many wrong magic words" in warning(create(people, "alice", "oski"))


def test_each_course_counts_its_own_wrong_words(app, people):
    """Alice is also in Data 8, whose magic word is unrelated to CS 61A's."""
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    with app.app_context():
        db.session.add(Offering(canvas_id=202, key="202", name="DATA C8 - LEC 001", code="DATA C8"))
        db.session.commit()
    data8 = app.test_client()
    canvas_sign_in(data8, "alice@example.edu", {"101": role(is_student=True), "202": role(is_student=True)},
                   canvas_user_id=zlib.crc32(b"alice@example.edu"))
    assert data8.get("/offerings/202/").status_code == 200
    with app.app_context():
        db.session.add_all([Assignment(name="Lab 1", visible=True, course="202"),
                            Location(name="Moffitt", visible=True, online=False, link="", course="202")])
        db.session.commit()
        ids = {"assignment_id": Assignment.query.filter_by(course="202").one().id,
               "location_id": Location.query.filter_by(course="202").one().id}
    response = data8.post("/offerings/202/api/create", json={**ids, "question": "1", "description": ""})
    assert created(response.get_json()["action"])
    # Still limited in CS 61A.
    assert "Too many wrong magic words" in warning(create(people, "alice", "oski"))

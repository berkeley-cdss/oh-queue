"""Wrong magic words are limited per person in each course, so a script can't try codes until one works."""

import datetime
import zlib

import pytest

from oh_queue import views
from oh_queue.models import Assignment, Location, MagicWordFailure, Offering, Ticket, User, db, utcnow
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
    api(staff, "update_config", {"keys": ["queue_magic_word_mode", "queue_magic_word_data"],
                                 "values": ["text", "oski"]})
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


def failures(app):
    with app.app_context():
        return MagicWordFailure.query.count()


def age_failures(app):
    """Move every wrong word back to just before the window."""
    with app.app_context():
        for failure in MagicWordFailure.query:
            failure.time -= MAGIC_WORD_FAILURE_WINDOW + datetime.timedelta(seconds=1)
        db.session.commit()


def test_people_can_try_again_after_the_window(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    age_failures(app)
    assert created(create(people, "alice", "oski"))
    assert tickets(app) == 1


def test_old_wrong_words_are_deleted(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    age_failures(app)
    # Anyone's next guess deletes everyone's old ones.
    create(people, "bob", "wrong")
    assert failures(app) == 1


def test_only_wrong_words_are_kept(app, people):
    create(people, "alice", "wrong")
    create(people, "alice", "oski")
    assert failures(app) == 1
    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "bob", "wrong")
    # Refused while limited, without counting again.
    create(people, "bob", "wrong")
    assert failures(app) == 1 + MAGIC_WORD_FAILURE_LIMIT


def test_a_magic_word_counts_while_its_checked(app, people, monkeypatch):
    """So requests sent at once see each other's guesses, and no more than the
    limit of them are checked."""
    counted = []

    def check(magic_word, mode):
        counted.append(MagicWordFailure.query.count())
        return magic_word == "oski"

    monkeypatch.setattr(views, "check_magic_word", check)
    assert created(create(people, "alice", "oski"))
    assert counted == [1]
    assert failures(app) == 0


def test_requests_past_the_limit_arent_checked(app, people, monkeypatch):
    """A request that sees, once its own guess is counted, that the limit's
    worth of others are already being checked is refused without checking."""
    for _ in range(MAGIC_WORD_FAILURE_LIMIT - 1):
        create(people, "alice", "wrong")
    real_retry_after = views.magic_word_retry_after

    def retry_after(now, attempt=None):
        if attempt is not None:
            # Another request's guess, committed between this one's two checks.
            with app.app_context():
                db.session.add(MagicWordFailure(course=attempt.course, user_id=attempt.user_id, time=now))
                db.session.commit()
        return real_retry_after(now, attempt)

    monkeypatch.setattr(views, "magic_word_retry_after", retry_after)
    monkeypatch.setattr(views, "check_magic_word", lambda magic_word, mode: pytest.fail("checked past the limit"))
    assert "Too many wrong magic words" in warning(create(people, "alice", "oski"))
    assert failures(app) == MAGIC_WORD_FAILURE_LIMIT


def test_the_wait_is_never_longer_than_the_window(app, people):
    """Guesses from requests sent at once can be a moment newer than this one's."""
    with app.app_context():
        alice = User.query.filter_by(email="alice@example.edu").one()
        soon = utcnow() + datetime.timedelta(seconds=2)
        db.session.add_all([MagicWordFailure(course="cs61a", user_id=alice.id, time=soon)
                            for _ in range(MAGIC_WORD_FAILURE_LIMIT)])
        db.session.commit()
    assert warning(create(people, "alice", "oski")) == "Too many wrong magic words. Try again in 15 minutes."


def test_the_right_magic_word_works_until_the_limit(app, people):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT - 1):
        create(people, "alice", "wrong")
    assert created(create(people, "alice", "oski"))
    assert tickets(app) == 1


@pytest.mark.parametrize("magic_word", ["oski ", " oski", "\toski\n"])
def test_spaces_around_the_magic_word_dont_matter(app, people, magic_word):
    assert created(create(people, "alice", magic_word))


def test_spaces_saved_around_the_magic_word_dont_matter(app, people):
    api(people["staff"], "update_config", {"keys": ["queue_magic_word_data"], "values": ["oski "]})
    assert created(create(people, "alice", "oski"))


@pytest.mark.parametrize("missing", [None, "", "  "])
def test_no_magic_word_isnt_counted(app, people, missing):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT + 1):
        assert warning(create(people, "alice", missing)) == views.MISSING_MAGIC_WORD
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


def test_wrong_words_dont_matter_once_theres_no_magic_word(app, people):
    """Even if the mode is set to none without the wrong words being forgotten."""
    from oh_queue.models import ConfigEntry

    for _ in range(MAGIC_WORD_FAILURE_LIMIT):
        create(people, "alice", "wrong")
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="queue_magic_word_mode").one().value = "none"
        db.session.commit()
    assert created(create(people, "alice", None))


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


# Party mode: making or joining a group needs the magic word, as making a ticket does.


@pytest.fixture()
def party(app, people):
    api(people["staff"], "update_config", {"key": "party_enabled", "value": "true"})
    response = api(people["alice"], "create_group", {**people["ids"], "magic_word": "oski"})
    assert "messages" not in response, response
    with app.app_context():
        from oh_queue.models import Group

        people["group"] = Group.query.one().id
    return people


def members(app, group_id):
    from oh_queue.models import Group, GroupAttendanceStatus

    with app.app_context():
        group = db.session.get(Group, group_id)
        return {a.user.email for a in group.attendees
                if a.group_attendance_status == GroupAttendanceStatus.present}


@pytest.mark.parametrize("magic_word, message", [(None, views.MISSING_MAGIC_WORD), ("", views.MISSING_MAGIC_WORD),
                                                 ("wrong", "Invalid magic_word")])
def test_making_a_group_needs_the_magic_word(app, party, magic_word, message):
    response = api(party["bob"], "create_group", {**party["ids"], "magic_word": magic_word})
    assert warning(response) == message
    with app.app_context():
        from oh_queue.models import Group

        assert Group.query.count() == 1


@pytest.mark.parametrize("payload, message", [
    # A bare id, as pages opened before this change send.
    (lambda g: g, views.MISSING_MAGIC_WORD),
    (lambda g: {"id": g}, views.MISSING_MAGIC_WORD),
    (lambda g: {"id": g, "magic_word": "wrong"}, "Invalid magic_word"),
])
def test_joining_a_group_needs_the_magic_word(app, party, payload, message):
    assert warning(api(party["bob"], "join_group", payload(party["group"]))) == message
    assert members(app, party["group"]) == {"alice@example.edu"}
    response = api(party["bob"], "join_group", {"id": party["group"], "magic_word": "oski"})
    assert not warning(response)
    assert members(app, party["group"]) == {"alice@example.edu", "bob@example.edu"}


def test_wrong_magic_words_for_groups_count_toward_the_same_limit(app, party):
    for _ in range(MAGIC_WORD_FAILURE_LIMIT - 1):
        api(party["bob"], "join_group", {"id": party["group"], "magic_word": "wrong"})
    api(party["bob"], "create_group", {**party["ids"], "magic_word": "wrong"})
    assert warning(create(party, "bob", "oski")).startswith("Too many wrong magic words.")
    assert warning(api(party["bob"], "join_group", {"id": party["group"], "magic_word": "oski"})).startswith(
        "Too many wrong magic words.")


def test_members_need_no_magic_word_for_their_groups_ticket(app, party):
    assert not warning(api(party["alice"], "create_group_ticket", {"id": party["group"]}))
    assert tickets(app) == 1


def test_groups_cant_be_joined_or_ask_for_help_once_party_mode_is_off(app, party):
    api(party["staff"], "update_config", {"key": "party_enabled", "value": "false"})
    response = api(party["bob"], "join_group", {"id": party["group"], "magic_word": "oski"})
    assert warning(response) == "Party mode is not enabled."
    assert warning(api(party["alice"], "create_group_ticket", {"id": party["group"]})) == "Party mode is not enabled."
    assert tickets(app) == 0


def test_staff_can_join_groups_once_party_mode_is_off(app, party):
    api(party["staff"], "update_config", {"key": "party_enabled", "value": "false"})
    assert not warning(api(party["staff"], "join_group", {"id": party["group"]}))
    assert "ta@example.edu" in members(app, party["group"])


def test_groups_cant_be_made_once_party_mode_is_off(app, party):
    api(party["staff"], "update_config", {"key": "party_enabled", "value": "false"})
    response = api(party["bob"], "create_group", {**party["ids"], "magic_word": "oski"})
    assert warning(response) == "Party mode is not enabled."


def test_students_cant_make_their_own_tickets_in_party_mode(app, party):
    """Unless staff allow private tickets in party mode, students ask for help in groups."""
    api(party["staff"], "update_config", {"key": "allow_private_party_tickets", "value": "false"})
    assert warning(create(party, "bob", "oski")) == "The queue is closed"
    assert tickets(app) == 0


def test_members_rejoin_their_group_without_the_magic_word(app, party):
    assert not warning(api(party["alice"], "join_group", {"id": party["group"]}))
    assert members(app, party["group"]) == {"alice@example.edu"}


def test_a_blank_text_magic_word_counts_no_guess(app, people):
    """A blank text magic word, saved before staff had to type one, is right when
    nothing is typed, and nothing typed isn't a guess to forget."""
    from oh_queue.models import ConfigEntry

    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="queue_magic_word_data").one().value = ""
        db.session.commit()
    assert created(create(people, "alice", ""))
    assert failures(app) == 0


def test_a_group_in_a_location_closed_since_cant_ask_for_help(app, party):
    with app.app_context():
        location = Location.query.filter_by(name="Cory").one()
        location.visible = False
        db.session.commit()
    response = api(party["alice"], "create_group_ticket", {"id": party["group"]})
    assert warning(response) == "The group's location is closed. Move the group to an open one first."
    assert tickets(app) == 0


def test_joining_a_closed_group_says_so(app, party):
    api(party["staff"], "delete_group", party["group"])
    response = api(party["bob"], "join_group", {"id": party["group"], "magic_word": "oski"})
    assert warning(response) == "That group has closed."


def test_staff_make_groups_without_the_magic_word(app, party):
    assert not warning(api(party["staff"], "create_group", party["ids"]))
    with app.app_context():
        from oh_queue.models import Group

        assert Group.query.count() == 2


def test_staff_join_groups_without_the_magic_word(app, party):
    assert not warning(api(party["staff"], "join_group", {"id": party["group"]}))
    assert "ta@example.edu" in members(app, party["group"])


@pytest.mark.parametrize("group_id", [[1], {"x": 1}, "abc", 1.5, True, None])
def test_joining_a_group_by_something_other_than_its_id_is_refused(app, party, group_id):
    response = api(party["bob"], "join_group", {"id": group_id, "magic_word": "oski"})
    assert warning(response) == "That group has closed."

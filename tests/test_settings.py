"""Course settings are checked before they're saved, so a bad value can't break
the course's queue until someone fixes it."""

import pytest
import sqlalchemy as sa

from oh_queue import views
from oh_queue.models import ConfigEntry, db
from oh_queue.views import CONFIG_DEFAULTS, CONFIG_KEYS, MAX_JUGGLING_DELAY
from tests.conftest import COURSE, log_in


def api(client, name, payload):
    return client.post(f"{COURSE}/api/{name}", json=payload).get_json()["action"]


def warning(response):
    return " ".join(m["text"] for m in (response or {}).get("messages", []))


@pytest.fixture()
def staff(client):
    log_in(client, "ta@example.edu", "TA Person", is_staff=True)
    return client


def setting(app, key):
    with app.app_context():
        return ConfigEntry.query.filter_by(course="cs61a", key=key).one().value


def test_every_setting_the_course_has_can_be_changed(app, staff):
    with app.app_context():
        keys = {entry.key for entry in ConfigEntry.query.filter_by(course="cs61a")}
    assert keys == CONFIG_KEYS


@pytest.mark.parametrize("payload", [
    {"key": "no_such_setting", "value": "true"},
    {"keys": ["is_queue_open", "no_such_setting"], "values": ["false", "true"]},
    # Even with no value, which the form sends for settings it doesn't change.
    {"keys": ["is_queue_open", "no_such_setting"], "values": ["false", None]},
])
def test_unknown_settings_are_refused(app, staff, payload):
    assert "There's no setting called 'no_such_setting'." == warning(api(staff, "update_config", payload))
    # Nothing in the request is saved.
    assert setting(app, "is_queue_open") == "true"


@pytest.mark.parametrize("payload, message", [
    ({"keys": "is_queue_open", "values": ["false"]}, "Send each setting's key and value."),
    ({"keys": ["is_queue_open"], "values": ["false", "true"]}, "Send each setting's key and value."),
    ({"keys": [["is_queue_open"]], "values": ["false"]}, "Setting names must be text."),
    ({"key": ["is_queue_open"], "value": "false"}, "Setting names must be text."),
    ({"keys": ["is_queue_open"]}, "Send each setting's key and value."),
    ({"key": "is_queue_open"}, "Send each setting's key and value."),
    (["is_queue_open", "false"], "Send each setting's key and value."),
    # Bodies that are empty but aren't objects aren't taken as an empty request.
    ([], "Send each setting's key and value."),
    (0, "Send each setting's key and value."),
    (False, "Send each setting's key and value."),
    ("", "Send each setting's key and value."),
])
def test_malformed_requests_are_refused(app, staff, payload, message):
    assert warning(api(staff, "update_config", payload)) == message
    assert setting(app, "is_queue_open") == "true"


def test_a_null_body_is_refused(app, staff):
    response = staff.post(f"{COURSE}/api/update_config", data="null", content_type="application/json")
    assert warning(response.get_json()["action"]) == "Send each setting's key and value."


@pytest.mark.parametrize("value", ["yes", "True", "1", ""])
def test_toggles_are_true_or_false(app, staff, value):
    response = api(staff, "update_config", {"key": "party_enabled", "value": value})
    assert warning(response) == "The party_enabled setting must be true or false."
    assert setting(app, "party_enabled") == "false"
    assert not warning(api(staff, "update_config", {"key": "party_enabled", "value": "true"}))
    assert setting(app, "party_enabled") == "true"


@pytest.mark.parametrize("value", ["soon", "-1", "1.5", "", " 5", "²", "١", str(MAX_JUGGLING_DELAY + 1),
                                   "9" * 30, "9" * 5000, "0" * 5000])
def test_the_juggling_delay_is_a_whole_number_of_minutes(app, staff, value):
    response = api(staff, "update_config", {"key": "juggling_delay", "value": value})
    assert "juggling delay must be a whole number of minutes" in warning(response)
    assert setting(app, "juggling_delay") == "5"


@pytest.mark.parametrize("value", ["0", "15", str(MAX_JUGGLING_DELAY)])
def test_juggling_delays_in_range_are_saved(app, staff, value):
    assert not warning(api(staff, "update_config", {"key": "juggling_delay", "value": value}))
    assert setting(app, "juggling_delay") == value


def test_unknown_magic_word_modes_are_refused(app, staff):
    response = api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "riddle"})
    assert warning(response) == "The magic word must be none, text or timed_numeric."
    assert setting(app, "queue_magic_word_mode") == "none"


def magic_word_form(client, mode, data):
    """What the admin page's magic word form sends: both settings at once."""
    payload = {"keys": ["queue_magic_word_mode", "queue_magic_word_data"], "values": [mode, data]}
    return api(client, "update_config", payload)


def test_a_text_magic_word_cant_be_empty(app, staff):
    for data in ["", "   "]:
        assert warning(magic_word_form(staff, "text", data)) == "Type the magic word students should use."
        assert setting(app, "queue_magic_word_mode") == "none"
    # Nor turned on without one.
    response = api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"})
    assert warning(response) == "Type the magic word students should use."
    assert not warning(magic_word_form(staff, "text", "oski"))
    assert (setting(app, "queue_magic_word_mode"), setting(app, "queue_magic_word_data")) == ("text", "oski")
    # Then the mode alone can be saved, keeping the word.
    assert not warning(api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"}))
    # But the word can't be emptied.
    response = api(staff, "update_config", {"key": "queue_magic_word_data", "value": ""})
    assert warning(response) == "Type the magic word students should use."
    assert setting(app, "queue_magic_word_data") == "oski"


def test_a_text_magic_word_isnt_the_last_modes_data(app, staff):
    # After the time-based mode, the data is its seed, which nobody knows.
    magic_word_form(staff, "timed_numeric", "")
    response = api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"})
    assert warning(response) == "Type the magic word students should use."
    assert setting(app, "queue_magic_word_mode") == "timed_numeric"


def test_a_text_magic_word_can_be_saved_before_turning_it_on(app, staff):
    assert not warning(api(staff, "update_config", {"key": "queue_magic_word_data", "value": "oski"}))
    assert setting(app, "queue_magic_word_mode") == "none"
    assert not warning(api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"}))
    assert (setting(app, "queue_magic_word_mode"), setting(app, "queue_magic_word_data")) == ("text", "oski")


def test_a_saved_word_shaped_like_a_seed_can_be_turned_on(app, staff):
    assert not warning(api(staff, "update_config", {"key": "queue_magic_word_data", "value": "cafe:60:0:9"}))
    assert not warning(api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"}))
    assert setting(app, "queue_magic_word_data") == "cafe:60:0:9"


def test_turning_the_magic_word_off_keeps_the_old_seed_out_of_text_mode(app, staff):
    magic_word_form(staff, "timed_numeric", "")
    assert not warning(magic_word_form(staff, "none", "0423"))
    assert setting(app, "queue_magic_word_data") == ""
    response = api(staff, "update_config", {"key": "queue_magic_word_mode", "value": "text"})
    assert warning(response) == "Type the magic word students should use."
    assert setting(app, "queue_magic_word_mode") == "none"


@pytest.mark.parametrize("mode", ["none", "timed_numeric"])
def test_an_old_word_over_the_limit_doesnt_stop_changing_the_mode(app, staff, mode):
    # Saved before the limit was checked; the form sends it back with the mode.
    old_word = "w" * 300
    with app.app_context():
        for key, value in [("queue_magic_word_mode", "text"), ("queue_magic_word_data", old_word)]:
            ConfigEntry.query.filter_by(course="cs61a", key=key).one().value = value
        ConfigEntry.query.session.commit()
    assert not warning(magic_word_form(staff, mode, old_word))
    assert setting(app, "queue_magic_word_mode") == mode
    if mode == "timed_numeric":
        assert setting(app, "queue_magic_word_data").endswith(":60:0:9999")


def test_an_empty_request_changes_nothing(app, staff):
    response = staff.post(f"{COURSE}/api/update_config", json={})
    assert response.status_code == 200
    assert not warning(response.get_json()["action"])


def test_the_time_based_magic_words_seed_is_made_by_the_server(app, staff):
    # The form sends the code it shows, which is replaced by a new seed.
    assert not warning(magic_word_form(staff, "timed_numeric", "0423"))
    seed = setting(app, "queue_magic_word_data")
    assert seed != "0423" and seed.endswith(":60:0:9999")
    # The seed can't be set on its own.
    response = api(staff, "update_config", {"key": "queue_magic_word_data", "value": "bad"})
    assert warning(response) == "The time-based magic word is made by the queue, so it can't be set."
    assert setting(app, "queue_magic_word_data") == seed
    # And ticket requests still work with it.
    assert "magic_word" in api(staff, "refresh_magic_word", {})


def test_the_magic_word_and_party_name_are_limited_in_length(app, staff):
    assert "too long" in warning(magic_word_form(staff, "text", "w" * 256))
    assert "too long" in warning(api(staff, "update_config", {"key": "party_name", "value": "p" * 256}))
    assert not warning(magic_word_form(staff, "text", "w" * 255))


def test_the_party_name_cant_be_empty(app, staff):
    response = api(staff, "update_config", {"key": "party_name", "value": " "})
    assert warning(response) == "The party name can't be empty."
    assert setting(app, "party_name") == "Party"


def test_students_still_cant_change_settings(app, client):
    log_in(client, "student@example.edu", is_staff=False)
    response = api(client, "update_config", {"key": "no_such_setting", "value": "x"})
    assert "permission" in warning(response)
    with app.app_context():
        assert ConfigEntry.query.filter_by(key="no_such_setting").count() == 0


def test_a_course_missing_a_setting_gets_its_default(app, staff):
    # Like a course copied from the old queue, from before the setting existed.
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="enable_shuffle").delete()
        ConfigEntry.query.session.commit()
    assert staff.get(f"{COURSE}/").status_code == 200
    assert setting(app, "enable_shuffle") == "false"
    assert not warning(api(staff, "update_config", {"key": "enable_shuffle", "value": "true"}))
    assert setting(app, "enable_shuffle") == "true"


def test_a_new_course_gets_every_setting(app, staff):
    with app.app_context():
        keys = {entry.key for entry in ConfigEntry.query.filter_by(course="cs61a")}
    assert keys == {key for key, _, _ in CONFIG_DEFAULTS}


def test_a_missing_setting_is_added_back_on_the_next_page_load(app, staff):
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="juggling_delay").delete()
        db.session.commit()
    staff.get(f"{COURSE}/")
    assert setting(app, "juggling_delay") == "5"


def test_a_page_load_writes_no_settings_when_the_course_has_them_all(app, staff, monkeypatch):
    # Only init_config's own writes: the sign-in session is saved on every request.
    # That save commits the same session, so anything init_config adds or changes
    # without committing would still be written: count adds and look at the session too.
    calls, commits, adds, pending = [], [], [], []
    init_config = views.init_config

    def unsaved():
        return set(db.session.new) | set(db.session.dirty) | set(db.session.deleted)

    def counted():
        calls.append(1)
        before = unsaved()
        with monkeypatch.context() as patch:
            patch.setattr(db.session, "commit", lambda: commits.append(1))
            patch.setattr(db.session, "add", lambda entry, *a, **k: adds.append(entry))
            init_config()
        pending.extend(unsaved() - before)

    monkeypatch.setattr(views, "init_config", counted)
    assert staff.get(f"{COURSE}/").status_code == 200
    assert calls == [1]
    assert commits == []
    assert adds == []
    assert pending == []


def test_a_page_load_that_loses_the_race_still_adds_the_settings_the_other_one_did_not(app, staff, monkeypatch):
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a").filter(
            ConfigEntry.key.in_(["juggling_delay", "enable_shuffle"])).delete()
        db.session.commit()
    commit, raced = db.session.commit, []

    def other_load_first():
        # Another page load of the course, on the older release, which knows only
        # juggling_delay, commits it just before this one commits both.
        if not raced and any(isinstance(entry, ConfigEntry) for entry in db.session.new):
            raced.append(1)
            with db.engine.begin() as other:
                other.execute(sa.insert(ConfigEntry).values(key="juggling_delay", value="5", public=True,
                                                            course="cs61a"))
        commit()

    monkeypatch.setattr(db.session, "commit", other_load_first)
    assert staff.get(f"{COURSE}/").status_code == 200
    monkeypatch.undo()
    assert raced == [1]
    with app.app_context():
        for key in ["juggling_delay", "enable_shuffle"]:
            assert ConfigEntry.query.filter_by(course="cs61a", key=key).count() == 1


def test_a_page_load_that_cannot_add_its_settings_says_so(app, staff, monkeypatch):
    # Losing twice isn't a race: an error from the settings themselves isn't hidden.
    with app.app_context():
        ConfigEntry.query.filter_by(course="cs61a", key="juggling_delay").delete()
        db.session.commit()
    monkeypatch.setattr(views, "CONFIG_DEFAULTS", [("juggling_delay", None, True)])
    # Answered as the server would, whatever an earlier test left the setting at.
    monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
    assert staff.get(f"{COURSE}/").status_code == 500

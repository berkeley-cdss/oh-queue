"""The migrations that remove Slack notifications, okpy backup links, appointments
and LLM tips, add offerings, and merge users into one row per person.

The migrations before them were written for MySQL and don't run on SQLite, so
the tests start from the current tables, as `manage.py initdb` makes them.
Indexes the migrations drop are renamed first, as copying the production
database from MySQL to Postgres renamed them (idx_<number>_<name>).
"""

import pytest
import sqlalchemy as sa
from flask_migrate import downgrade, stamp, upgrade

from oh_queue.models import Heartbeat, Offering, User, db, utcnow

BEFORE = "8f4b2d6f0c1a"
REMOVED_KEYS = [
    "show_okpy_backups",
    "slack_notif_long_queue",
    "slack_notif_appt_summary",
    "slack_notif_missed_appt",
    "slack_notif_missed_appt_private",
]


def sql(statement, **params):
    with db.engine.begin() as conn:
        result = conn.execute(sa.text(statement), params)
        return result.fetchall() if result.returns_rows else None


def tables():
    return set(sa.inspect(db.engine).get_table_names())


def before_one_user():
    """The user tables as they were before 5b9e2c7d1f30: a row per person per
    course, and an account per person who had signed in. The current tables
    stay, for the other tables' foreign keys; test_merges_users_into_one_per_person
    replaces them."""
    sql("""CREATE TABLE user (id INTEGER PRIMARY KEY, created DATETIME, email VARCHAR(255) NOT NULL,
           name VARCHAR(255) NOT NULL, is_staff BOOLEAN, course VARCHAR(255) NOT NULL, call_url VARCHAR(255),
           doc_url VARCHAR(255), heartbeat_time DATETIME)""")
    sql("""CREATE TABLE account (id INTEGER PRIMARY KEY, canvas_id VARCHAR(255) NOT NULL,
           email VARCHAR(255) NOT NULL, name VARCHAR(255) NOT NULL, is_global_admin BOOLEAN NOT NULL,
           canvas_courses JSON NOT NULL)""")
    sql("CREATE UNIQUE INDEX ix_account_canvas_id ON account (canvas_id)")
    sql("CREATE INDEX ix_account_email ON account (email)")


def drop_old_user_tables():
    # Not the app's tables, so the app fixture doesn't drop them.
    sql("DROP TABLE IF EXISTS user")
    sql("DROP TABLE IF EXISTS account")


def test_removes_slack_and_okpy(app_context):
    try:
        check_upgrade_and_downgrade()
    finally:
        # Not one of the app's tables, so the app fixture doesn't drop them.
        sql("DROP TABLE IF EXISTS alembic_version")
        sql("DROP TABLE IF EXISTS notification_state")


def check_upgrade_and_downgrade():
    sql("""CREATE TABLE notification_state (id INTEGER PRIMARY KEY, last_queue_ping DATETIME NOT NULL,
           last_appointment_notif DATETIME NOT NULL, domain VARCHAR(255) NOT NULL, course VARCHAR(255) NOT NULL)""")
    sql("CREATE INDEX idx_18236_ix_notification_state_course ON notification_state (course)")
    sql("INSERT INTO notification_state VALUES (1, '2026-01-01', '2026-01-01', 'oh.example.edu', 'cs61a')")
    for course in ("cs61a", "data8"):
        for key in REMOVED_KEYS + ["is_queue_open"]:
            sql("INSERT INTO config_entries (key, value, public, course) VALUES (:key, 'true', 1, :course)",
                key=key, course=course)
    stamp(revision=BEFORE)

    upgrade(revision="b6e1c0d4a9f2")

    assert "notification_state" not in tables()
    # Every course's Slack and okpy settings go; other settings stay.
    assert sorted(sql("SELECT course, key FROM config_entries")) == [
        ("cs61a", "is_queue_open"), ("data8", "is_queue_open")]

    downgrade(revision=BEFORE)

    assert "notification_state" in tables()
    assert sql("SELECT * FROM notification_state") == []
    assert "ix_notification_state_course" in {i["name"] for i in sa.inspect(db.engine).get_indexes("notification_state")}

    upgrade(revision="b6e1c0d4a9f2")
    assert "notification_state" not in tables()


def test_adds_offerings_and_accounts(app_context):
    try:
        before_one_user()
        sql("INSERT INTO config_entries (key, value, public, course) VALUES ('is_queue_open', 'true', 1, 'cs61a')")
        stamp(revision="d3a7e5f1c0b2")
        downgrade(revision="4370289bdaeb")
        assert not {"offerings", "account"} & tables()
        assert sorted(sql("SELECT key, value FROM config_entries")) == [
            ("is_queue_open", "true"), ("only_registered_students", "false")]

        upgrade(revision="d3a7e5f1c0b2")
        assert {"offerings", "account"} <= tables()
        # Courses are only open to people enrolled in them, so the setting goes.
        assert sql("SELECT key FROM config_entries") == [("is_queue_open",)]
        indexes = {i["name"]: i["unique"] for t in ("offerings", "account")
                   for i in sa.inspect(db.engine).get_indexes(t)}
        assert indexes == {"ix_offerings_canvas_id": 1, "ix_account_canvas_id": 1, "ix_account_email": 0}
        # The model uses the migrated table.
        db.session.add(Offering(canvas_id=101, key="cs61a", name="CS 61A"))
        db.session.commit()
        assert Offering.query.one().key == "cs61a"
    finally:
        db.session.rollback()
        sql("DROP TABLE IF EXISTS alembic_version")
        drop_old_user_tables()


def test_it_is_the_only_head(app_context):
    from alembic.script import ScriptDirectory

    config = app_context.extensions["migrate"].migrate.get_config()
    assert ScriptDirectory.from_config(config).get_heads() == ["2d7c4b9e1a65"]


APPOINTMENT_KEYS = [
    "appointments_open",
    "daily_appointment_limit",
    "weekly_appointment_limit",
    "simul_appointment_limit",
    "auto_activate_appointments",
    "auto_activate_appointments_frequency",
    "auto_activate_appointments_range",
    "always_show_appointment_join_call",
    "recommend_appointments",
    "appointment_mode_title",
    "appointment_prompt",
]


def columns(table):
    return {c["name"] for c in sa.inspect(db.engine).get_columns(table)}


def test_removes_appointments(app_context):
    try:
        before_one_user()
        check_appointments_upgrade_and_downgrade()
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")
        sql("DROP TABLE IF EXISTS appointment_signup")
        sql("DROP TABLE IF EXISTS appointment")


def check_appointments_upgrade_and_downgrade():
    # The app's tables are the ones after the migration; going down puts the
    # appointment tables and settings back.
    for course in ("cs61a", "data8"):
        sql("INSERT INTO config_entries (key, value, public, course) VALUES ('is_queue_open', 'true', 1, :course)",
            course=course)
    stamp(revision="4370289bdaeb")
    downgrade(revision="b6e1c0d4a9f2")

    assert {"appointment", "appointment_signup"} <= tables()
    assert "appointment_id" in columns("chat_message")
    sql("DROP INDEX ix_chat_message_appointment_id")
    sql("CREATE INDEX idx_18176_ix_chat_message_appointment_id ON chat_message (appointment_id)")
    assert sorted(sql("SELECT course, key, value FROM config_entries WHERE key = 'appointment_mode_title'")) == [
        ("cs61a", "appointment_mode_title", "Appointments"),
        ("data8", "appointment_mode_title", "Appointments")]

    sql("INSERT INTO user (id, email, name, course) VALUES (1, 'a@example.edu', 'A', 'cs61a')")
    sql("INSERT INTO location (id, name, online, link, course) VALUES (1, 'Cory', 0, '', 'cs61a')")
    sql("INSERT INTO assignment (id, name, course) VALUES (1, 'Hog', 'cs61a')")
    sql("""INSERT INTO ticket (id, status, user_id, assignment_id, location_id, question, course)
           VALUES (1, 'pending', 1, 1, 1, '1', 'cs61a')""")
    sql("""INSERT INTO appointment (id, start_time, duration, capacity, num_reminders_sent, private_pinged,
           description, location_id, status, course)
           VALUES (1, '2026-01-01', '1970-01-01 01:00:00', 5, 0, 0, '', 1, 'pending', 'cs61a')""")
    sql("""INSERT INTO appointment_signup (id, appointment_id, user_id, question, attendance_status, course)
           VALUES (1, 1, 1, '1', 'unknown', 'cs61a')""")
    sql("INSERT INTO chat_message (id, body, user_id, appointment_id, course) VALUES (1, 'appt', 1, 1, 'cs61a')")
    sql("INSERT INTO chat_message (id, body, user_id, ticket_id, course) VALUES (2, 'ticket', 1, 1, 'cs61a')")

    upgrade(revision="4370289bdaeb")

    assert not {"appointment", "appointment_signup"} & tables()
    assert "appointment_id" not in columns("chat_message")
    # Appointment messages go; ticket messages stay.
    assert sql("SELECT id, body, ticket_id FROM chat_message") == [(2, "ticket", 1)]
    assert "ix_chat_message_ticket_id" in {i["name"] for i in sa.inspect(db.engine).get_indexes("chat_message")}
    # Every course's appointment settings go; other settings stay.
    assert sorted(sql("SELECT course, key FROM config_entries")) == [
        ("cs61a", "is_queue_open"), ("data8", "is_queue_open")]

    downgrade(revision="b6e1c0d4a9f2")
    assert sql("SELECT * FROM appointment") == []
    assert sorted(sql("SELECT key FROM config_entries WHERE course = 'cs61a'")) == sorted(
        [(key,) for key in APPOINTMENT_KEYS + ["is_queue_open"]])
    upgrade(revision="4370289bdaeb")
    assert not {"appointment", "appointment_signup"} & tables()


LLM_TICKET_COLUMNS = {"llm_tips", "use_llm", "student_help_type", "student_help_other",
                      "staff_help_type", "staff_help_other", "llm_tips_influence"}


def test_removes_llm_tips(app_context):
    try:
        before_one_user()
        for course in ("cs61a", "data8"):
            sql("INSERT INTO config_entries (key, value, public, course) VALUES ('is_queue_open', 'true', 1, :course)",
                course=course)
        stamp(revision="42b35af5ed41")
        downgrade(revision="d3a7e5f1c0b2")
        assert LLM_TICKET_COLUMNS <= columns("ticket")
        assert "use_llm" in columns("group")
        # The setting comes back off, once per course.
        assert sorted(sql("SELECT course, key, value FROM config_entries WHERE key = 'enable_llm_features'")) == [
            ("cs61a", "enable_llm_features", "false"), ("data8", "enable_llm_features", "false")]
        sql("UPDATE config_entries SET value = 'true' WHERE key = 'enable_llm_features' AND course = 'cs61a'")

        sql("INSERT INTO user (id, email, name, course) VALUES (1, 'a@example.edu', 'A', 'cs61a')")
        sql("INSERT INTO location (id, name, online, link, course) VALUES (1, 'Cory', 0, '', 'cs61a')")
        sql("INSERT INTO assignment (id, name, course) VALUES (1, 'Hog', 'cs61a')")
        sql("""INSERT INTO ticket (id, status, user_id, assignment_id, location_id, question, course,
               llm_tips, use_llm, staff_help_type, llm_tips_influence)
               VALUES (1, 'pending', 1, 1, 1, '1', 'cs61a', 'Try this', 1, 'debugging', 'helpful')""")

        upgrade(revision="42b35af5ed41")

        assert not LLM_TICKET_COLUMNS & columns("ticket")
        assert "use_llm" not in columns("group")
        assert sql("SELECT id, question FROM ticket") == [(1, "1")]
        assert sorted(sql("SELECT course, key FROM config_entries")) == [
            ("cs61a", "is_queue_open"), ("data8", "is_queue_open")]
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def before_one_user_with_references():
    """before_one_user, with the tables referencing users pointing at the old table."""
    before_one_user()
    for table in ("heartbeat", "ticket_event", "group_attendance", "chat_message", "ticket", "users"):
        sql(f"DROP TABLE {table}")
    sql("""CREATE TABLE ticket (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES user (id),
           helper_id INTEGER REFERENCES user (id), course VARCHAR(255) NOT NULL)""")
    sql("CREATE INDEX ix_ticket_user_id ON ticket (user_id)")
    for table in ("ticket_event", "group_attendance", "chat_message"):
        sql(f"""CREATE TABLE {table} (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES user (id),
                course VARCHAR(255) NOT NULL)""")


def test_merges_users_into_one_per_person(app_context):
    try:
        before_one_user_with_references()
        sql("""INSERT INTO user (id, email, name, is_staff, course, call_url, doc_url) VALUES
               (10, 'ada@example.edu', 'Ada', 0, 'cs61a', 'meet.google.com/old', NULL),
               (11, 'ADA@example.edu', 'Ada L.', 1, 'data8', 'meet.google.com/new', NULL),
               (12, 'ada@example.edu', 'Ada L.', 0, 'data8', NULL, 'docs.google.com/ada'),
               (13, 'tutor@example.edu', 'Tutor', 1, 'cs61a', NULL, NULL),
               (14, 'bob@example.edu', 'Bob', NULL, 'cs61a', NULL, NULL)""")
        sql("""INSERT INTO account (id, canvas_id, email, name, is_global_admin, canvas_courses) VALUES
               (1, '555', 'ada@example.edu', 'Ada Lovelace', 0, '{"101": {"is_staff": false}}'),
               (2, '556', 'new@example.edu', 'Only Signed In', 1, '{}')""")
        sql("INSERT INTO ticket (id, user_id, helper_id, course) VALUES (1, 10, 13, 'cs61a'), (2, 14, 11, 'data8')")
        sql("INSERT INTO ticket_event (id, user_id, course) VALUES (1, 11, 'data8')")
        sql("INSERT INTO group_attendance (id, user_id, course) VALUES (1, 14, 'cs61a')")
        sql("INSERT INTO chat_message (id, user_id, course) VALUES (1, 12, 'data8')")
        stamp(revision="42b35af5ed41")

        upgrade(revision="5b9e2c7d1f30")

        assert not {"user", "account", "user_id_map"} & tables()
        people = {row.email: row for row in sql("SELECT * FROM users")}
        assert set(people) == {"ada@example.edu", "tutor@example.edu", "bob@example.edu", "new@example.edu"}
        ada = people["ada@example.edu"]
        # Signed-in people keep their Canvas name and details; the newest links win.
        assert (ada.name, ada.canvas_id, ada.canvas_courses) == ("Ada Lovelace", "555", '{"101": {"is_staff": false}}')
        assert (ada.call_url, ada.doc_url) == ("meet.google.com/new", "docs.google.com/ada")
        # Staff in data8, though an older row had her as a student there.
        assert (ada.staff_offerings, ada.student_offerings, ada.admin_offerings) == ("data8", "cs61a", "")
        assert people["tutor@example.edu"].staff_offerings == "cs61a"
        assert people["bob@example.edu"].student_offerings == "cs61a"  # an unknown role counts as student
        assert people["new@example.edu"].is_global_admin

        # Each person keeps their oldest row's id; someone who only signed in gets the next one.
        ids = {email: row.id for email, row in people.items()}
        assert ids == {"ada@example.edu": 10, "tutor@example.edu": 13, "bob@example.edu": 14, "new@example.edu": 15}
        # Every reference now points at the merged person.
        ada, tutor, bob = ids["ada@example.edu"], ids["tutor@example.edu"], ids["bob@example.edu"]
        assert sql("SELECT user_id, helper_id FROM ticket ORDER BY id") == [(ada, tutor), (bob, ada)]
        assert sql("SELECT user_id FROM ticket_event") == [(ada,)]
        assert sql("SELECT user_id FROM group_attendance") == [(bob,)]
        assert sql("SELECT user_id FROM chat_message") == [(ada,)]
        inspector = sa.inspect(db.engine)
        foreign_keys = {
            (table, tuple(fk["constrained_columns"]), fk["referred_table"])
            for table in ("ticket", "ticket_event", "group_attendance", "chat_message")
            for fk in inspector.get_foreign_keys(table)
        }
        assert foreign_keys == {
            ("ticket", ("user_id",), "users"), ("ticket", ("helper_id",), "users"),
            ("ticket_event", ("user_id",), "users"), ("group_attendance", ("user_id",), "users"),
            ("chat_message", ("user_id",), "users")}
        assert "ix_ticket_user_id" in {i["name"] for i in inspector.get_indexes("ticket")}

        # The models use the migrated tables, with the column a later migration adds
        # (this test's other tables are too bare to run the later migrations).
        sql("ALTER TABLE users ADD COLUMN pronouns VARCHAR(255)")
        sql("ALTER TABLE users ADD COLUMN canvas_synced_at INTEGER")
        assert db.session.get(User, ada).staff_offerings == {"data8"}
        db.session.add(Heartbeat(user_id=ada, course="cs61a", time=utcnow()))
        db.session.commit()
        assert Heartbeat.query.one().user.email == "ada@example.edu"
    finally:
        db.session.rollback()
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def upgrade_raising(app):
    """Upgrade to 5b9e2c7d1f30 through Alembic, which raises the migration's own
    error, where Flask-Migrate's upgrade logs it and exits."""
    from alembic import command

    command.upgrade(app.extensions["migrate"].migrate.get_config(), "5b9e2c7d1f30")


def test_rows_whose_user_is_missing_get_a_placeholder(app_context):
    try:
        before_one_user_with_references()
        sql("INSERT INTO user (id, email, name, is_staff, course) VALUES (1, 'a@example.edu', 'A', 0, 'cs61a')")
        sql("INSERT INTO ticket (id, user_id, helper_id, course) VALUES (1, 7, 1, 'cs161'), (2, 7, 8, 'cs161')")
        sql("INSERT INTO chat_message (id, user_id, course) VALUES (1, 7, 'cs161')")
        stamp(revision="42b35af5ed41")
        upgrade(revision="5b9e2c7d1f30")
        assert sql("SELECT id, email, name, staff_offerings, student_offerings FROM users ORDER BY id") == [
            (1, "a@example.edu", "A", "", "cs61a"),
            (7, "unknown-user-7@oh-queue.invalid", "Unknown user 7", "", ""),
            (8, "unknown-user-8@oh-queue.invalid", "Unknown user 8", "", "")]
        # The references keep their ids, now someone's.
        assert sql("SELECT user_id, helper_id FROM ticket ORDER BY id") == [(7, 1), (7, 8)]
        assert sql("SELECT user_id FROM chat_message") == [(7,)]
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_refuses_two_bcourses_accounts_with_one_email(app_context):
    try:
        before_one_user_with_references()
        sql("""INSERT INTO account (id, canvas_id, email, name, is_global_admin, canvas_courses) VALUES
               (1, '555', 'ada@example.edu', 'Ada', 0, '{}'), (2, '777', 'ADA@example.edu', 'Ada', 0, '{}')""")
        stamp(revision="42b35af5ed41")
        with pytest.raises(RuntimeError, match=r"ADA@example.edu \(Canvas users 555 and 777\)"):
            upgrade_raising(app_context)
        assert {"user", "account"} <= tables() and "users" not in tables()
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_drops_users_without_an_email_that_nothing_refers_to(app_context):
    try:
        before_one_user_with_references()
        sql("""INSERT INTO user (id, email, name, is_staff, course) VALUES
               (1, '', 'No Email', 1, 'cs61a'), (2, 'a@example.edu', 'A', 0, 'cs61a')""")
        sql("INSERT INTO ticket (id, user_id, course) VALUES (1, 2, 'cs61a')")
        stamp(revision="42b35af5ed41")
        upgrade(revision="5b9e2c7d1f30")
        assert sql("SELECT id, email FROM users") == [(2, "a@example.edu")]
        assert sql("SELECT user_id FROM ticket") == [(2,)]
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_refuses_users_without_an_email_that_something_refers_to(app_context):
    try:
        before_one_user_with_references()
        sql("""INSERT INTO user (id, email, name, is_staff, course) VALUES
               (1, '', 'No Email', 0, 'cs61a'), (2, ' ', 'Blank', 0, 'cs61a'), (3, 'a@example.edu', 'A', 0, 'cs61a')""")
        sql("INSERT INTO chat_message (id, user_id, course) VALUES (1, 2, 'cs61a')")
        stamp(revision="42b35af5ed41")
        with pytest.raises(RuntimeError, match=r"rows \[1, 2\] have no email.*chat_message.user_id refer"):
            upgrade_raising(app_context)
        assert {"user", "account"} <= tables() and "users" not in tables()
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_refuses_other_tables_referencing_users(app_context):
    try:
        before_one_user_with_references()
        sql("CREATE TABLE survey (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES user (id))")
        stamp(revision="42b35af5ed41")
        with pytest.raises(RuntimeError, match=r"\['survey'\] reference user"):
            upgrade_raising(app_context)
        assert {"user", "account"} <= tables() and not {"users", "user_id_map"} & tables()
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS survey")
        sql("DROP TABLE IF EXISTS alembic_version")


def test_merges_tables_without_foreign_keys(app_context):
    """A copied database may have lost its foreign keys; the references are
    re-pointed all the same, and get them back."""
    try:
        before_one_user_with_references()
        sql("DROP TABLE chat_message")
        sql("CREATE TABLE chat_message (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, course VARCHAR(255) NOT NULL)")
        # A blank name falls back to the email.
        sql("INSERT INTO user (id, email, name, is_staff, course) VALUES (5, 'a@example.edu', '', 0, 'cs61a')")
        sql("INSERT INTO chat_message (id, user_id, course) VALUES (1, 5, 'cs61a')")
        stamp(revision="42b35af5ed41")
        upgrade(revision="5b9e2c7d1f30")
        [(new_id, name)] = sql("SELECT id, name FROM users")
        assert name == "a@example.edu"
        assert sql("SELECT user_id FROM chat_message") == [(new_id,)]
        assert [fk["referred_table"] for fk in sa.inspect(db.engine).get_foreign_keys("chat_message")] == ["users"]
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_merges_a_database_without_users(app_context):
    try:
        before_one_user_with_references()
        stamp(revision="42b35af5ed41")
        upgrade(revision="5b9e2c7d1f30")
        assert sql("SELECT * FROM users") == []
        assert not {"user", "account"} & tables()
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_merging_users_cant_be_undone(app_context):
    from alembic import command

    try:
        stamp(revision="5b9e2c7d1f30")
        with pytest.raises(NotImplementedError, match="can't be undone"):
            command.downgrade(app_context.extensions["migrate"].migrate.get_config(), "42b35af5ed41")
        assert "users" in tables()
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_merges_more_people_than_fit_in_one_insert(app_context):
    try:
        before_one_user_with_references()
        # 1,201 people, each with a row in two courses, and a ticket from each row.
        rows = ", ".join(f"({i}, 'p{i // 2}@example.edu', 'P', 0, '{'cs61a' if i % 2 else 'data8'}')"
                         for i in range(2, 2404))
        sql(f"INSERT INTO user (id, email, name, is_staff, course) VALUES {rows}")
        sql("INSERT INTO ticket (user_id, course) SELECT id, course FROM user")
        stamp(revision="42b35af5ed41")
        upgrade(revision="5b9e2c7d1f30")
        assert sql("SELECT COUNT(*), MIN(id), MAX(id) FROM users") == [(1201, 2, 2402)]
        assert sql("SELECT student_offerings FROM users WHERE email = 'p600@example.edu'") == [("cs61a,data8",)]
        # Each person's two tickets point at them.
        assert sql("""SELECT COUNT(*) FROM ticket JOIN users ON users.id = ticket.user_id
                      GROUP BY users.id HAVING COUNT(*) != 2""") == []
        assert sql("SELECT COUNT(*) FROM ticket") == [(2402,)]
    finally:
        drop_old_user_tables()
        sql("DROP TABLE IF EXISTS alembic_version")


def test_fixes_links_saved_with_three_slashes(app_context):
    from oh_queue.models import Assignment, Group, Location, Ticket, TicketStatus

    try:
        user = User(email="a@example.edu", name="A", call_url="https:///meet.google.com/a",
                    doc_url="https://docs.google.com/a")
        location = Location(name="Online", visible=True, online=True, link="https:///zoom.us/j/1", course="cs61a")
        assignment = Assignment(name="Hog", visible=True, course="cs61a")
        db.session.add_all([user, location, assignment])
        db.session.flush()
        db.session.add_all([
            Ticket(user_id=user.id, assignment_id=assignment.id, location_id=location.id, question="1",
                   status=TicketStatus.pending, course="cs61a", doc_url="https:///docs.google.com/t"),
            Group(question="2", location_id=location.id, assignment_id=assignment.id, course="cs61a",
                  call_url="https:///meet.google.com/g"),
        ])
        db.session.commit()
        stamp(revision="5b9e2c7d1f30")
        upgrade(revision="c4f8a2e61b97")
        assert sql("SELECT call_url, doc_url FROM users") == [
            ("https://meet.google.com/a", "https://docs.google.com/a")]
        assert sql("SELECT link FROM location") == [("https://zoom.us/j/1",)]
        assert sql("SELECT doc_url FROM ticket") == [("https://docs.google.com/t",)]
        assert sql('SELECT call_url FROM "group"') == [("https://meet.google.com/g",)]
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_adds_pronouns(app_context):
    try:
        db.session.add(User(email="a@example.edu", name="A", pronouns="she/her"))
        db.session.commit()
        stamp(revision="9d2f6a8c4e17")
        downgrade(revision="c4f8a2e61b97")
        assert "pronouns" not in columns("users")
        upgrade(revision="9d2f6a8c4e17")
        assert "pronouns" in columns("users")
        # Everyone starts without them, until they sign in again.
        assert sql("SELECT email, pronouns FROM users") == [("a@example.edu", None)]
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_adds_api_keys(app_context):
    try:
        db.session.add(User(email="a@example.edu", name="A"))
        db.session.commit()
        stamp(revision="b7e4d1a9c3f2")
        downgrade(revision="9d2f6a8c4e17")
        assert "api_keys" not in tables()
        assert "canvas_synced_at" not in columns("users")
        upgrade(revision="b7e4d1a9c3f2")
        assert "api_keys" in tables()
        # Everyone's roles count as stale until they sign in again.
        assert sql("SELECT email, canvas_synced_at FROM users") == [("a@example.edu", None)]
        indexes = {i["name"]: i["unique"] for i in sa.inspect(db.engine).get_indexes("api_keys")}
        assert indexes == {"ix_api_keys_course": 0, "ix_api_keys_owner_id": 0, "ix_api_keys_key_hash": 1}
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_adds_magic_word_failure(app_context):
    try:
        stamp(revision="3c8e5f1a7d42")
        downgrade(revision="b7e4d1a9c3f2")
        assert "magic_word_failure" not in tables()
        upgrade(revision="3c8e5f1a7d42")
        assert "magic_word_failure" in tables()
        indexes = {i["name"] for i in sa.inspect(db.engine).get_indexes("magic_word_failure")}
        assert indexes == {"ix_magic_word_failure_course_user_id_time", "ix_magic_word_failure_time"}
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_indexes_ticket_events_by_ticket(app_context):
    try:
        stamp(revision="6a1d9e3b5c27")
        downgrade(revision="3c8e5f1a7d42")
        indexes = {i["name"] for i in sa.inspect(db.engine).get_indexes("ticket_event")}
        assert "ix_ticket_event_ticket_id_event_type_id" not in indexes
        upgrade(revision="6a1d9e3b5c27")
        indexes = {i["name"]: i["column_names"] for i in sa.inspect(db.engine).get_indexes("ticket_event")}
        assert indexes["ix_ticket_event_ticket_id_event_type_id"] == ["ticket_id", "event_type", "id"]
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_keeps_one_config_entry_per_course_and_key(app_context):
    try:
        stamp(revision="163e9ffd3979")
        downgrade(revision="6a1d9e3b5c27")
        # cs61a: two first page loads of a course at once, each adding the default.
        # data8: a course given its defaults, then its settings from the old queue
        # (scripts/merge.py), which added rows without looking for the course's own.
        for course, value in [("cs61a", "5"), ("cs61a", "5"), ("cs61a", "5"), ("data8", "5"), ("data8", "9")]:
            sql("INSERT INTO config_entries (key, value, public, course) VALUES ('juggling_delay', :value, 1, :course)",
                value=value, course=course)
        upgrade(revision="163e9ffd3979")
        # The newest of each: the old queue's setting, not the default it was added over.
        assert sql("SELECT id, course, value FROM config_entries ORDER BY id") == [(3, "cs61a", "5"), (5, "data8", "9")]
        with pytest.raises(sa.exc.IntegrityError):
            sql("INSERT INTO config_entries (key, value, public, course) VALUES ('juggling_delay', '5', 1, 'cs61a')")
        downgrade(revision="6a1d9e3b5c27")
        sql("INSERT INTO config_entries (key, value, public, course) VALUES ('juggling_delay', '5', 1, 'cs61a')")
        assert "ix_config_entries_course" in {i["name"] for i in sa.inspect(db.engine).get_indexes("config_entries")}
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")


def test_makes_the_online_location_an_ordinary_one(app_context):
    from oh_queue.models import Location

    def settings():
        return sql("SELECT course, key, value FROM config_entries ORDER BY course, key")

    try:
        stamp(revision="2d7c4b9e1a65")
        downgrade(revision="163e9ffd3979")
        assert "asks_call_link" not in columns("location")
        # cs61a: the online queue on, with students giving the call link.
        # data8: off, with helpers giving it, and its Online location named
        # as MySQL matched it. cs10: on, with helpers giving it.
        for course, active, students in [("cs61a", "true", "true"), ("data8", "false", "false"),
                                         ("cs10", "true", "false")]:
            for key, value in [("online_active", active), ("students_set_online_link", students)]:
                sql("INSERT INTO config_entries (key, value, public, course) VALUES (:key, :value, true, :course)",
                    key=key, value=value, course=course)
        before = settings()
        # The second Online in cs61a was made by staff, and hidden by the queue.
        # cs10's "online" came from MySQL; on Postgres the queue made its Online.
        # data8's second "ONLINE" was hidden on MySQL as well.
        for course, name, online, visible in [("cs61a", "Online", True, False), ("data8", "online ", True, True),
                                              ("cs61a", "Zoom", True, True), ("cs61a", "Cory", False, True),
                                              ("cs61a", "Online", False, True), ("cs10", "online", True, True),
                                              ("cs10", "Online", True, True), ("data8", "ONLINE", False, True)]:
            sql("INSERT INTO location (name, online, link, visible, course) VALUES (:name, :online, '', :visible, :course)",
                name=name, online=online, visible=visible, course=course)
        upgrade(revision="2d7c4b9e1a65")
        rows = sql("SELECT course, name, visible, asks_call_link FROM location ORDER BY id")
        # Online named exactly so, for the release before this one to find.
        # cs10's "online" was an ordinary location on Postgres, and stays one.
        assert [tuple(row) for row in rows] == [
            ("cs61a", "Online", True, True), ("data8", "Online", False, False),
            ("cs61a", "Zoom", True, True), ("cs61a", "Cory", True, True), ("cs61a", "Online (duplicate)", False, True),
            ("cs10", "online", True, True), ("cs10", "Online", True, False), ("data8", "ONLINE", False, True)]
        # Kept for the release before, which reads them while this one deploys.
        assert settings() == before
        # New locations ask for a call link.
        db.session.add(Location(name="Soda", online=True, link="", course="cs61a"))
        db.session.commit()
        assert sql("SELECT asks_call_link FROM location WHERE name = 'Soda'") == [(True,)]
        db.session.query(Location).filter_by(name="Soda").delete()
        db.session.commit()
        # Changed since: cs61a's helpers give the call link, and data8's online
        # queue is back on, with its settings added back after the upgrade.
        sql("UPDATE location SET asks_call_link = false WHERE course = 'cs61a' AND name = 'Online' AND online")
        sql("UPDATE location SET visible = true WHERE course = 'data8'")
        sql("DELETE FROM config_entries WHERE course = 'data8'")
        downgrade(revision="163e9ffd3979")
        assert "asks_call_link" not in columns("location")
        assert settings() == [
            ("cs10", "online_active", "true"), ("cs10", "students_set_online_link", "false"),
            ("cs61a", "online_active", "true"), ("cs61a", "students_set_online_link", "false"),
            ("data8", "online_active", "true"), ("data8", "students_set_online_link", "false")]
    finally:
        sql("DROP TABLE IF EXISTS alembic_version")

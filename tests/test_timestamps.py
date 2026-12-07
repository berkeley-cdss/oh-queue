"""Timestamps come from the app's clock (utcnow), never the database's now(),
whose time depends on the database's time zone."""

import datetime

from oh_queue.models import Assignment, Location, Ticket, TicketStatus, User, db, utcnow


def test_no_timestamp_is_made_by_the_database():
    for table in db.metadata.tables.values():
        for column in table.columns:
            if not isinstance(column.type, db.DateTime):
                continue
            assert column.server_default is None, column
            assert column.server_onupdate is None, column
            for default in (column.default, column.onupdate):
                assert default is None or default.is_callable or default.is_scalar, column


def make_ticket(**fields):
    user = User(email="alice@example.edu", name="Alice")
    assignment = Assignment(name="Hog", course="cs61a")
    location = Location(name="Cory", online=False, link="", course="cs61a")
    db.session.add_all([user, assignment, location])
    db.session.flush()
    ticket = Ticket(user_id=user.id, status=TicketStatus.pending, question="1", description="",
                    assignment_id=assignment.id, location_id=location.id, course="cs61a", **fields)
    db.session.add(ticket)
    db.session.commit()
    return ticket


def test_a_new_ticket_is_sorted_by_when_it_was_made(app):
    with app.app_context():
        before = utcnow()
        ticket = make_ticket()
        assert before <= ticket.created <= utcnow()
        assert ticket.sort_key == ticket.created


def test_a_ticket_made_with_a_time_is_sorted_by_that_time(app):
    created = datetime.datetime(2024, 1, 2, 3, 4, 5)
    with app.app_context():
        ticket = make_ticket(created=created)
        assert ticket.sort_key == created


def test_changing_a_ticket_records_when(app):
    with app.app_context():
        ticket = make_ticket()
        assert ticket.updated is None
        before = utcnow()
        ticket.status = TicketStatus.resolved
        db.session.commit()
        assert before <= ticket.updated <= utcnow()

import datetime
import enum
import functools
import inspect
import math
import random
import re
import threading
import time
from operator import or_
from urllib.parse import urlparse

from flask import Blueprint, abort, g, jsonify, render_template, request, url_for
from flask_login import current_user
from oh_queue import app, db
from oh_queue.api_keys import audit_log, authenticate, create_key, record_use, refuse_request
from oh_queue.login import forget_expired_sign_in
from oh_queue.models import (
    ApiKey,
    Assignment,
    ChatMessage,
    ConfigEntry,
    Group,
    GroupAttendance,
    GroupAttendanceStatus,
    GroupStatus,
    Heartbeat,
    Location,
    MagicWordFailure,
    Ticket,
    TicketEvent,
    TicketEventType,
    TicketStatus,
    User,
    active_statuses,
    in_course,
    staff_in,
    utcnow,
)
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from oh_queue.offering import OFFERING_URL_PREFIX, get_course, get_course_name, load_offering

# Each course's queue page and API live under /offerings/<canvas course id>/.
bp = Blueprint("offering", __name__, url_prefix=OFFERING_URL_PREFIX)


@bp.url_value_preprocessor
def pull_offering(endpoint, values):
    load_offering(values.pop("canvas_course_id"))


@bp.url_defaults
def add_offering(endpoint, values):
    if "offering" in g:
        values.setdefault("canvas_course_id", g.offering.canvas_id)


def public_user_json(user):
    """Who someone is, for people who can't see their details."""
    return {
        "id": user.id,
        "name": user.name,
        "shortName": user.short_name,
        "pronouns": user.pronouns,
        "isStaff": user.is_staff,
    }


def user_json(user):
    return {
        **public_user_json(user),
        "email": user.email,
        "call_url": user.call_url,
        "doc_url": user.doc_url,
    }


def message_json(message: ChatMessage):
    return {
        # How the chat tells which messages it hasn't seen.
        "id": message.id,
        "user": user_json(message.user),
        "body": message.body,
        "created": message.created.isoformat(),
    }


def with_chats(model):
    """The loader option that loads tickets' or groups' chats in one query
    for all of them, for queries whose results go out in full. Each message's
    sender comes with it (ChatMessage.user). Elsewhere a chat is loaded when
    it's sent (ticket_json, group_json): most tickets go out without one
    (public_ticket_json)."""
    return selectinload(model.messages)


def ticket_resolvers(tickets):
    """Who resolved each resolved ticket, by ticket ID, in one query: the
    helper isn't always who closed it (a student can resolve their own
    ticket). It's the last resolve event's user, last by ID: an event's time
    is when its transaction began, so a later resolve can have an earlier one."""
    ids = [ticket.id for ticket in tickets if ticket.status == TicketStatus.resolved]
    if not ids:
        return {}
    last_events = (
        db.session.query(db.func.max(TicketEvent.id))
        .filter(
            TicketEvent.ticket_id.in_(ids),
            TicketEvent.event_type == TicketEventType.resolve,
        )
        .group_by(TicketEvent.ticket_id)
    )
    rows = (
        db.session.query(TicketEvent.ticket_id, User)
        .join(User, TicketEvent.user_id == User.id)
        .filter(TicketEvent.id.in_(last_events))
        .all()
    )
    return dict(rows)


def ticket_resolver(ticket):
    return ticket_resolvers([ticket]).get(ticket.id)


def public_ticket_json(ticket, resolver=...):
    """Someone else's ticket, as the queue lists it: no student, description,
    chat or links. A field added here goes to everyone, so it names who
    resolved the ticket only when that was staff, not a student."""
    if resolver is ...:
        resolver = ticket_resolver(ticket)
    return {
        "id": ticket.id,
        "status": ticket.status.name,
        "user": None,
        "created": ticket.created.isoformat(),
        "sort_key": ticket.sort_key.isoformat(),
        "hold_time": ticket.hold_time and ticket.hold_time.isoformat(),
        "rerequest_time": ticket.rerequest_time and ticket.rerequest_time.isoformat(),
        "updated": ticket.updated and ticket.updated.isoformat(),
        "location_id": ticket.location_id,
        "assignment_id": ticket.assignment_id,
        "question": ticket.question,
        "helper": ticket.helper and public_user_json(ticket.helper),
        "resolver": resolver and resolver.is_staff and public_user_json(resolver) or None,
        "group_id": ticket.group.id if ticket.group else None,
        "messages": [],
    }


def ticket_json(ticket, resolver=...):
    """The ticket in full for those who may see it, otherwise as the queue
    lists it. Pass resolver (from ticket_resolvers) when sending many."""
    if resolver is ...:
        resolver = ticket_resolver(ticket)
    if not can_view_ticket(ticket):
        return public_ticket_json(ticket, resolver)
    return {
        **public_ticket_json(ticket, resolver),
        "user": user_json(ticket.user),
        "resolver": resolver and public_user_json(resolver),
        "rerequest_threshold": ticket.rerequest_threshold
        and ticket.rerequest_threshold.isoformat(),
        "description": ticket.description,
        "helper": ticket.helper and user_json(ticket.helper),
        "call_url": ticket.call_url,
        "doc_url": ticket.doc_url,
        "messages": [message_json(message) for message in ticket.messages],
    }


def assignment_json(assignment):
    return {"id": assignment.id, "name": assignment.name, "visible": assignment.visible}


def location_json(location, show_link=True):
    return {
        "id": location.id,
        "name": location.name,
        "visible": location.visible,
        "online": location.online,
        "asks_call_link": location.asks_call_link,
        # Usually the room's meeting link (see can_see_location_links).
        "link": location.link if show_link else "",
    }


def group_location_ids(group):
    """The locations whose links a group's members see: the group's own, and
    its live ticket's, which staff can move separately."""
    ids = {group.location_id}
    if group.ticket and group.ticket.status in active_statuses:
        ids.add(group.ticket.location_id)
    return ids


def own_location_ids():
    """The locations of the current user's live tickets and group, whose links
    they keep seeing after staff hide the location."""
    tickets = Ticket.query.filter(
        Ticket.course == get_course(),
        Ticket.user_id == current_user.id,
        Ticket.status.in_(active_statuses),
    )
    ids = {ticket.location_id for ticket in tickets}
    attendances = GroupAttendance.query.filter_by(
        user_id=current_user.id,
        course=get_course(),
        group_attendance_status=GroupAttendanceStatus.present,
    ).options(joinedload(GroupAttendance.group).joinedload(Group.ticket))
    for attendance in attendances:
        # Older data can leave someone present in a closed group.
        if attendance.group.group_status == GroupStatus.active:
            ids |= group_location_ids(attendance.group)
    return ids


def can_see_location_links():
    """Which locations' links the current user may see, as a function of the
    location: staff see every link; students see visible locations' links and
    their own tickets' and group's; signed-out visitors see none."""
    if not current_user.is_authenticated:
        return lambda location: False
    if current_user.is_staff:
        return lambda location: True
    own = own_location_ids()
    return lambda location: location.visible or location.id in own


# The biggest id a column can hold (a bigint), and as many digits as that has.
MAX_ID = 2**63 - 1
MAX_ID_DIGITS = len(str(MAX_ID))


def as_id(value):
    """A row id sent in a request, as a number: 5 from 5, 5.0, "5", "05" or
    " 5 ", and None from anything else (null, "abc", 5.5, true), so lookups
    and comparisons read ids the same way, and none reaches the database as
    text it can't compare with an id column. Ids too big for the database,
    or for int() to read, are None too."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        value = int(value) if value.is_integer() else None
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit() \
            and len(value.strip()) <= MAX_ID_DIGITS:
        value = int(value.strip())
    if isinstance(value, int) and 0 <= value <= MAX_ID:
        return value
    return None


def usable_location(location_id, current_id=None):
    """The course's location with this id, if the current user may put a ticket
    or group there, or join a group there: staff anywhere, students only in
    visible locations or the one it's already in, so they can't reach a hidden
    location's link (own_location_ids)."""
    location_id = as_id(location_id)
    if location_id is None:
        return None
    location = Location.query.filter_by(course=get_course(), id=location_id).one_or_none()
    if location and not (current_user.is_staff or location.visible or location.id == current_id):
        return None
    return location


def refused_location(data, current_id):
    """The warning for an update moving a ticket or group to a location the
    current user can't use, or None."""
    if "location_id" in data and usable_location(data["location_id"], current_id) is None:
        return socket_error("Unknown location (id: {})".format(data["location_id"]), category="warning")
    return None


def updated_location(location_id, current_id):
    location = usable_location(location_id, current_id)
    if location is None:
        abort(400, "Unknown location (id: {})".format(location_id))
    return location


def config_json():
    return {key: value for key, (value, public) in course_settings().items() if public}


def public_group_json(group: Group):
    """A group other students can join, as its card and page show it: no
    members' emails or links, and no group links or chat. A field added here
    goes to every signed-in student."""
    return {
        "id": group.id,
        # None for groups copied from the old sites without one.
        "created": group.created.isoformat() if group.created else None,
        # The group's page lists its members for students deciding whether
        # to join.
        "attendees": [
            group_attendance_json(attendance, public_user_json)
            for attendance in group.attendees
            if attendance.group_attendance_status == GroupAttendanceStatus.present
        ],
        "location_id": group.location_id,
        "ticket_id": group.ticket_id,
        "assignment_id": group.assignment_id,
        "question": group.question,
        "description": group.description,
        "group_status": group.group_status.name,
        "messages": [],
    }


def group_json(group: Group):
    if not has_group_access(group):
        return public_group_json(group)
    return {
        **public_group_json(group),
        "attendees": [
            group_attendance_json(attendance, user_json)
            for attendance in group.attendees
            if attendance.group_attendance_status == GroupAttendanceStatus.present
        ],
        "call_url": group.call_url,
        "doc_url": group.doc_url,
        "messages": [message_json(message) for message in group.messages],
    }


def group_attendance_json(attendance: GroupAttendance, serialize_user=user_json):
    return {
        "id": attendance.id,
        "group_id": attendance.group_id,
        "group_attendance_status": attendance.group_attendance_status.name,
        "user": serialize_user(attendance.user),
    }


def add_response(event, payload):
    g.response_buffer.append([event, payload])


def emit_event(ticket, event_type):
    emit_events([ticket], event_type)


def emit_events(tickets, event_type):
    """Record the event on each ticket and send them, in order. A bulk action
    passes all its tickets at once: the tickets stay locked until it commits,
    so it flushes once and reloads them in one pass, not once per ticket."""
    if not tickets:
        return
    db.session.add_all(
        TicketEvent(event_type=event_type, ticket=ticket, user=current_user, course=get_course())
        for ticket in tickets
    )
    # The caller commits once it has changed everything: a commit here would
    # release the locks get_tickets took, and a refusal partway through a bulk
    # action would leave the earlier tickets changed. Flushing and loading the
    # tickets again instead sends them as the database now has them, with
    # their helpers and history, as the commit used to. The same objects, so
    # the caller's own references see it too. No FOR UPDATE: get_tickets
    # already holds the locks.
    db.session.flush()
    (
        Ticket.query.filter(Ticket.id.in_([ticket.id for ticket in tickets]))
        .options(joinedload(Ticket.user, innerjoin=True))
        .options(joinedload(Ticket.helper))
        # members too, for checking who can see each group ticket
        .options(joinedload(Ticket.group).selectinload(Group.attendees))
        .options(with_chats(Ticket))
        .populate_existing()
        .all()
    )
    resolvers = ticket_resolvers(tickets)
    for ticket in tickets:
        add_response(
            "event",
            {"type": event_type.name, "ticket": ticket_json(ticket, resolvers.get(ticket.id))},
        )


def emit_group_event(group, event_type):
    add_response("group_event", {"type": event_type, "group": group_json(group)})


def current_user_state():
    """Who's signed in, for the page."""
    state = {}
    if forget_expired_sign_in():
        # The page tells them once, and shows them signed out.
        state["sign_in_expired"] = SIGN_IN_EXPIRED
    state["current_user"] = (
        {**user_json(current_user), "isAdmin": current_user.is_admin}
        if current_user.is_authenticated
        else None
    )
    return state


def tickets_state(entity=None):
    """The queue's tickets, for emit_state, with the ticket open on the page
    (``entity``) if it's no longer on the queue but the user may see it."""
    if not current_user.is_authenticated:
        # Signed-out visitors see how long the queue is, not what's on it.
        counts = dict(
            db.session.query(Ticket.status, db.func.count(Ticket.id))
            .filter(Ticket.status.in_(active_statuses), Ticket.course == get_course())
            .group_by(Ticket.status)
            .all()
        )
        return {
            "tickets": [],
            "ticket_counts": {status.name: counts.get(status, 0) for status in active_statuses},
        }
    tickets = (
        Ticket.query.filter(
            Ticket.status.in_(active_statuses), Ticket.course == get_course()
        )
        .options(joinedload(Ticket.user, innerjoin=True))
        .options(joinedload(Ticket.helper))
        # members too, for checking who can see each group ticket
        .options(joinedload(Ticket.group).selectinload(Group.attendees))
    )
    if current_user.is_staff:
        # Staff get every ticket in full. A student gets only their own one or
        # two, whose chats are loaded as they're sent.
        tickets = tickets.options(with_chats(Ticket))
    tickets = tickets.all()
    if entity not in tickets and isinstance(entity, Ticket):
        if can_view_ticket(entity):
            tickets.append(entity)
    return {"tickets": [ticket_json(ticket) for ticket in tickets]}


def emit_state(attrs, entity=None):
    state = {}
    if "tickets" in attrs:
        state.update(tickets_state(entity))
    if "assignments" in attrs:
        assignments = Assignment.query.filter_by(course=get_course()).all()
        state["assignments"] = [
            assignment_json(assignment) for assignment in assignments
        ]
    if "locations" in attrs:
        locations = Location.query.filter_by(course=get_course()).all()
        can_see_link = can_see_location_links()
        state["locations"] = [location_json(location, can_see_link(location)) for location in locations]
    if "config" in attrs:
        state["config"] = config_json()
    if "groups" in attrs:
        # Signed-out visitors can't join a group, so they don't see who's in one.
        groups = []
        if current_user.is_authenticated:
            groups = (
                Group.query.filter(
                    Group.group_status == GroupStatus.active,
                    Group.course == get_course(),
                )
                .options(selectinload(Group.attendees))
            )
            if current_user.is_staff:
                # As with the tickets: a student gets only their own group's chat.
                groups = groups.options(with_chats(Group))
            groups = groups.all()
        if entity not in groups and isinstance(entity, Group):
            if has_group_access(entity):
                groups.append(entity)
        state["groups"] = [group_json(group) for group in groups]
    if "current_user" in attrs:
        state.update(current_user_state())
    is_staff = current_user.is_authenticated and current_user.is_staff
    # With presence turned off, only staff get the counts: the page hides them
    # from everyone else, so they aren't sent either.
    if "presence" in attrs and (is_staff or presence_shown()):
        since = utcnow() - datetime.timedelta(seconds=30)
        online = Heartbeat.recent(get_course(), since)
        out = dict(students=online.filter(~staff_in(get_course())).count())
        # Who's helping someone, and staff with the queue open: names only,
        # together in one UNION query, rather than every active ticket and then
        # each one's helper.
        helping = (
            db.session.query(User.email, User.name)
            .join(Ticket, Ticket.helper_id == User.id)
            .filter(Ticket.status.in_(active_statuses), Ticket.course == get_course())
            .distinct()
        )
        online_staff = online.filter(staff_in(get_course())).with_entities(User.email, User.name)
        active_staff = {(email, name) for email, name in helping.union(online_staff)}
        out["staff"] = len(active_staff)
        # Only staff see who's online.
        if is_staff:
            # In order: a set's differs between server processes, and the page
            # tells an unchanged poll by its answer being the same.
            out["staff_list"] = sorted(active_staff)
        state["presence"] = out

    add_response("state", state)


# Every setting a course has, with its default and whether students can see it.
CONFIG_DEFAULTS = [
    ("welcome", "Welcome to the OH Queue!", True),
    ("is_queue_open", "true", True),
    ("description_required", "false", True),
    ("queue_magic_word_mode", "none", True),
    ("queue_magic_word_data", "", False),
    ("juggling_delay", "5", True),
    ("ticket_prompt", "", True),
    ("students_set_online_doc", "false", True),
    ("party_enabled", "false", True),
    ("allow_private_party_tickets", "true", True),
    ("party_name", "Party", True),
    ("default_description", "", True),
    ("show_presence", "true", True),
    ("enable_shuffle", "false", True),
    ("send_ticket_notifications", "true", True),
]


def init_config():
    """Give the course any setting it doesn't have yet, with its default: a new
    course gets them all, and one copied from the old queue gets the newer ones."""
    # Another page load of the course can add some of them first, and the
    # rollback drops all of this one's: so look again and add what it didn't
    # (during a deploy, a page load on the older release knows fewer settings).
    # Losing twice isn't a race, so that error is raised.
    for attempt in range(2):
        have = {key for (key,) in db.session.query(ConfigEntry.key).filter_by(course=get_course())}
        missing = [(key, value, public) for key, value, public in CONFIG_DEFAULTS if key not in have]
        # Every page load asks, so it only writes when a setting is missing.
        if not missing:
            return
        for key, value, public in missing:
            db.session.add(ConfigEntry(key=key, value=value, public=public, course=get_course()))
        try:
            db.session.commit()
            return
        except IntegrityError:
            db.session.rollback()
            if attempt:
                raise


# We run a React app, so serve index.html on all of a course's pages.
@bp.route("/")
@bp.route("/<path:path>")
def index(*args, **kwargs):
    init_config()

    return render_template(
        "index.html",
        course_name=get_course_name(),
        # Where the course's pages and API are, for the React app.
        base_path=url_for("offering.index").rstrip("/"),
    )


@app.before_request
def initialize_response_buffer():
    g.response_buffer = []
    # Read again by each request (course_settings): g outlives a request when
    # it runs in an app context that was already open, as in a test or a shell.
    g.pop("course_settings", None)


class RequestData(dict):
    """A request's JSON object. A field it lacks is a 400, for a malformed
    request, not a KeyError's 500; .get still gives None."""

    def __missing__(self, key):
        abort(400, f"The request has no {key}.")


def request_object(body):
    if not isinstance(body, dict):
        abort(400, "Send a JSON object.")
    return RequestData(body)


# The most ticket ids one request may name. A student's own tickets are one or
# two; staff act on at most the whole queue at once. Both stay well under the
# 32,767 parameters pg8000 can send in one query.
MAX_STUDENT_TICKET_IDS = 100
MAX_STAFF_TICKET_IDS = 5000


def request_ids(body):
    """A list of row ids, read as as_id reads them, no longer than the current
    user may send."""
    if not isinstance(body, list):
        abort(400, "Send a list of ids.")
    is_staff = current_user.is_authenticated and current_user.is_staff
    limit = MAX_STAFF_TICKET_IDS if is_staff else MAX_STUDENT_TICKET_IDS
    if len(body) > limit:
        abort(400, f"Send at most {limit} ids at once.")
    ids = [as_id(value) for value in body]
    if None in ids:
        abort(400, "Send a list of ids.")
    return ids


# How the api decorator reads an endpoint's argument, by the argument's name,
# so a request of the wrong shape is refused with a 400 before the endpoint
# reads it, instead of failing partway through with a 500.
REQUEST_READERS = {
    "data": request_object,
    "form": request_object,
    "ticket_ids": request_ids,
    # One row's id, or None for anything that isn't one, which the endpoint
    # answers as it does an id it doesn't know: the pages that send these
    # take them from their own URL, which anyone can type.
    "ticket_id": as_id,
    "group_id": as_id,
    "user_id": as_id,
    # Anything: the endpoint checks it itself.
    "body": lambda body: body,
}


def api(endpoint):
    def decorator(f):
        # The first: requires_ticket_access and requires_group_access add a second.
        parameter = next(iter(inspect.signature(f).parameters.values()), None)
        read = REQUEST_READERS[parameter.name] if parameter else None
        optional = parameter is not None and parameter.default is not inspect.Parameter.empty

        @functools.wraps(f)
        def handler():
            body = request.json
            try:
                if parameter is None or (body == {} and optional):
                    # The app sends {} for a request with nothing in it.
                    resp = f()
                else:
                    resp = f(read(body))
            except TicketsRefused:
                resp = socket_unauthorized()
            return jsonify({"action": resp, "updates": g.response_buffer})

        bp.add_url_rule(
            "/api/{}".format(endpoint), f.__name__, handler, methods=["POST"]
        )

        return f

    return decorator


def page_path(ticket_id=None, group_id=None):
    """A page of the course, as the React app's router names it: relative to
    the course's /offerings/<canvas course id>."""
    if ticket_id is not None:
        return f"/tickets/{ticket_id}/"
    if group_id is not None:
        return f"/groups/{group_id}/"
    return "/"


def socket_error(message, category="danger", ticket_id=None, group_id=None):
    return {
        "messages": [{"category": category, "text": message}],
        "redirect": page_path(ticket_id=ticket_id, group_id=group_id),
    }


# The longest a ticket's description may be. Every ticket's description goes to
# each staff member whenever their queue refreshes, so one huge description
# would slow the queue down for the whole course. The forms' copies of these
# limits are in src/limits.ts.
MAX_DESCRIPTION_LENGTH = 5000
# The length of the other text columns: questions, a group's description, chat
# messages, and the names of assignments and locations.
MAX_TEXT_LENGTH = 255

# The text fields that can be set on each kind of thing: field -> (what the
# warning calls it, its longest length, whether it may be null).
TICKET_TEXT = {
    "question": ("question", MAX_TEXT_LENGTH, False),
    "description": ("description", MAX_DESCRIPTION_LENGTH, True),
}
GROUP_TEXT = {
    "question": ("question", MAX_TEXT_LENGTH, False),
    "description": ("description", MAX_TEXT_LENGTH, False),
}
NAME_TEXT = {"name": ("name", MAX_TEXT_LENGTH, False)}
CHAT_TEXT = {"content": ("message", MAX_TEXT_LENGTH, False)}
# The most messages a ticket's or group's chat holds before students can't add
# more. Every message is loaded with its ticket or group on each poll, so an
# unbounded chat would slow the queue for all staff. Staff can always reply.
MAX_CHAT_MESSAGES = 200
# The description template is filled in for students who leave their
# description blank, so it has a ticket description's limit, and so do the
# other long messages staff write for everyone to see.
CONFIG_TEXT = {
    "default_description": ("description template", MAX_DESCRIPTION_LENGTH, False),
    "welcome": ("welcome message", MAX_DESCRIPTION_LENGTH, False),
    "ticket_prompt": ("ticket prompt", MAX_DESCRIPTION_LENGTH, False),
    "party_name": ("party name", MAX_TEXT_LENGTH, False),
    "queue_magic_word_data": ("magic word", MAX_TEXT_LENGTH, False),
}
# Settings that are on or off.
CONFIG_TOGGLES = {
    "is_queue_open", "description_required", "students_set_online_doc", "party_enabled",
    "allow_private_party_tickets", "show_presence", "enable_shuffle", "send_ticket_notifications",
}
MAGIC_WORD_MODES = {"none", "text", "timed_numeric"}
# The longest juggling delay, in minutes: a day. The form's copy is in src/limits.ts.
MAX_JUGGLING_DELAY = 24 * 60
# Every setting update_config changes; init_config makes them all.
CONFIG_KEYS = set(CONFIG_TEXT) | CONFIG_TOGGLES | {"queue_magic_word_mode", "juggling_delay"}


def text_error(data, fields, **page):
    """The warning for a field of ``data`` that isn't text (or is null where
    its column can't be) or is too long, so it gets a message instead of a 500
    from the database, or None. Fields not in ``data`` are fine. ``page`` is
    where the warning leaves the user (see page_path)."""
    for field, (label, limit, nullable) in fields.items():
        if field not in data:
            continue
        value = data[field]
        if value is None and nullable:
            continue
        if not isinstance(value, str):
            return socket_error(f"The {label} must be text.", category="warning", **page)
        if len(value) > limit:
            return socket_error(
                f"That {label} is too long: it can be at most {limit} characters.",
                category="warning",
                **page,
            )
    return None


def flags_error(data, *fields):
    """The warning for any of the fields that is in ``data`` but isn't true or
    false, or None."""
    for field in fields:
        if field in data and not isinstance(data[field], bool):
            return socket_error(f"{field} must be true or false.", category="warning")
    return None


def request_time(value):
    """An ISO 8601 time sent in a request, as the database stores times (UTC,
    without a time zone), or a 400 if it isn't one."""
    try:
        time_ = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        abort(400, "Send times in ISO 8601, such as 2026-08-19T17:00:00Z.")
    if time_.tzinfo is not None:
        time_ = time_.astimezone(datetime.UTC).replace(tzinfo=None)
    return time_


def socket_redirect(**kwargs):
    return {"redirect": page_path(**kwargs)}


SIGN_IN_EXPIRED = "Your sign-in expired, so you've been signed out. Log in again to keep going."


def socket_unauthorized():
    if forget_expired_sign_in():
        return socket_error(SIGN_IN_EXPIRED)
    return socket_error("You don't have permission to do that")


def logged_in(f):
    @functools.wraps(f)
    def wrapper(*args, **kwds):
        # Signed-in people outside the course were already turned away (login.py).
        if not current_user.is_authenticated:
            return socket_unauthorized()
        return f(*args, **kwds)

    return wrapper


def is_staff(f):
    @functools.wraps(f)
    def wrapper(*args, **kwds):
        if not (current_user.is_authenticated and current_user.is_staff):
            return socket_unauthorized()
        return f(*args, **kwds)

    return wrapper


def is_admin(f):
    """Only the course's admins: instructors and Lead TAs in bCourses."""
    @functools.wraps(f)
    def wrapper(*args, **kwds):
        if not (current_user.is_authenticated and current_user.is_admin):
            return socket_unauthorized()
        return f(*args, **kwds)

    return wrapper


def can_view_ticket(ticket: Ticket):
    """Whether to send the ticket in full: anyone who can change it, and its
    own student even after they leave its group."""
    return has_ticket_access(ticket) or (
        current_user.is_authenticated and ticket.user_id == current_user.id
    )


def has_ticket_access(ticket: Ticket):
    """Whether the current user may change the ticket: staff, or its owner."""
    if not current_user.is_authenticated or not ticket:
        return False
    return current_user.is_staff or owns_ticket(ticket)


def owns_ticket(ticket: Ticket):
    """Whether the ticket is the current user's: a group's ticket belongs to
    everyone in the group, and only to them. Its creator can't be left out of
    their own live ticket, since leaving the group deletes it
    (leave_current_groups)."""
    if not current_user.is_authenticated or not ticket:
        return False
    if ticket.group:
        return is_member_of(ticket.group)
    return ticket.user_id == current_user.id


def requires_ticket_access(f):
    @functools.wraps(f)
    def wrapper(*args, **kwds):
        data = args[0]
        ticket_id = as_id(data.get("id"))
        if ticket_id is None:
            abort(400, "Send the ticket's id.")
        ticket = Ticket.query.filter_by(id=ticket_id, course=get_course()).one_or_none()
        if not has_ticket_access(ticket):
            return socket_unauthorized()
        kwds["ticket"] = ticket
        return f(*args, **kwds)

    return wrapper


def has_group_access(group: Group):
    if not current_user.is_authenticated:
        return False
    if not group:
        return False
    if not (current_user.is_staff or is_member_of(group)):
        return False
    return True


def requires_group_access(f):
    @functools.wraps(f)
    def wrapper(*args, **kwds):
        data = args[0]
        group_id = as_id(data.get("id"))
        if group_id is None:
            abort(400, "Send the group's id.")
        group = Group.query.filter_by(id=group_id, course=get_course()).one_or_none()
        if not has_group_access(group):
            return socket_unauthorized()
        kwds["group"] = group
        return f(*args, **kwds)

    return wrapper


# A group whose members all close the queue, rather than leaving the group, is
# closed once none of them has had the course's queue open for this long: long
# enough for a laptop to sleep or someone to step out, short enough that the
# group is gone within the same office hours.
ABANDONED_GROUP_AGE = datetime.timedelta(hours=1)
# How often, in seconds, each course looks for abandoned groups, when an open
# page checks in (connect), so no scheduler is needed. Per server instance;
# instances that both look just find nothing the second time.
ABANDONED_GROUP_CHECK_INTERVAL = 5 * 60
# How soon, in seconds, a course looks again after a look failed: soon enough
# that a one-off error doesn't hold groups open for long, without repeating a
# lasting one on every check-in.
ABANDONED_GROUP_RETRY_INTERVAL = 60
_abandoned_groups_checked = {}
_abandoned_groups_lock = threading.Lock()


def close_abandoned_groups():
    """Close the course's groups none of whose members has had the queue open
    for ABANDONED_GROUP_AGE, at most every ABANDONED_GROUP_CHECK_INTERVAL.
    Groups younger than that are left alone, whoever has checked in."""
    course = get_course()
    now = time.monotonic()
    with _abandoned_groups_lock:
        checked = _abandoned_groups_checked.get(course)
        if checked is not None and now - checked < ABANDONED_GROUP_CHECK_INTERVAL:
            return
        _abandoned_groups_checked[course] = now
    try:
        _close_abandoned_groups(course)
    except Exception:
        # The page's check-in goes on without it, and the course looks again
        # after ABANDONED_GROUP_RETRY_INTERVAL.
        db.session.rollback()
        with _abandoned_groups_lock:
            if _abandoned_groups_checked.get(course) == now:
                _abandoned_groups_checked[course] = (
                    now - ABANDONED_GROUP_CHECK_INTERVAL + ABANDONED_GROUP_RETRY_INTERVAL
                )
        app.logger.exception("Couldn't close %s's abandoned groups", course)


def _close_abandoned_groups(course):
    cutoff = utcnow() - ABANDONED_GROUP_AGE
    recent = {user.id for user in Heartbeat.recent(course, cutoff)}
    # A group with no creation time (copied from the old sites) counts as old.
    # In order of id, as lock_membership locks them.
    groups = Group.query.filter(Group.course == course, Group.group_status == GroupStatus.active,
                                or_(Group.created.is_(None), Group.created < cutoff)).order_by(Group.id).all()
    for group in groups:
        lock_group(group)
        # A member may have left and closed it while this waited.
        if group.group_status != GroupStatus.active:
            continue
        if not any(attendance.group_attendance_status == GroupAttendanceStatus.present
                   and attendance.user_id in recent for attendance in group.attendees):
            # Not emitted: everyone's next check-in gets the groups as they are.
            delete_group_worker(group, emit=False)
    db.session.commit()


@api("connect")
def connect(data=None):
    if current_user.is_authenticated:
        Heartbeat.beat(current_user, get_course())
        try:
            db.session.commit()
        except IntegrityError:
            # Another tab made this person's first heartbeat in the course just now.
            db.session.rollback()
    close_abandoned_groups()

    entity_type = None

    if data:
        # The page's URL, such as /offerings/<canvas course id>/tickets/<id>/.
        url = data["url"]
        if not isinstance(url, str):
            abort(400, "The url must be text.")
        path = urlparse(url).path
        path = path.strip("/")
        parts = path.split("/")
        if len(parts) >= 2 and as_id(parts[-1]) is not None:
            entity_type = parts[-2]
            entity_id = as_id(parts[-1])

    if entity_type == "tickets":
        entity = Ticket.query.filter_by(course=get_course(), id=entity_id).one_or_none()
    elif entity_type == "groups":
        entity = Group.query.filter_by(course=get_course(), id=entity_id).one_or_none()
    else:
        entity = None

    emit_state(
        [
            "tickets",
            "assignments",
            "groups",
            "locations",
            "current_user",
            "config",
            "presence",
        ],
        entity,
    )


def get_magic_word(mode=None, data=None, time_offset=0):
    if mode is None:
        mode = config_value("queue_magic_word_mode")
    if mode == "none":
        return None

    if data is None:
        data = config_value("queue_magic_word_data")
    if mode == "text":
        return data
    if mode == "timed_numeric":
        # We don't need fancy ultra-secure stuff here
        # A basic server-side time-based, seeded RNG is enough
        # Seed data should be in the form 'a:b:c:d', where:
        # a: 8-byte seed (in hexadecimal)
        # b: Downsampling interval (in seconds)
        # c: Minimum generated number (in unsigned decimal)
        # d: Maximum generated number (in unsigned decimal)
        data = data.split(":")
        # Downsample time to allow for temporal leeway
        rand = random.Random()
        timestamp = time.time() // int(data[1])
        # Seeded RNG
        rand.seed("{}.{}".format(timestamp + time_offset, data[0]))
        return str(rand.randint(int(data[2]), int(data[3]))).zfill(len(data[3]))
    raise Exception("Unrecognized queue magic word mode")


def magic_word_mode():
    return config_value("queue_magic_word_mode")


def check_magic_word(magic_word, mode):
    if mode == "none":
        return True
    data = config_value("queue_magic_word_data")
    if mode == "timed_numeric":
        # Allow for temporal leeway from lagging clients/humans
        for offset in (0, -1, 1):
            if get_magic_word(mode, data, time_offset=offset) == magic_word:
                return True
        return False
    # Trimmed like the word sent (see magic_word_error), so a space saved by
    # staff doesn't lock everyone out.
    return get_magic_word(mode, data).strip() == magic_word


# Wrong magic words one person may send in a course before they're refused there for a while, so
# a script can't try codes until one works (timed_numeric has 10,000, three of
# which work at a time).
MAGIC_WORD_FAILURE_LIMIT = 5
MAGIC_WORD_FAILURE_WINDOW = datetime.timedelta(minutes=15)


def magic_word_retry_after(now, attempt=None):
    """Seconds until the current user may try a magic word in this course: 0
    if they may now. They're refused while their latest
    MAGIC_WORD_FAILURE_LIMIT wrong words, besides ``attempt``, are all from the
    last MAGIC_WORD_FAILURE_WINDOW."""
    query = MagicWordFailure.query.filter(
        MagicWordFailure.course == get_course(),
        MagicWordFailure.user_id == current_user.id,
        MagicWordFailure.time > now - MAGIC_WORD_FAILURE_WINDOW,
    )
    if attempt is not None:
        query = query.filter(MagicWordFailure.id != attempt.id)
    times = [
        at for (at,) in query.with_entities(MagicWordFailure.time)
        .order_by(MagicWordFailure.time.desc())
        .limit(MAGIC_WORD_FAILURE_LIMIT)
    ]
    if len(times) < MAGIC_WORD_FAILURE_LIMIT:
        return 0
    # Requests sent at once can count a guess from just after ``now``, which
    # would make the wait a little longer than the window.
    wait = min(times[-1] + MAGIC_WORD_FAILURE_WINDOW - now, MAGIC_WORD_FAILURE_WINDOW)
    return max(math.ceil(wait.total_seconds()), 1)


def start_magic_word_attempt(now):
    """Count a magic word as wrong before it's checked, and commit it, so
    requests sent at once each see the others' and at most
    MAGIC_WORD_FAILURE_LIMIT of them are checked. Also forgets everyone's
    wrong words that have left the window."""
    MagicWordFailure.query.filter(MagicWordFailure.time <= now - MAGIC_WORD_FAILURE_WINDOW).delete(
        synchronize_session=False
    )
    attempt = MagicWordFailure(course=get_course(), user_id=current_user.id, time=now)
    db.session.add(attempt)
    db.session.commit()
    return attempt


def forget_magic_word_attempt(attempt):
    """The word was right, or wasn't checked: it doesn't count."""
    db.session.delete(attempt)
    db.session.commit()


def forget_magic_word_failures():
    """Let everyone in the course try the new magic word: words typed for the
    old one, or while it was changing, don't count against it. Committed with
    the new word."""
    MagicWordFailure.query.filter_by(course=get_course()).delete(synchronize_session=False)


def wait_text(seconds):
    """How long to wait, for a person: "45 seconds", "1 minute", "12 minutes"."""
    if seconds < 60:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    minutes = math.ceil(seconds / 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


MISSING_MAGIC_WORD = "Type the magic word. If there's nowhere to type it, reload the page."


def magic_word_error(magic_word):
    """The warning for a wrong magic word, or for someone who has typed too
    many lately, or None if it's right (or the course has none). Needed to
    make a ticket, and in party mode to make or join a group."""
    # Phone keyboards add a space after a tapped suggestion, and the magic
    # word field is text, which shows them.
    if isinstance(magic_word, str):
        magic_word = magic_word.strip()
    # Read once, so the whole request is judged under one mode.
    mode = magic_word_mode()
    # With no magic word to guess, wrong guesses from before don't matter.
    if mode == "none":
        return None
    # Checked before the magic word, so a limited person can't keep guessing.
    now = utcnow()
    retry_after = magic_word_retry_after(now)
    # No magic word isn't a guess: a page opened before staff turned the
    # magic word on has nowhere to type one.
    attempt = None
    if not retry_after and magic_word:
        attempt = start_magic_word_attempt(now)
        # Checked again with the attempt counted, for requests sent at once.
        retry_after = magic_word_retry_after(now, attempt)
        if retry_after:
            forget_magic_word_attempt(attempt)
    if retry_after:
        return socket_error(f"Too many wrong magic words. Try again in {wait_text(retry_after)}.",
                            category="warning")
    if not check_magic_word(magic_word, mode):
        if not magic_word:
            # As from a page opened before the magic word was needed.
            return socket_error(MISSING_MAGIC_WORD, category="warning")
        return socket_error("Invalid magic_word", category="warning")
    if attempt is not None:
        forget_magic_word_attempt(attempt)
    return None


@api("refresh_magic_word")
@is_staff
def refresh_magic_word():
    return {"magic_word": get_magic_word()}


def lock_rows(model, row_id):
    """Lock a row until the request commits, so requests checking and then
    changing what it holds take turns. FOR NO KEY UPDATE: rows that refer to
    it, like ticket events naming a user, can still be written meanwhile.
    (SQLite, which the tests use, has no row locks and runs one write at a
    time anyway.)"""
    db.session.execute(row_lock(model, row_id))


def row_lock(model, row_id):
    return db.select(model.id).where(model.id == row_id).with_for_update(key_share=True)


def lock_current_user():
    """For a check that the current user isn't already on the queue, made
    before adding a ticket for them: without it, two requests at once (a
    double submit, or a ticket and a group ticket) could both pass it."""
    lock_rows(User, current_user.id)


def lock_membership(*joining):
    """Lock the current user, then the groups they're in and any they're
    joining, for a change to which groups they're in. Without it, two tabs
    creating or joining groups at once could each leave the old group and put
    them in a new one, leaving them in two; and someone could join a group as
    its last member left and closed it. The user first, then the groups in
    order of id, as create_group_ticket does, so requests wait on each other
    rather than deadlock. Locking the user keeps them from joining another
    group meanwhile, as only they add themselves to one; staff can still close
    one of their groups, so leave_current_groups looks again once it holds the
    groups' locks."""
    lock_current_user()
    group_ids = {attendance.group_id for attendance in current_attendances()}
    group_ids.update(group.id for group in joining)
    for group_id in sorted(group_ids):
        lock_rows(Group, group_id)


def lock_group(group):
    """Lock a group before changing it or its ticket, and load it again as the
    lock found it. A change to both writes the ticket first, so without the
    group's lock it could take the ticket while a member leaving
    (leave_current_groups) holds the group and waits on the ticket: a
    deadlock. Group first, then its ticket, as everyone does."""
    lock_rows(Group, group.id)
    db.session.refresh(group)
    if group.ticket:
        db.session.refresh(group.ticket)


def current_attendances():
    # Only this course's: one person can be in a group in each of their courses.
    return GroupAttendance.query.filter_by(
        user_id=current_user.id,
        course=get_course(),
        group_attendance_status=GroupAttendanceStatus.present,
    ).populate_existing().all()


@api("create")
@logged_in
def create(form):
    """Stores a new ticket to the persistent database, and emits it to all
    connected clients.
    """
    is_open = config_value("is_queue_open") == "true"
    party_on = party_enabled()
    private_party_tickets_allowed = config_value("allow_private_party_tickets") == "true"
    if not is_open or (party_on and not private_party_tickets_allowed):
        return socket_error("The queue is closed", category="warning")
    refused = magic_word_error(form.get("magic_word"))
    if refused:
        return refused
    # Held until the ticket is added: nothing below commits before then.
    lock_current_user()
    my_ticket = Ticket.for_user(current_user)
    if my_ticket:
        return socket_error(
            "You are already on the queue",
            category="warning",
            ticket_id=my_ticket.id,
        )
    too_long = text_error(form, TICKET_TEXT)
    if too_long:
        return too_long
    # As a number, as create_group reads it: the form sends it as text, which
    # Postgres won't compare with the id column.
    assignment_id = as_id(form.get("assignment_id"))
    location_id = form.get("location_id")
    question = form.get("question")
    description = form.get("description") or config_value("default_description")
    # The default too, in case it was saved before descriptions had a limit.
    too_long = text_error({"description": description}, TICKET_TEXT)
    if too_long:
        return too_long

    call_link = form.get("call-link", "")
    doc_link = form.get("doc-link", "")

    location = usable_location(location_id)
    if not location:
        return socket_error(
            "Unknown location (id: {})".format(location_id), category="warning"
        )

    # Only the links the form asks for are checked: the rest are dropped.
    call_link, doc_link = asked_for_links(location, call_link, doc_link)
    refused = link_type_error(form) or call_link_error(call_link, location)
    if refused:
        return refused
    call_link = process_call_link(call_link, location)
    doc_link = add_scheme(doc_link)
    if link_too_long(call_link, doc_link):
        return link_too_long_error()

    # Create a new ticket and add it to persistent storage
    if assignment_id is None or location_id is None or not question:
        return socket_error("You must fill out all the fields", category="warning")

    assignment = Assignment.query.filter_by(
        course=get_course(), id=assignment_id
    ).one_or_none()
    if not assignment:
        return socket_error(
            "Unknown assignment (id: {})".format(assignment_id), category="warning"
        )

    ticket = Ticket(
        status=TicketStatus.pending,
        user=current_user,
        assignment=assignment,
        location=location,
        question=question,
        description=description,
        course=get_course(),
        call_url=call_link,
        doc_url=doc_link,
    )

    db.session.add(ticket)
    db.session.commit()

    emit_event(ticket, TicketEventType.create)
    db.session.commit()
    return socket_redirect(ticket_id=ticket.id)


class TicketsRefused(Exception):
    """Raised by get_tickets for a student's request naming someone else's
    ticket; the api decorator answers it as a refusal."""


def owned_by_current_user():
    """owns_ticket as SQL: a ticket with a group is its present members',
    and one without is its creator's."""
    in_group = db.exists().where(Group.ticket_id == Ticket.id)
    member = db.exists().where(
        Group.ticket_id == Ticket.id,
        GroupAttendance.group_id == Group.id,
        GroupAttendance.user_id == current_user.id,
        GroupAttendance.group_attendance_status == GroupAttendanceStatus.present,
    )
    return db.or_(db.and_(~in_group, Ticket.user_id == current_user.id), member)


def get_tickets(ticket_ids):
    """The tickets, locked until the request commits, so what an action checks
    and decides from them is still true when it writes: no one else can take,
    hold or close one in between. In order of id, so two actions on the same
    tickets take them in the same order rather than each waiting on the other.
    Only the tickets' rows, so a relationship joined onto them can't make
    Postgres refuse the lock (it can't lock the nullable side of an outer
    join). A request's ids that aren't a list of ids are a 400.

    A student's request is refused (TicketsRefused) without locking anything
    if it names a ticket that isn't theirs, so it can't hold up other people's
    tickets. The check reads only ids, so nothing it saw is reused after the
    lock: endpoints check owns_ticket again on what the lock read."""
    tickets = Ticket.query.filter(Ticket.id.in_(request_ids(ticket_ids)), Ticket.course == get_course())
    if not current_user.is_staff and tickets.filter(~owned_by_current_user()).with_entities(Ticket.id).first():
        raise TicketsRefused()
    return (
        tickets
        .order_by(Ticket.id)
        .with_for_update(of=Ticket)
        .populate_existing()
        .all()
    )


def someone_elses(ticket):
    """Whether another staff member is helping the ticket or holding it for
    later: juggled or rerequested tickets keep their helper."""
    return ticket.helper_id is not None and ticket.helper_id != current_user.id


def refused_tickets(tickets, one, many):
    """A refusal of a staff action on these tickets, none of which it changed:
    ``one`` says why for a single ticket, ``many`` for several."""
    return {
        "messages": [{
            "category": "warning",
            "text": one if len(tickets) == 1 else many,
            "ttl": 3000,
        }],
        "redirect": "/",
    }


def get_next_ticket(location=None):
    """Return the user's first assigned but unresolved ticket.
    If none exist, return the first pending student re-request.
    If none exist, return to the first unassigned ticket.

    If a location is passed in, only returns a next ticket from
    provided location.
    """
    ticket = Ticket.query.filter(
        Ticket.helper_id == current_user.id,
        Ticket.status == TicketStatus.assigned,
        Ticket.course == get_course(),
    ).first()
    if not ticket:
        ticket = Ticket.query.filter(
            Ticket.status == TicketStatus.rerequested,
            Ticket.helper_id == current_user.id,
            Ticket.course == get_course(),
        ).order_by(Ticket.sort_key)
        ticket = ticket.first()
    if not ticket:
        ticket = Ticket.query.filter(
            Ticket.status == TicketStatus.rerequested,
            Ticket.helper_id.is_(None),
            Ticket.course == get_course(),
        ).order_by(Ticket.sort_key)
        ticket = ticket.first()
    if not ticket:
        ticket = Ticket.query.filter(
            Ticket.status == TicketStatus.pending, Ticket.course == get_course()
        ).order_by(Ticket.sort_key)
        if location:
            ticket = ticket.filter(Ticket.location == location)
        ticket = ticket.first()
    if ticket:
        return socket_redirect(ticket_id=ticket.id)
    else:
        return socket_redirect()


@api("next")
@is_staff
def next_ticket(ticket_ids):
    return get_next_ticket()


def is_member_of(group):
    return any(
        attendance.user_id == current_user.id
        for attendance in group.attendees
        if attendance.group_attendance_status == GroupAttendanceStatus.present
    )


def open_to_students(tickets):
    """The tickets the current user may still delete or resolve. Students can
    only take a ticket off the queue, not undo help they got, and one already
    closed (a second click, or a TA resolving it first) is left as it is."""
    if current_user.is_staff:
        return tickets
    return [ticket for ticket in tickets if ticket.status in active_statuses]


@api("delete")
@logged_in
def delete(ticket_ids):
    tickets = get_tickets(ticket_ids)
    if not all(has_ticket_access(ticket) for ticket in tickets):
        return socket_unauthorized()
    tickets = open_to_students(tickets)
    for ticket in tickets:
        ticket.status = TicketStatus.deleted
    emit_events(tickets, TicketEventType.delete)
    db.session.commit()


@api("resolve")
@logged_in
def resolve(data):
    """Gets ticket_ids and an optional argument 'local'.
    Resolves all ticket_ids. If 'local' is set, then
    will only return a next ticket from the same location
    where the last ticket was resolved from.
    """
    ticket_ids = data.get("ticket_ids")
    local = data.get("local", False)
    location = None
    tickets = get_tickets(ticket_ids)
    if not all(has_ticket_access(ticket) for ticket in tickets):
        return socket_unauthorized()
    tickets = open_to_students(tickets)
    for ticket in tickets:
        ticket.status = TicketStatus.resolved
        if local:
            location = ticket.location
    emit_events(tickets, TicketEventType.resolve)
    db.session.commit()
    if not current_user.is_staff:
        # The next ticket is staff's to take, and is likely someone else's.
        return socket_redirect()
    return get_next_ticket(location)


@api("juggle")
@is_staff
def juggle(data):
    """
    Gets ticket_ids and places them all on the juggle queue for the corresponding staff member
    """
    ticket_ids = data.get("ticket_ids")
    requested = get_tickets(ticket_ids)
    # One they already put on hold, as after a double click, is left as it is.
    tickets = [
        ticket
        for ticket in requested
        if not (ticket.status == TicketStatus.juggled and ticket.helper_id == current_user.id)
    ]
    # Only tickets they're helping. From a page that hasn't caught up, anything
    # else would bring back a closed ticket, hold one someone else has or nobody
    # has, or undo the student asking for help again.
    if any(
        ticket.status != TicketStatus.assigned or ticket.helper_id != current_user.id
        for ticket in tickets
    ):
        return refused_tickets(
            requested,
            "This ticket is no longer yours to put on hold: it was closed, someone else has it, "
            "or the student asked for help again.",
            "One of these tickets is no longer yours to put on hold: it was closed, someone else "
            "has it, or the student asked for help again. None of them were changed.",
        )
    if not tickets:
        return get_next_ticket()
    location = None
    delay = datetime.timedelta(minutes=int(config_value("juggling_delay")))
    for ticket in tickets:
        ticket.status = TicketStatus.juggled
        ticket.hold_time = utcnow()
        ticket.rerequest_threshold = ticket.hold_time + delay
        location = ticket.location
    emit_events(tickets, TicketEventType.juggle)
    db.session.commit()
    return get_next_ticket(location)


@api("assign")
@is_staff
def assign(body):
    """Help tickets: a list of their ids, or {"ticket_ids": [...],
    "take_over_from": <helper id>} from the Reassign button, which asks first
    and so may take a ticket from the staff member helping it. Only from that
    one, and only while they're helping it: if it changed hands or went on
    hold after the page loaded, it's refused, so no one loses a ticket the
    confirm didn't name. Help and help all refuse any ticket someone else has."""
    if isinstance(body, dict):
        ticket_ids, take_over_from = body.get("ticket_ids"), as_id(body.get("take_over_from"))
    else:
        ticket_ids, take_over_from = body, None
    tickets = get_tickets(ticket_ids)
    # All of them first, so a refusal leaves every ticket as it was.
    # A page that hasn't caught up yet may still list a ticket the student
    # deleted or someone resolved: helping it would put it back on the queue.
    if any(ticket.status not in active_statuses for ticket in tickets):
        return refused_tickets(
            tickets,
            "This ticket has already been closed.",
            "One of these tickets has already been closed, so none of them were assigned.",
        )

    # Including one another staff member has on hold: taking a hold is Take
    # over (release_holds), which asks first.
    def may_take(ticket):
        return (
            take_over_from is not None
            and ticket.status == TicketStatus.assigned
            and ticket.helper_id == take_over_from
        )

    if any(someone_elses(ticket) and not may_take(ticket) for ticket in tickets):
        if take_over_from is not None:
            return refused_tickets(
                tickets,
                "This ticket has changed hands or gone on hold since your page loaded, so it "
                "wasn't reassigned.",
                "One of these tickets has changed hands or gone on hold since your page loaded, "
                "so none of them were reassigned.",
            )
        return refused_tickets(
            tickets,
            "This ticket has already been assigned to another staff member.",
            "One of these tickets has already been assigned to another staff member, "
            "so none of them were assigned.",
        )
    # One already theirs, as after a double click: no second assign in its history.
    tickets = [
        ticket
        for ticket in tickets
        if not (ticket.status == TicketStatus.assigned and ticket.helper_id == current_user.id)
    ]
    for ticket in tickets:
        ticket.status = TicketStatus.assigned
        ticket.helper_id = current_user.id
    emit_events(tickets, TicketEventType.assign)
    db.session.commit()


@api("return_to")
@is_staff
def return_to(ticket_ids):
    """Continue helping tickets the current user put on hold. Taking over
    someone else's is release_holds, which asks first."""
    # One already back with them, as after a double click, is left as it is
    # rather than given a second return_to in its history.
    requested = get_tickets(ticket_ids)
    tickets = [
        ticket
        for ticket in requested
        if not (ticket.status == TicketStatus.assigned and ticket.helper_id == current_user.id)
    ]
    if any(
        ticket.helper_id != current_user.id
        or ticket.status not in (TicketStatus.juggled, TicketStatus.rerequested)
        for ticket in tickets
    ):
        return refused_tickets(
            requested,
            "This ticket is no longer yours to continue: someone else has it, or it was closed.",
            "One of these tickets is no longer yours to continue: someone else has it, or it "
            "was closed. None of them were changed.",
        )
    for ticket in tickets:
        ticket.status = TicketStatus.assigned
    emit_events(tickets, TicketEventType.return_to)
    db.session.commit()


@api("rerequest")
@logged_in
def rerequest(data):
    ticket_ids = data.get("ticket_ids")
    tickets = get_tickets(ticket_ids)
    # Asking for help again is the student's or group's call, not staff's.
    # Only juggled tickets have a threshold, and only after it passes.
    if not all(
        owns_ticket(ticket)
        and ticket.status == TicketStatus.juggled
        and ticket.rerequest_threshold is not None
        and ticket.rerequest_threshold <= utcnow()
        for ticket in tickets
    ):
        return socket_unauthorized()
    for ticket in tickets:
        ticket.status = TicketStatus.rerequested
        ticket.rerequest_time = utcnow()
    emit_events(tickets, TicketEventType.rerequest)
    db.session.commit()


@api("cancel_rerequest")
@logged_in
def cancel_rerequest(data):
    ticket_ids = data.get("ticket_ids")
    tickets = get_tickets(ticket_ids)
    if not all(
        owns_ticket(ticket) and ticket.status == TicketStatus.rerequested
        for ticket in tickets
    ):
        return socket_unauthorized()
    for ticket in tickets:
        ticket.status = TicketStatus.juggled
    emit_events(tickets, TicketEventType.juggle)
    db.session.commit()


@api("release_holds")
@is_staff
def release_holds(data):
    ticket_ids = data.get("ticket_ids")
    to_me = data.get("to_me")
    tickets = [
        ticket
        for ticket in get_tickets(ticket_ids)
        if ticket.status in [TicketStatus.juggled, TicketStatus.rerequested]
    ]
    for ticket in tickets:
        ticket.helper_id = current_user.id if to_me else None
    emit_events(tickets, TicketEventType.hold_released)
    db.session.commit()

    return socket_redirect()


@api("unassign")
@is_staff
def unassign(ticket_ids):
    tickets = get_tickets(ticket_ids)
    for ticket in tickets:
        ticket.status = TicketStatus.pending
        ticket.helper_id = None
    emit_events(tickets, TicketEventType.unassign)
    db.session.commit()


@api("shuffle_tickets")
@is_staff
def shuffle_tickets(ticket_ids):
    tickets = get_tickets(ticket_ids)
    ticket_sort_keys = [ticket.sort_key for ticket in tickets]
    random.shuffle(ticket_sort_keys)
    for ticket, sort_key in zip(tickets, ticket_sort_keys):
        ticket.sort_key = sort_key
    emit_events(tickets, TicketEventType.shuffled)
    db.session.commit()


@api("unshuffle_tickets")
@is_staff
def unshuffle_tickets(ticket_ids):
    tickets = get_tickets(ticket_ids)
    for ticket in tickets:
        ticket.sort_key = ticket.created
    emit_events(tickets, TicketEventType.unshuffled)
    db.session.commit()


@api("load_ticket")
@logged_in
def load_ticket(ticket_id):
    """A ticket the page doesn't have, such as an old one opened from a ticket
    history: off the queue, so no poll sends it until the page's URL names it
    (tickets_state). Only to whoever connect would send it to, and otherwise
    the same answer as a ticket that doesn't exist, so no one learns which
    ids are someone else's."""
    if not ticket_id:
        return socket_error("Invalid ticket ID")
    ticket = Ticket.query.filter_by(course=get_course(), id=ticket_id).one_or_none()
    if ticket and can_view_ticket(ticket):
        return ticket_json(ticket)


def apply_ticket_update(data, ticket):
    if "description" in data:
        ticket.description = data["description"]
    if "location_id" in data:
        location = updated_location(data["location_id"], ticket.location_id)
        if location.id != ticket.location_id:
            # The ticket's form sends its location with every change, so only
            # when it moves.
            ticket.call_url, ticket.doc_url = links_for_move(ticket, location)
        ticket.location = location
        ticket.call_url = call_link_for_move(ticket.call_url, ticket.location)
    if "call-link" in data:
        # call_link_update_error has refused a call link the location doesn't ask for.
        ticket.call_url = process_call_link(data["call-link"], ticket.location)
    if "assignment_id" in data:
        ticket.assignment = Assignment.query.filter_by(
            course=get_course(), id=as_id(data["assignment_id"])
        ).one()
    if "question" in data:
        ticket.question = data["question"]
    if current_user.is_staff:
        if "sort_key" in data:
            ticket.sort_key = request_time(data["sort_key"])


@api("update_ticket")
@requires_ticket_access
def update_ticket(data, ticket):
    # Locked, so it can't be resolved or deleted between this check and the
    # edit. A closed ticket is a record of the help given, as staff and the
    # export see it: a page left open on it can't rewrite it.
    ticket = get_tickets([ticket.id])[0]
    if ticket.status not in active_statuses:
        return socket_error("This ticket is closed, so it can't be changed.", category="warning",
                            ticket_id=ticket.id)
    refused = (
        refused_location(data, ticket.location_id)
        or group_ticket_move_error(data, ticket)
        or assignment_error(data, ticket_id=ticket.id)
        or text_error(data, TICKET_TEXT, ticket_id=ticket.id)
        or call_link_update_error(data, ticket)
    )
    if refused:
        return refused
    apply_ticket_update(data, ticket)
    emit_event(ticket, TicketEventType.update)
    db.session.commit()
    return ticket_json(ticket)


@api("add_assignment")
@is_staff
def add_assignment(data):
    too_long = text_error(data, NAME_TEXT)
    if too_long:
        return too_long
    name = data["name"]
    assignment = Assignment(name=name, course=get_course())
    db.session.add(assignment)
    db.session.commit()

    emit_state(["assignments"])
    db.session.refresh(assignment)
    return assignment_json(assignment)


@api("update_assignment")
@is_staff
def update_assignment(data):
    too_long = text_error(data, NAME_TEXT)
    if too_long:
        return too_long
    assignment = Assignment.query.filter_by(course=get_course(), id=as_id(data["id"])).one_or_none()
    if assignment is None:
        abort(404, "No such assignment.")
    refused = flags_error(data, "visible")
    if refused:
        return refused
    if "name" in data:
        assignment.name = data["name"]
    if "visible" in data:
        assignment.visible = data["visible"]
    db.session.commit()

    emit_state(["assignments"])
    return assignment_json(assignment)


@api("add_location")
@is_staff
def add_location(data):
    too_long = text_error(data, NAME_TEXT)
    if too_long:
        return too_long
    name = data["name"]
    location = Location(name=name, course=get_course(), link="", online=False)
    db.session.add(location)
    db.session.commit()

    emit_state(["locations"])
    db.session.refresh(location)
    return location_json(location)


@api("update_location")
@is_staff
def update_location(data):
    location = Location.query.filter_by(id=as_id(data["id"]), course=get_course()).one_or_none()
    if location is None:
        abort(404, "No such location.")
    refused = flags_error(data, "visible", "online", "asks_call_link")
    if "link" in data and not isinstance(data["link"], str):
        refused = socket_error("The link must be text.", category="warning")
    if refused:
        return refused
    link = add_scheme(data["link"]) if "link" in data else location.link
    if link_too_long(link):
        return link_too_long_error()
    too_long = text_error(data, NAME_TEXT)
    if too_long:
        return too_long
    if "name" in data:
        location.name = data["name"]
    if "visible" in data:
        location.visible = data["visible"]
    if "asks_call_link" in data:
        location.asks_call_link = data["asks_call_link"]
    location.link = link
    if "online" in data:
        location.online = data["online"]
    if location.link:
        location.online = True
    db.session.commit()

    emit_state(["locations"])
    return location_json(location)


def party_enabled():
    return config_value("party_enabled") == "true"


def course_settings():
    """The course's settings, key to (value, public), read once per request
    (each request has its own g): one request can check several. Only
    update_config changes them, and it reads them again under its lock;
    init_config adds them, before a page load reads any."""
    cached = g.get("course_settings")
    if cached is None or cached[0] != get_course():
        remember_settings(ConfigEntry.query.filter_by(course=get_course()))
        cached = g.course_settings
    return cached[1]


def settings_of(entries):
    # Values, not the rows: a commit expires rows, and each would be read again.
    return get_course(), {entry.key: (entry.value, entry.public) for entry in entries}


def remember_settings(entries):
    g.course_settings = settings_of(entries)


def config_value(key):
    return course_settings()[key][0]


def presence_shown():
    """Whether the course shows presence to students. A course nobody has
    loaded a page of has no settings saved yet (init_config adds them), but a
    poll can still reach it: it gets the default."""
    default = next(value for key, value, _ in CONFIG_DEFAULTS if key == "show_presence")
    return course_settings().get("show_presence", (default, True))[0] == "true"


def unknown_setting_error(keys):
    """The warning for a setting name the course doesn't have, or None."""
    unknown = sorted(key for key in keys if key not in CONFIG_KEYS)
    if unknown:
        return socket_error(f"There's no setting called {unknown[0]!r}.", category="warning")
    return None


def config_error(config):
    """The warning for settings that aren't valid, which would break the
    course's queue until fixed, or None."""
    unknown = unknown_setting_error(config)
    if unknown:
        return unknown
    too_long = text_error(config, CONFIG_TEXT)
    if too_long:
        return too_long
    for key in CONFIG_TOGGLES & config.keys():
        if config[key] not in ("true", "false"):
            return socket_error(f"The {key} setting must be true or false.", category="warning")
    if "juggling_delay" in config:
        delay = config["juggling_delay"]
        # isdecimal, not isdigit: int() refuses some digits, like superscripts.
        # The length first: int() refuses strings of more than 4,300 digits.
        if (not (delay.isascii() and delay.isdecimal()) or len(delay) > len(str(MAX_JUGGLING_DELAY))
                or int(delay) > MAX_JUGGLING_DELAY):
            return socket_error(f"The juggling delay must be a whole number of minutes from 0 to "
                                f"{MAX_JUGGLING_DELAY}.", category="warning")
    mode = config.get("queue_magic_word_mode")
    if mode is not None and mode not in MAGIC_WORD_MODES:
        return socket_error("The magic word must be none, text or timed_numeric.", category="warning")
    if mode is None and "queue_magic_word_data" in config:
        mode = config_value("queue_magic_word_mode")
        if mode == "timed_numeric":
            # The data is the time-based code's seed, which the server makes.
            return socket_error("The time-based magic word is made by the queue, so it can't be set.",
                                category="warning")
    if mode == "text":
        if "queue_magic_word_data" in config:
            word = config["queue_magic_word_data"]
        else:
            # The saved data is the word unless it's the time-based mode's seed,
            # which nobody knows. (Turning that mode off clears its seed.)
            word = ""
            if config_value("queue_magic_word_mode") != "timed_numeric":
                word = config_value("queue_magic_word_data")
        if not word.strip():
            return socket_error("Type the magic word students should use.", category="warning")
    if "party_name" in config and not config["party_name"].strip():
        return socket_error("The party name can't be empty.", category="warning")
    return None


# What update_config gets for an empty body, for which the api decorator
# passes nothing: unlike a null body, which it passes as None.
EMPTY_BODY = object()


def config_from_request(data):
    """The settings an update_config request sends, as (settings, None), or
    (None, the warning) if it isn't well formed."""
    if data is EMPTY_BODY:
        return {}, None

    def malformed():
        return socket_error("Send each setting's key and value.", category="warning")

    def not_text():
        return socket_error("Setting names must be text.", category="warning")

    if not isinstance(data, dict):
        return None, malformed()
    if "keys" in data:
        keys, values = data["keys"], data.get("values")
        if not isinstance(keys, list) or not isinstance(values, list) or len(keys) != len(values):
            return None, malformed()
        if not all(isinstance(key, str) for key in keys):
            return None, not_text()
        # Before the nulls are dropped, so a misspelled name is never ignored.
        unknown = unknown_setting_error(keys)
        if unknown:
            return None, unknown
        return {k: v for k, v in zip(keys, values) if v is not None}, None
    if "key" in data:
        if "value" not in data:
            return None, malformed()
        if not isinstance(data["key"], str):
            return None, not_text()
        return {data["key"]: data["value"]}, None
    return {}, None


@api("update_config")
@is_staff
def update_config(body=EMPTY_BODY):
    config, error = config_from_request(body)
    if error:
        return error
    # Lock the course's settings until this request commits, so that two staff
    # saving at once can't each check theirs against settings the other is
    # changing (like a magic word mode and its word). In id order, so that two
    # requests can't each hold rows the other waits for.
    # What's read below is what was locked, not what this request read before.
    locked = ConfigEntry.query.filter_by(course=get_course()).order_by(ConfigEntry.id) \
        .with_for_update().populate_existing().all()
    remember_settings(locked)
    if config.get("queue_magic_word_mode") in ("none", "timed_numeric"):
        # The data is only used in text mode, and the form sends whatever it
        # holds, which may be an old word longer than the limit: checking it
        # would stop staff from changing the mode. Keep the saved data instead
        # (the time-based mode makes a new seed below).
        config.pop("queue_magic_word_data", None)
        if config["queue_magic_word_mode"] == "none" and config_value("queue_magic_word_mode") == "timed_numeric":
            # But not the time-based mode's seed, which nobody knows: text mode
            # would otherwise take it as the word.
            config["queue_magic_word_data"] = ""
    if not all(isinstance(value, str) for value in config.values()):
        return socket_error("Settings must be text.", category="warning")
    error = config_error(config)
    if error:
        return error
    if config.get("queue_magic_word_mode") == "timed_numeric":
        # Whatever the form sent (it shows the current code) is replaced by a new seed.
        config["queue_magic_word_data"] = format(random.randrange(2**64), "x") + ":60:0:9999"
    entries = {entry.key: entry for entry in locked}
    for key, value in config.items():
        entries[key].value = value
    if config.keys() & {"queue_magic_word_mode", "queue_magic_word_data"}:
        forget_magic_word_failures()
    # Read before the commit, which would expire the rows, and kept once it's
    # saved, so a failed commit leaves the request with what's in the database.
    saved = settings_of(entries.values())
    db.session.commit()
    g.course_settings = saved

    emit_state(["config", "locations"])

    return config_json()


@api("update_staff_online_setup")
@is_staff
def update_staff_online_setup(data):
    refused = link_type_error(data)
    if refused:
        return refused
    call_url = add_scheme(data.get("staff-call-link"))
    doc_url = add_scheme(data.get("staff-doc-link"))
    if link_too_long(call_url, doc_url):
        return link_too_long_error()
    if "staff-call-link" in data:
        current_user.call_url = call_url
    if "staff-doc-link" in data:
        current_user.doc_url = doc_url
    db.session.add(current_user)

    db.session.commit()

    emit_state(["current_user"])
    emit_state(["tickets"])


def chat_length(mode, chat):
    """How many messages a ticket's or group's chat holds, counted by the
    database rather than by loading them. Nothing locks the chat between the
    count and the insert, so two sends at once can take it one past the limit."""
    column = ChatMessage.ticket_id if mode == "ticket" else ChatMessage.group_id
    return db.session.query(db.func.count(ChatMessage.id)).filter(column == chat.id).scalar()


@api("send_chat_message")
@logged_in
def send_chat_message(data):
    mode = data.get("mode")
    if mode not in ("ticket", "group"):
        return socket_error("Messages can only be sent on a ticket or group")
    event_id = as_id(data.get("id"))
    content = data.get("content")
    if not event_id or not content:
        return socket_error("Messages need a ticket or group and some text")
    too_long = text_error(data, CHAT_TEXT)
    if too_long:
        return too_long

    if mode == "ticket":
        chat = Ticket.query.filter_by(course=get_course(), id=event_id).one_or_none()
        if not has_ticket_access(chat):
            return socket_unauthorized()
        # A closed ticket's chat is a record of the help given, like the rest
        # of it: a page left open on it can't add to it.
        if chat.status not in active_statuses:
            return socket_error("This ticket is closed, so its chat can't take new messages.",
                                category="warning", ticket_id=chat.id)
    else:
        chat = Group.query.filter_by(course=get_course(), id=event_id).one_or_none()
        if not has_group_access(chat):
            return socket_unauthorized()
    if not current_user.is_staff and chat_length(mode, chat) >= MAX_CHAT_MESSAGES:
        return socket_error(f"This chat is full: it can hold {MAX_CHAT_MESSAGES} messages")

    message = ChatMessage(user=current_user, course=get_course(), body=content)
    if mode == "ticket":
        message.ticket = chat
    else:
        message.group = chat
    db.session.add(message)
    db.session.commit()

    if mode == "ticket":
        emit_event(message.ticket, TicketEventType.message_sent)
        db.session.commit()
    elif mode == "group":
        emit_group_event(message.group, "message_sent")


@api("list_users")
@is_staff
def list_users():
    return [user_json(user) for user in User.query.filter(in_course(get_course())).all()]


@api("get_user")
@logged_in
def get_user(user_id):
    if user_id is None:
        return socket_error("No such user")
    if user_id != current_user.id and not current_user.is_staff:
        return socket_unauthorized()
    user = db.session.get(User, user_id)
    if user is None:
        return socket_error("No such user")
    tickets = (
        Ticket.query.filter(
            or_(Ticket.user_id == user.id, Ticket.helper_id == user.id),
            Ticket.course == get_course(),
        )
        .order_by(desc(Ticket.created))
        .options(joinedload(Ticket.user, innerjoin=True))
        .options(joinedload(Ticket.helper))
        .options(joinedload(Ticket.group))
        # Staff, or the person themselves, so nearly every ticket goes out in
        # full. Not one a student helped on when they were staff: that goes
        # out public, its chat loaded for nothing, which is rare enough.
        .options(with_chats(Ticket))
        .all()
    )
    # Anyone in the course, or who was helped or helped in it (global admins
    # have no role in a course of their own).
    if not tickets and not user.is_member_of(get_course()):
        return socket_error("No such user")
    resolvers = ticket_resolvers(tickets)
    return {
        "user": user_json(user),
        "tickets": [ticket_json(ticket, resolvers.get(ticket.id)) for ticket in tickets],
    }


def leave_current_groups():
    """Take the current user out of their group. The caller has locked them
    and it (lock_membership), and commits: committing here would let the locks
    go before they're in their next group. Every group they're in, should a
    race from before the locks have left them in two."""
    for prev_attendance in current_attendances():
        prev_attendance.group_attendance_status = GroupAttendanceStatus.gone
        db.session.flush()
        group = prev_attendance.group
        # As the lock found it: a TA may have resolved its ticket meanwhile.
        db.session.refresh(group)
        other_attendances = GroupAttendance.query.filter_by(
            group=group,
            group_attendance_status=GroupAttendanceStatus.present,
        ).all()

        ticket = group.ticket
        if ticket:
            db.session.refresh(ticket)
        if ticket and ticket.status in active_statuses and (
            not other_attendances or ticket.user_id == current_user.id
        ):
            # Take the ticket off the queue if the group is closed or the
            # ticket's creator leaves. A resolved ticket stays resolved.
            ticket.status = TicketStatus.deleted
            emit_event(ticket, TicketEventType.delete)

        if not other_attendances:
            group.group_status = GroupStatus.resolved
        db.session.flush()
        if not other_attendances:
            emit_group_event(group, "group_closed")
        else:
            emit_group_event(group, "group_left")


# The length of the link columns (call_url, doc_url and Location.link).
MAX_LINK_LENGTH = 255


def add_scheme(link):
    """Add https:// to a link typed without one, such as meet.google.com/abc.

    Only http and https links are kept as they are: anything else, such as a
    javascript: link, gets https:// in front, so it can't run in the browser
    of whoever opens it.
    """
    if not link:
        return link
    link = link.strip()
    if link and not re.match(r"https?://", link, re.IGNORECASE):
        return "https://" + link
    return link


def link_too_long(*links):
    return any(link and len(link) > MAX_LINK_LENGTH for link in links)


def link_too_long_error():
    return socket_error(
        f"That link is too long: links can be at most {MAX_LINK_LENGTH} characters.",
        category="warning",
    )


def asked_for_links(location, call_link, doc_link):
    """The call and document links of a new ticket that the request form asks
    for, whatever else is sent. Only online locations ask for links. The
    document link is asked for while students_set_online_doc is on; the call
    link where the location asks for one. (A location with a link of its own
    asks for a breakout room.)"""
    if not location.online:
        return "", ""
    if not asks_for_call_link(location):
        call_link = ""
    if config_value("students_set_online_doc") != "true":
        doc_link = ""
    return call_link, doc_link


def asks_for_call_link(location, item=None):
    """Whether location asks for a call link: for a group or a group's ticket
    (item), as party mode's form does, in any online location; for any other
    ticket, as the request form does (see asked_for_links)."""
    if not location.online:
        return False
    if isinstance(item, Group) or (isinstance(item, Ticket) and item.group):
        return True
    return location.asks_call_link


def links_for_move(ticket, location):
    """A ticket's call and document links once it moves to location: only the
    links it could have been made with there. A ticket moving between online
    locations keeps its document link, whatever the settings say now. (A
    group's ticket doesn't move: see group_ticket_move_error.)"""
    if not location.online:
        return "", ""
    call_link = ticket.call_url if asks_for_call_link(location) else ""
    if ticket.location.online:
        return call_link, ticket.doc_url
    return call_link, asked_for_links(location, "", ticket.doc_url)[1]


# The form fields that hold links, and what the form calls them.
LINK_FIELDS = {
    "call-link": "call link",
    "doc-link": "shared document link",
    "staff-call-link": "call link",
    "staff-doc-link": "shared document link",
}


def link_type_error(data):
    """The warning for a link field sent as something other than text, or None."""
    for field, name in LINK_FIELDS.items():
        value = data.get(field)
        if value is not None and not isinstance(value, str):
            return socket_error(f"The {name} must be text.", category="warning")
    return None


# Schemes a breakout room can't start with, even as "javascript:1": the ones
# whose links run code or show a page made of the link itself.
UNSAFE_SCHEMES = {"javascript", "vbscript", "data", "file", "blob"}
# A URL scheme at the start of a link, and what follows it.
URL_SCHEME = re.compile(r"([a-z][a-z0-9+.\-]*):(.*)", re.IGNORECASE | re.DOTALL)
# What may follow a colon in a room's name, as in "Room:5" or "Room: 5 (back)":
# a number, then words, but no more link punctuation such as : / ? = # or ;.
ROOM_AFTER_COLON = re.compile(r"\s*\d[\w \-()]*", re.DOTALL)


def call_link_error(link, location):
    """The warning for a call link that can't be saved, or None. In a location
    with its own link, the call link is a breakout room, saved as typed, so it
    may not read as a link other than an http or https one (such as a
    javascript: link). Elsewhere it's a link, and process_call_link gives it
    https://."""
    if not link or not location.link:
        return None
    # As browsers read a link: without leading control characters or spaces, or
    # any tabs and newlines. The spaces include Unicode ones such as U+00A0,
    # since process_call_link strips those before the link is saved.
    label = re.sub(r"^[\x00-\x20\s]+", "", re.sub(r"[\t\n\r]", "", link))
    scheme = URL_SCHEME.match(label)
    if not scheme or scheme[1].lower() in ("http", "https"):
        return None
    # Any other scheme, unless it reads as a room like "Room:5".
    if scheme[1].lower() in UNSAFE_SCHEMES or not ROOM_AFTER_COLON.fullmatch(scheme[2]):
        return socket_error("Type the breakout room's name or number, not a link.", category="warning")
    return None


def call_link_update_error(data, item):
    """The warning for a ticket or group update's call link that can't be
    saved, or None. The link is checked at the location the ticket or group is
    moving to, if the update moves it."""
    if "call-link" not in data:
        return None
    # A group's ticket has the group's call link, which the group's page changes.
    if isinstance(item, Ticket) and item.group and not current_user.is_staff:
        return socket_error("Change your group's call link on the group's page.", category="warning")
    if "location_id" in data:
        location = usable_location(data["location_id"], item.location_id)
        if location is None:
            return refused_location(data, item.location_id)
    else:
        location = item.location
    link = data["call-link"]
    refused = link_type_error({"call-link": link}) or call_link_error(link, location)
    if refused:
        return refused
    saved = process_call_link(link, location)
    asked = asks_for_call_link(location, item)
    if saved and not asked:
        return socket_error("This location doesn't take a call link.", category="warning")
    # Online without a link of its own, the call link is how a helper joins, so
    # it can be changed but not taken away, as the form requires it.
    if not saved and asked and not location.link:
        return socket_error("Type the video call link.", category="warning")
    if link_too_long(saved):
        return link_too_long_error()
    return None


def call_link_for_move(link, location):
    """A ticket's or group's call link once it moves to location: kept if it
    would be saved as it is there, and dropped if not. A breakout room isn't a
    link at a location without one, and the call link at such a location
    isn't a breakout room at one with its own link."""
    if not link:
        return link
    if call_link_error(link, location) or process_call_link(link, location) != link:
        return None
    return link


def process_call_link(link, location):
    link = link and link.strip()
    if link:
        if location.link:
            if all(x.isdigit() for x in link):
                return "Breakout Room " + link
        else:
            return add_scheme(link)
    return link


@api("create_group")
@logged_in
def create_group(form):
    if not party_enabled():
        return socket_error("Party mode is not enabled.", category="warning")
    # Staff need no magic word for a group, as in join_group.
    refused = None if current_user.is_staff else magic_word_error(form.get("magic_word"))
    if refused:
        return refused

    too_long = text_error(form, GROUP_TEXT)
    if too_long:
        return too_long
    assignment_id = as_id(form.get("assignment_id"))
    location_id = form.get("location_id")
    question = form.get("question")

    call_link = form.get("call-link", "")
    doc_link = form.get("doc-link", "")

    location = usable_location(location_id)
    if not location:
        return socket_error(
            "Unknown location (id: {})".format(location_id), category="warning"
        )

    refused = link_type_error(form)
    if refused:
        return refused
    # The request form asks for a group's links only in online locations.
    if not location.online:
        call_link, doc_link = "", ""
    refused = call_link_error(call_link, location)
    if refused:
        return refused
    call_link = process_call_link(call_link, location)
    doc_link = add_scheme(doc_link)
    if link_too_long(call_link, doc_link):
        return link_too_long_error()

    if assignment_id is None or location_id is None or not question:
        return socket_error("You must fill out all the fields", category="warning")

    assignment = Assignment.query.filter_by(
        course=get_course(), id=assignment_id
    ).one_or_none()
    if not assignment:
        return socket_error(
            "Unknown assignment (id: {})".format(assignment_id), category="warning"
        )

    # Without a link of its own, the call link is how a helper joins the group.
    if location.online and not location.link and not call_link:
        return socket_error("You must fill out all the fields", category="warning")

    lock_membership()
    leave_current_groups()

    group = Group(
        group_status=GroupStatus.active,
        assignment=assignment,
        location=location,
        description="Hi! Anyone else want to work on this problem with me?",
        question=question,
        course=get_course(),
        call_url=call_link,
        doc_url=doc_link,
    )

    db.session.add(group)

    group_attendance = GroupAttendance(
        group=group,
        user=current_user,
        group_attendance_status=GroupAttendanceStatus.present,
        course=get_course(),
    )

    db.session.add(group_attendance)

    db.session.commit()

    emit_group_event(group, "group_created")

    return socket_redirect(group_id=group.id)


@api("load_group")
@is_staff
def load_group(group_id):
    if not group_id:
        return socket_error("Invalid group ID")
    group = Group.query.filter_by(id=group_id, course=get_course()).one_or_none()
    if group:
        return group_json(group)


def ticket_outside_groups(user):
    """The user's oldest ticket on the queue that isn't a group's: the
    one they keep whatever group they join or leave. A group's ticket goes with
    the group, or is deleted if its creator leaves (leave_current_groups)."""
    groups_tickets = db.select(Group.ticket_id).where(Group.ticket_id.is_not(None))
    return Ticket.query.filter(
        Ticket.user_id == user.id,
        Ticket.course == get_course(),
        Ticket.status.in_(active_statuses),
        Ticket.id.not_in(groups_tickets),
    ).order_by(Ticket.created, Ticket.id).first()


def group_members_on_queue(group):
    """The group's students, other than the current user, who have a ticket of
    their own on the queue (ticket_outside_groups), by name."""
    members = [
        attendance.user
        for attendance in group.attendees
        if attendance.group_attendance_status == GroupAttendanceStatus.present
        and attendance.user_id != current_user.id
        and not attendance.user.is_staff
    ]
    return sorted((user for user in members if ticket_outside_groups(user)), key=lambda user: user.name)


@api("join_group")
@logged_in
def join_group(body):
    # The group's id, with the magic word if the course has one: {"id": ..., "magic_word": ...}.
    # Pages opened before the magic word was needed send just the id.
    data = body if isinstance(body, dict) else {"id": body}
    group_id = as_id(data.get("id"))
    # Staff can still join to help groups left open when party mode was turned off.
    if not party_enabled() and not current_user.is_staff:
        return socket_error("Party mode is not enabled.", category="warning")
    group = None
    if group_id is not None:
        group = Group.query.filter_by(
            id=group_id, course=get_course(), group_status=GroupStatus.active
        ).one_or_none()
    if group is None:
        return socket_error("That group has closed.", category="warning")
    # Then the group again, as the lock found it: its last member may have
    # left and closed it while this waited.
    lock_membership(group)
    db.session.refresh(group)
    if group.group_status != GroupStatus.active:
        return socket_error("That group has closed.", category="warning")
    if is_member_of(group):
        # Already in it, as from a second tab: leaving first would close the
        # group if they're its only member, and delete a ticket they made.
        return socket_redirect(group_id=group.id)
    # Joining gives the links of the group's locations (own_location_ids).
    if not all(map(usable_location, group_location_ids(group))):
        return socket_error("That group's location is closed, so it can't be joined.", category="warning")
    # Every member shares the group's ticket: Ticket.for_user counts it as
    # theirs, so create refuses them another. A student who already has one
    # of their own would be on the queue twice. create_group_ticket refuses
    # the same for the members already in. Before the magic word, so this
    # isn't counted as a wrong one.
    own_ticket = None if current_user.is_staff else ticket_outside_groups(current_user)
    if own_ticket and group.ticket and group.ticket.status in active_statuses:
        return socket_error(
            "You're already on the queue. Resolve or delete your ticket before joining a "
            "group that's asked for help.",
            category="warning",
            ticket_id=own_ticket.id,
        )
    # Staff join groups to help, as they take tickets, without one.
    refused = None if current_user.is_staff else magic_word_error(data.get("magic_word"))
    if refused:
        return refused
    leave_current_groups()
    attendance = GroupAttendance(
        group=group,
        user=current_user,
        group_attendance_status=GroupAttendanceStatus.present,
        course=get_course(),
    )
    db.session.add(attendance)
    db.session.commit()

    emit_group_event(group, "group_joined")
    # The group's ticket, which the new member can now see in full.
    if group.ticket and group.ticket.status in active_statuses:
        add_response("event", {"type": "group_joined", "ticket": ticket_json(group.ticket)})

    return socket_redirect(group_id=group_id)


@api("leave_group")
@logged_in
def leave_group(group_id):
    lock_membership()
    leave_current_groups()
    db.session.commit()
    return socket_redirect()


def apply_group_update(data, group):
    if "description" in data:
        group.description = data["description"]
    if "assignment_id" in data:
        group.assignment = Assignment.query.filter_by(
            course=get_course(), id=as_id(data["assignment_id"])
        ).one()
    if "question" in data:
        group.question = data["question"]
    if "call-link" in data:
        group.call_url = process_call_link(data["call-link"], group.location) if group.location.online else ""
        # Its helper joins the call from the group's ticket, so that has it too,
        # if the ticket is open and at the group's location.
        ticket = linked_group_ticket(group)
        if ticket:
            ticket.call_url = group.call_url
            return ticket
    return None


def linked_group_ticket(group):
    """A group's open ticket, at the group's location, or None."""
    ticket = group.ticket
    if (
        ticket
        and ticket.status not in (TicketStatus.resolved, TicketStatus.deleted)
        and ticket.location_id == group.location_id
    ):
        return ticket
    return None


def moves(data, item):
    """Whether an update would move a ticket or group to another location (or
    names one that can't be read as an id: see as_id)."""
    return "location_id" in data and as_id(data["location_id"]) != item.location_id


def group_move_error(data, group):
    """The warning for an update that would move a group, or None. A group
    stays where it was made: nothing on the site moves one, and its ticket and
    links are made for that location."""
    if moves(data, group):
        if as_id(data["location_id"]) is None:
            return refused_location(data, group.location_id)
        return socket_error("A group can't change its location.", category="warning", group_id=group.id)
    return None


def group_ticket_move_error(data, ticket):
    """The warning for an update that would move a group's ticket, or None. It
    stays at its group's location, which can't change either (group_move_error),
    so the group's call link changes keep reaching it (linked_group_ticket).
    One that older data left elsewhere can still move back to its group."""
    if ticket.group and moves(data, ticket) and moves(data, ticket.group):
        return socket_error("A group's ticket stays at its group's location.", category="warning",
                            ticket_id=ticket.id)
    return None


def assignment_error(data, **page):
    """The warning for an update naming an assignment the course doesn't
    have, or None, so it gets a message instead of a 500."""
    if "assignment_id" not in data:
        return None
    assignment_id = as_id(data["assignment_id"])
    if assignment_id is None or Assignment.query.filter_by(course=get_course(), id=assignment_id).one_or_none() is None:
        return socket_error("Unknown assignment (id: {})".format(data["assignment_id"]), category="warning", **page)
    return None


@api("update_group")
@requires_group_access
def update_group(data, group):
    lock_group(group)
    refused = (
        group_move_error(data, group)
        or assignment_error(data, group_id=group.id)
        or text_error(data, GROUP_TEXT, group_id=group.id)
        or call_link_update_error(data, group)
    )
    if refused:
        return refused
    ticket = apply_group_update(data, group)
    db.session.commit()
    emit_group_event(group, "update_group")
    if ticket:
        emit_event(ticket, TicketEventType.update)
        db.session.commit()
    return group_json(group)


@api("create_group_ticket")
@requires_group_access
def create_group_ticket(data, group):
    if config_value("is_queue_open") != "true":
        return socket_error("The queue is closed", category="warning")
    if not party_enabled():
        return socket_error("Party mode is not enabled.", category="warning")
    # Its ticket goes in the group's location, which may have closed since.
    if usable_location(group.location_id) is None:
        return socket_error("The group's location is closed. Move the group to an open one first.",
                            category="warning")
    # Two members asking at once would each find no ticket and both add one,
    # leaving one on the queue with no group. The user first, then the group,
    # always in that order. Then the group again, and its ticket, as the lock
    # found them: while this waited, the group may have closed, or a TA
    # resolved its ticket, and the session would still hold the old ones.
    lock_current_user()
    lock_rows(Group, group.id)
    db.session.refresh(group)
    if group.group_status != GroupStatus.active:
        return socket_error("That group has closed.", category="warning")
    if group.ticket:
        db.session.refresh(group.ticket)
    # To the ticket that's already on the queue: the group's, or their own,
    # as create does.
    if group.ticket and group.ticket.status in active_statuses:
        return socket_error("You are already on the queue", category="warning", ticket_id=group.ticket.id)
    held = Ticket.for_user(current_user)
    if held:
        return socket_error("You are already on the queue", category="warning", ticket_id=held.id)
    # Nor anyone else in the group, who'd share this ticket on top of their own,
    # as join_group refuses. Staff join to help, so theirs don't count.
    on_queue = group_members_on_queue(group)
    if on_queue:
        names = ", ".join(member.name for member in on_queue)
        verb = "is" if len(on_queue) == 1 else "are"
        return socket_error(
            f"{names} {verb} already on the queue. They need to resolve or delete their own "
            "ticket, or leave the group, before the group asks for help.",
            category="warning",
        )

    ticket = Ticket(
        status=TicketStatus.pending,
        user=current_user,
        assignment=group.assignment,
        location=group.location,
        question=group.question,
        description="This ticket is associated with a group.",
        course=get_course(),
        call_url=group.call_url,
        doc_url=group.doc_url,
    )

    # In one commit with the ticket: committing it first would let the locks
    # go while the group still has no ticket.
    db.session.add(ticket)
    group.ticket = ticket
    db.session.commit()

    emit_event(ticket, TicketEventType.create)
    db.session.commit()
    emit_group_event(group, "group_ticket_created")


@api("delete_group")
@is_staff
def delete_group(group_id):
    group = Group.query.filter_by(id=group_id, course=get_course()).one_or_none()
    if group is None:
        abort(404, "No such group.")
    lock_group(group)
    delete_group_worker(group, emit=True)
    db.session.commit()


def delete_group_worker(group, *, emit):
    group.group_status = GroupStatus.resolved
    for attendance in group.attendees:
        attendance.group_attendance_status = GroupAttendanceStatus.gone
    if emit:
        emit_group_event(group, "group_closed")
    # Only a ticket still on the queue: a resolved one stays resolved.
    if group.ticket and group.ticket.status in active_statuses:
        group.ticket.status = TicketStatus.deleted
        if emit:
            emit_event(group.ticket, TicketEventType.delete)


# API keys, as in sections: a course admin makes one on the API Keys admin page,
# and scripts send it to call the functions below marked @sudo_api, at
# /api/sudo/<name> (docs/api.md). Keys can only call those, so they can't
# manage keys themselves.


def api_key_json(api_key: ApiKey):
    return {
        "id": api_key.id,
        "name": api_key.name,
        "hint": api_key.hint,
        "owner": {"name": api_key.owner.name, "email": api_key.owner.email},
        "isMine": api_key.owner_id == current_user.id,
        "createdAt": api_key.created_at,
        "lastUsedAt": api_key.last_used_at,
    }


def api_keys_json():
    keys = ApiKey.query.filter_by(course=get_course(), revoked_at=None).order_by(ApiKey.created_at, ApiKey.id)
    return {
        "keys": [api_key_json(api_key) for api_key in keys],
        # How recently an owner must have signed in for their keys to work.
        "roleMaxAge": app.config["API_KEY_ROLE_MAX_AGE"],
    }


def api_key_error(message):
    return {"messages": [{"category": "danger", "text": message}]}


def find_api_key(data):
    key_id = data.get("key_id") if isinstance(data, dict) else None
    if not isinstance(key_id, int) or isinstance(key_id, bool):
        return None
    return ApiKey.query.filter_by(id=key_id, course=get_course(), revoked_at=None).one_or_none()


@api("list_api_keys")
@is_admin
def list_api_keys():
    return api_keys_json()


@api("create_api_key")
@is_admin
def create_api_key(body=None):
    name = body.get("name") if isinstance(body, dict) else None
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        return api_key_error("Give the key a name, e.g. what it's for.")
    if len(name) > ApiKey.name.type.length:
        return api_key_error(f"The key's name can be at most {ApiKey.name.type.length} characters.")
    _, key = create_key(current_user, name)
    db.session.commit()
    return {"key": key, "name": name, **api_keys_json()}


@api("revoke_api_key")
@is_admin
def revoke_api_key(body=None):
    # Any admin may revoke any key in the course, e.g. a departed TA's.
    api_key = find_api_key(body)
    if api_key is None:
        return api_key_error("That API key doesn't exist or was already revoked.")
    api_key.revoked_at = int(time.time())
    db.session.commit()
    audit_log.info("key %d (%r, owner %s) in %s revoked by %s", api_key.id, api_key.name,
                   api_key.owner.email, api_key.course, current_user.email)
    return api_keys_json()


@api("rotate_api_key")
@is_admin
def rotate_api_key(body=None):
    """Replace one of your keys with a new one with the same name."""
    old = find_api_key(body)
    if old is None:
        return api_key_error("That API key doesn't exist or was already revoked.")
    if old.owner_id != current_user.id:
        return api_key_error("You can only rotate your own API keys. Revoke this one instead.")
    old.revoked_at = int(time.time())
    new, key = create_key(current_user, old.name)
    db.session.commit()
    audit_log.info("key %d (%r, owner %s) in %s rotated to key %d", old.id, old.name,
                   current_user.email, old.course, new.id)
    return {"key": key, "name": new.name, **api_keys_json()}


class SudoFailure:
    """Returned by a @sudo_api function that can't do what it was asked, to
    answer {"success": false, "message": ...}. Returned, not raised, as
    sections' Failure can be, so no exception's text reaches a response."""

    def __init__(self, message: str):
        self.message = message


def sudo_api(endpoint):
    """Let scripts call the function with an API key, at /api/sudo/<endpoint>,
    with a body of {"args": {...}} for its keyword arguments, as sections does.
    Responses are {"success": true, "data": ...}, or {"success": false,
    "message": ...}."""
    def decorator(f):
        signature = inspect.signature(f)

        @functools.wraps(f)
        def handler():
            api_key = authenticate()
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or not isinstance(data.get("args", {}), dict):
                refuse_request(api_key, 400, 'Send a JSON object: {"args": {...}}.')
            args = data.get("args", {})
            try:
                signature.bind(**args)
            except TypeError:
                parameters = ", ".join(signature.parameters) or "none"
                refuse_request(api_key, 400, f"{endpoint} takes these args: {parameters}.")
            record_use(api_key, endpoint)
            result = f(**args)
            if isinstance(result, SudoFailure):
                return jsonify({"success": False, "message": result.message})
            return jsonify({"success": True, "data": result})

        bp.add_url_rule(f"/api/sudo/{endpoint}", "sudo_" + endpoint, handler, methods=["POST"])
        return f

    return decorator


def row_json(row):
    """Every column of a row, as stored: times in UTC, as ISO 8601, and
    statuses by name."""
    out = {}
    for column in row.__table__.columns:
        value = getattr(row, column.key)
        if isinstance(value, datetime.datetime):
            value = value.replace(tzinfo=datetime.UTC).isoformat()
        elif isinstance(value, enum.Enum):
            value = value.name
        out[column.key] = value
    return out


# The longest span get_tickets returns at once; longer ones take several calls.
MAX_TICKET_SPAN = datetime.timedelta(days=31)


def utc_from_timestamp(value):
    """A Unix time as the database stores times (UTC, without a time zone),
    or None if it isn't one."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        return datetime.datetime.fromtimestamp(value, datetime.UTC).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


@sudo_api("get_tickets")
def export_tickets(start_time, end_time):
    """The course's tickets created from ``start_time`` up to (not including)
    ``end_time``, in Unix seconds, oldest first, whatever their status."""
    start, end = utc_from_timestamp(start_time), utc_from_timestamp(end_time)
    for name, time_ in (("start_time", start), ("end_time", end)):
        if time_ is None:
            return SudoFailure(f"{name} must be a Unix time in seconds, such as 1788220800.")
    if end <= start:
        return SudoFailure("end_time must be after start_time.")
    if end - start > MAX_TICKET_SPAN:
        return SudoFailure(f"Ask for at most {MAX_TICKET_SPAN.days} days of tickets at a time.")
    tickets = (
        Ticket.query.filter(Ticket.course == get_course(), Ticket.created >= start, Ticket.created < end)
        .order_by(Ticket.created, Ticket.id)
        .all()
    )
    return [row_json(ticket) for ticket in tickets]


@sudo_api("get_locations")
def export_locations():
    """Every location the course has had, including hidden ones."""
    return [row_json(location) for location in Location.query.filter_by(course=get_course()).order_by(Location.id)]


@sudo_api("get_assignments")
def export_assignments():
    """Every assignment the course has had, including hidden ones."""
    return [
        row_json(assignment)
        for assignment in Assignment.query.filter_by(course=get_course()).order_by(Assignment.id)
    ]


# After every route above is added to it.
app.register_blueprint(bp)

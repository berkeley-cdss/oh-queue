import moment from "moment";
import { cancelNotification, notifyUser, playNewTicketSound } from "./common";

/* This file contains functions for manipulating the global state of the app.
 *
 * Its types are checked with `yarn typecheck`.
 */

export type User = {
  id: number;
  email: string;
  name: string;
  shortName: string;
  // As shared in bCourses; null if the person doesn't share them.
  pronouns: string | null;
  isStaff: boolean;
  // Only on currentUser: an instructor or Lead TA in this course.
  isAdmin?: boolean;
  call_url: string | null;
  doc_url: string | null;
};

export type Ticket = {
  id: number;
  status:
    "pending" | "assigned" | "resolved" | "deleted" | "juggled" | "rerequested";
  user: User;
  created: string; // ISO 8601 datetime string
  sort_key: string; // ISO 8601 datetime string
  rerequest_threshold: string | null; // ISO 8601 datetime string
  hold_time: string | null; // ISO 8601 datetime string
  rerequest_time: string | null; // ISO 8601 datetime string
  updated: string | null;
  location_id: number;
  assignment_id: number;
  question: string;
  description: string | null;
  helper: User | null;
  // Who resolved it, which may not be the helper. Null unless it's resolved,
  // and for a ticket that isn't yours, unless staff resolved it.
  resolver: User | null;
  call_url: string;
  doc_url: string;
  group_id: number;
};

export type TicketAssignment = {
  id: number;
  name: string;
};

export type TicketLocation = {
  id: number;
  name: string;
  online?: boolean;
  link?: string;
  asks_call_link?: boolean;
};

export type Filter = {
  /* Selected options, as the form's values. null means do not filter by an attribute. */
  assignment_id: string | null;
  location_id: string | null;
  question: string | null;
};

export type Message = {
  id: number;
  category: string; // e.g. "danger", "warning"
  text: string;
  visible: boolean;
  // The path of the page it's for (see pagePath), or null if it arrived
  // before any page opened (see openPage).
  path: string | null;
};

export type Group = {
  id: number;
  created: string | null; // ISO 8601 datetime string; null for groups from the old sites
  attendees: Array<GroupAttendance>;
  location_id: number;
  ticket_id: number | null;
  assignment_id: number;
  question: string | null;
  description: string | null;
  group_status: "active" | "resolved";
  call_url: string;
  doc_url: string;
};

export type GroupAttendance = {
  id: number;
  group_id: number;
  user: User;
  group_attendance_status: "present" | "gone";
};

export type State = {
  /* May be null if the user is not logged in. */
  currentUser: User | null;
  /* True on page load, before the initial websocket connection. */
  loaded: boolean;
  /* True if the websocket has disconnected. */
  offline: boolean;
  /* Ticket assignments */
  assignments: Record<number, TicketAssignment>;
  groups: Array<Group>;
  /* Ticket locations */
  locations: Record<number, TicketLocation>;
  /* Server configuration */
  /* Most values are strings; App parses the boolean ones. */
  config: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  /* All known tickets, including ones that have been resolved or deleted.
   * We may have to load past tickets asynchronously though.
   * This is an ES6 Map from ticket ID to the ticket data.
   */
  tickets: Map<number, Ticket>;
  /* For signed-out visitors, who get no tickets: how many have each status. */
  ticketCounts: Record<string, number> | null;
  /* Ticket IDs for any tickets we are currently loading. */
  loadingTickets: Set<number>;
  /* Group IDs the server has no group for. */
  missingGroups: Set<number>;
  /* Current ticket filter. */
  filter: Filter;
  /* Selected queue tab. */
  queueTabIndex: number;
  /* Flashed messages. */
  messages: Array<Message>;
  nextMessageID: number;
};

export const initialState: State = {
  currentUser: null,
  loaded: false,
  offline: true,
  assignments: {},
  locations: {},
  config: {},
  groups: [],
  tickets: new Map(),
  ticketCounts: null,
  loadingTickets: new Set(),
  missingGroups: new Set(),
  filter: {
    location_id: null,
    assignment_id: null,
    question: null,
  },
  queueTabIndex: 0,
  messages: [],
  nextMessageID: 1,
};

export function ticketDisplayTime(ticket: Ticket): string {
  return moment.utc(ticket.created).local().format("h:mm A");
}

export function ticketTimeAgo(ticket: Ticket | Group): string {
  return moment.utc(ticket.created).fromNow();
}

export function ticketTimeSinceAssigned(ticket: Ticket): string {
  return moment.utc(ticket.updated).fromNow();
}

export function ticketTimeToReRequest(ticket: Ticket): string {
  return moment.utc(ticket.rerequest_threshold).fromNow();
}

export function isActive(ticket: Ticket): boolean {
  return ["pending", "assigned", "juggled", "rerequested"].includes(
    ticket.status,
  );
}

export function ticketAssignment(
  state: State,
  ticket: Ticket,
): TicketAssignment {
  return state.assignments[ticket.assignment_id];
}

export function ticketLocation(state: State, ticket: Ticket): TicketLocation {
  return state.locations[ticket.location_id];
}

// Whether an online location asks students for a call link (or, with a link of
// its own, a breakout room). A server from before the setting doesn't send it,
// and asked at every online location but Online.
export function asksCallLink(location: TicketLocation): boolean {
  return location.asks_call_link !== false;
}

export function ticketQuestion(state: State, ticket: Ticket | Group): string {
  // A question number, such as "3", is shown as "Q3"; anything else as it is.
  const question = (ticket.question ?? "").trim();
  if (/^\d+$/.test(question)) {
    return "Q" + parseInt(question, 10);
  }
  return question;
}

// A name with the person's pronouns after it, if they share them in bCourses.
export function nameWithPronouns(
  user: Pick<User, "name" | "pronouns">,
): string {
  return user.pronouns ? `${user.name} (${user.pronouns})` : user.name;
}

export function ticketStatus(state: State, ticket: Ticket): string {
  if (ticket.status === "assigned" && ticket.helper) {
    return (
      "Being helped by " +
      (isTicketHelper(state, ticket) ? "you" : nameWithPronouns(ticket.helper))
    );
  } else if (ticket.status === "resolved") {
    const { helper, resolver } = ticket;
    const name = (user: User) =>
      user.id === state.currentUser?.id ? "you" : user.name;
    const helped =
      helper && helper.id !== resolver?.id
        ? ` (helped by ${name(helper)})`
        : "";
    return (resolver ? "Resolved by " + name(resolver) : "Resolved") + helped;
  } else if (ticket.status === "deleted") {
    return "Deleted";
  } else if (ticket.status === "juggled") {
    return ticket.group_id ? "Working in a group" : "Working solo";
  } else if (ticket.status === "rerequested") {
    return `Waiting for ${
      isTicketHelper(state, ticket)
        ? "you"
        : ticket.helper
          ? nameWithPronouns(ticket.helper)
          : "any assistant"
    } to come back`;
  } else {
    return "Queued";
  }
}

export function ticketPosition(
  state: State,
  ticket: Ticket,
): string | undefined {
  const index = getTickets(state, "pending").findIndex(
    (pendingTicket) => pendingTicket.id === ticket.id,
  );
  if (index != -1) {
    return "#" + (index + 1);
  }
}

export function isStaff(state: State): boolean {
  return state.currentUser != null && state.currentUser.isStaff;
}

export function getTicket(state: State, id: number): Ticket | undefined {
  return state.tickets.get(id);
}

export function setTicket(state: State, ticket: Ticket): void {
  // This ticket as the page last had it: not getMyTicket, which is only a
  // ticket the person made themselves, so a group's other members would never
  // be told, and which may be another of their tickets.
  const oldTicket = getTicket(state, ticket.id);
  const wasAssigned = oldTicket?.status === "assigned";
  // Staff have come to find them: taken from the queue, or from hold or a
  // re-request (Continue), or handed to another helper, or moved to another
  // room, so that whom and where to look are as they are now. Or taken before
  // the page saw it pending, as a group's ticket can be between two of its
  // other members' updates: but not one already being helped when the page
  // opened.
  const called =
    ticket.status === "assigned" &&
    (oldTicket
      ? !wasAssigned ||
        oldTicket.helper?.id !== ticket.helper?.id ||
        oldTicket.location_id !== ticket.location_id
      : state.loaded);
  const mine = ticketIsMine(state, ticket, true);
  if ((wasAssigned && ticket.status !== "assigned") || (called && !mine)) {
    // Whoever's ticket it is now: someone told their name was called may have
    // left the group since, and what they were told is over or out of date.
    cancelNotification(ticket.id + ".assign");
  } else if (called) {
    const location = ticketLocation(state, ticket);
    // The same tag, so it replaces one about an earlier helper.
    notifyUser(
      "Your name is being called",
      (ticket.helper?.name ?? "Staff") +
        " is looking for you in " +
        location.name,
      ticket.id + ".assign",
    );
  }
  /* New ticket notifications for staff */
  if (isStaff(state) && state.config.send_ticket_notifications) {
    if (!oldTicket && ticket.status === "pending") {
      const assignment = ticketAssignment(state, ticket);
      const location = ticketLocation(state, ticket);
      const question = ticketQuestion(state, ticket);
      notifyUser(
        "New request for " + assignment.name + " " + question,
        location.name,
        ticket.id + ".create",
      );
      playNewTicketSound();
    } else if (ticket.status !== "pending") {
      cancelNotification(ticket.id + ".create");
    }
  }
  state.tickets.set(ticket.id, ticket);
}

export function loadTicket(state: State, id: number): void {
  state.loadingTickets.add(id);
}

export function isLoading(state: State, id: number): boolean {
  return state.loadingTickets.has(id);
}

export function receiveTicket(state: State, id: number, ticket: Ticket | null) {
  if (ticket != null) {
    setTicket(state, ticket);
  }
  state.loadingTickets.delete(id);
}

/* Return an array of pending tickets, sorted by queue time.
 */
export function getTickets(state: State, status: string): Array<Ticket> {
  return Array.from(state.tickets.values())
    .filter((ticket) => ticket.status === status)
    .sort((a, b) => {
      if (a.sort_key < b.sort_key) {
        return -1;
      } else if (a.sort_key > b.sort_key) {
        return 1;
      } else {
        return 0;
      }
    });
}

/* How many active tickets have this status: from the counts the server
 * sends signed-out visitors, or else from the tickets.
 */
export function ticketCount(state: State, status: string): number {
  if (state.ticketCounts) {
    return state.ticketCounts[status] || 0;
  }
  return getTickets(state, status).length;
}

export function applyFilter(
  filter: Filter,
  tickets: Array<Ticket>,
): Array<Ticket> {
  const assignmentId = parseInt(filter.assignment_id ?? "");
  if (!isNaN(assignmentId)) {
    tickets = tickets.filter((ticket) => ticket.assignment_id === assignmentId);
  }
  const locationId = parseInt(filter.location_id ?? "");
  if (!isNaN(locationId)) {
    tickets = tickets.filter((ticket) => ticket.location_id === locationId);
  }
  if (filter.question) {
    tickets = tickets.filter((ticket) => ticket.question === filter.question);
  }
  return tickets;
}

export function ticketIsMine(
  state: State,
  ticket: Ticket,
  includeGroup?: boolean,
): boolean {
  const myGroup = includeGroup ? getMyGroup(state) : undefined;
  return (
    state.currentUser != null &&
    ((ticket.user && state.currentUser.id === ticket.user.id) ||
      (myGroup != null && myGroup.id === ticket.group_id))
  );
}

export function isTicketHelper(state: State, ticket: Ticket): boolean {
  return (
    state.currentUser != null &&
    ticket.helper != null &&
    state.currentUser.id === ticket.helper.id
  );
}

/* Return the current user's active ticket. */
export function getMyTicket(state: State): Ticket | undefined {
  return Array.from(state.tickets.values()).find(
    (ticket) => isActive(ticket) && ticketIsMine(state, ticket),
  );
}

/* Return the first ticket the current user is helping. */
export function getHelpingTicket(state: State): Ticket | undefined {
  return Array.from(state.tickets.values()).find(
    (ticket) => isActive(ticket) && isTicketHelper(state, ticket),
  );
}

export function addMessage(
  state: State,
  text: string,
  category: string,
  path: string | null,
): number {
  const id = state.nextMessageID;
  state.messages.push({
    id,
    text,
    category,
    visible: true,
    path: path === null ? null : pagePath(path),
  });
  state.nextMessageID += 1;
  return id;
}

// A page's path, the same whether or not it ends in a slash, since links to
// a page differ: /tickets/5 from the queue, /tickets/5/ from the navbar.
export function pagePath(path: string): string {
  return path.length > 1 ? path.replace(/\/+$/, "") : path;
}

// Whether a message shows on the page at path. A message is for the page open
// when it arrived or, if it came with a redirect, the page it redirected to;
// one that arrived before any page opened is for the first.
export function isForPage(message: Message, path: string): boolean {
  return message.path === null || message.path === pagePath(path);
}

// Hides the messages for other pages, as the page at path opens, so a page's
// messages don't follow someone to the next page they open, or come back when
// they return to it. A page that sends people on by itself, such as a group
// page to a signed-out visitor, isn't one they left: its messages, such as
// why they were signed out, go with them to the next page. Returns whether
// any message changed.
export function openPage(
  state: State,
  path: string,
  previousPath: string | null,
  sentOn: boolean,
): boolean {
  path = pagePath(path);
  let changed = false;
  for (const message of state.messages) {
    if (message.path === null) {
      message.path = path;
    } else if (message.path === path) {
      continue;
    } else if (sentOn && message.path === previousPath) {
      message.path = path;
      changed = true;
    } else if (message.visible) {
      message.visible = false;
      changed = true;
    }
  }
  return changed;
}

export function clearMessage(state: State, id: number): void {
  const message = state.messages.find((message) => message.id === id);
  if (message) {
    message.visible = false;
  }
}

export const timeComparator = (a: moment.Moment, b: moment.Moment) =>
  a.isAfter(b) ? 1 : -1;

export function getGroup(state: State, group_id: number): Group | undefined {
  return state.groups.find(({ id }) => id === group_id);
}

export function setGroup(state: State, group: Group): void {
  if (!group.id) {
    return;
  }
  const oldGroup = getGroup(state, group.id);
  if (oldGroup) {
    state.groups.splice(state.groups.indexOf(oldGroup), 1);
  }
  state.groups.push(group);
  state.groups.sort((a, b) => a.id - b.id);
}

/* The server's answer to loading a group by ID: the group, or else nothing or
 * an error (for an ID that isn't one), so there's no such group. */
export function receiveGroup(state: State, id: number, group: Group | null) {
  if (group != null && group.id === id) {
    setGroup(state, group);
  } else {
    state.missingGroups.add(id);
  }
}

export function isGroupMissing(state: State, id: number): boolean {
  return state.missingGroups.has(id);
}

export function groupIsActive(group: Group): boolean {
  return group.group_status === "active";
}

export function groupIsMine(state: State, group: Group): boolean {
  const { currentUser } = state;
  return (
    currentUser != null &&
    group.attendees.some((attendance) => attendance.user.id === currentUser.id)
  );
}

export function getMyGroup(state: State): Group | undefined {
  return Array.from(state.groups.values()).find(
    (group) => groupIsActive(group) && groupIsMine(state, group),
  );
}

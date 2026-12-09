import React from "react";
import {
  BrowserRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useNavigationType,
  useParams,
} from "react-router-dom";
import { setApp } from "../app_instance";
import { cancelNotification, isPartyRoot } from "../common";
import { ActivityLogLayout } from "./activity_log_layout";
import { AdminLayout } from "./admin_layout";
import { PageErrorBoundary } from "./error_boundary";
import { ErrorView } from "./error_view";
import { Home } from "./home";
import { Party } from "./party";
import { PartyGroupLayout } from "./party_group_layout";
import { PresenceIndicator } from "./presence_indicator";
import { StaffOnlineSetup } from "./staff_online_setup";
import { TicketLayout } from "./ticket_layout";
import { UserLayout } from "./user_layout";
import { POLL_MS, Socket } from "../socket";
import {
  addMessage,
  clearMessage,
  getMyGroup,
  getMyTicket,
  initialState,
  isStaff,
  loadTicket,
  openPage,
  pagePath,
  receiveGroup,
  receiveTicket,
  setGroup,
  setTicket,
} from "../state";

/* This component holds the global application state, and manages the websocket
 * connection. To update the state, call a method on the "app" object
 * (app_instance.js), e.g. as
 *
 *     app.addMessage("Something bad happened", "danger");
 *
 * Because it sits at the root of React heirarchy, any state changes in the app
 * will cause the entire app to re-render, so any state changes are reflected
 * instantly.
 *
 * All other React components are "stateless". Many of them are simply pure
 * functions that take the state and produce HTML. A few are slightly more
 * complicated in that they have to interact with the network.
 *
 * NB: calling app methods inside a render() method will result in an infinite
 * loop.
 */
// How long since the page was last drawn before a poll with nothing new draws
// it again, for times like "3 minutes ago": moment's wording changes at 45
// seconds, then each minute. Checked as polls come, so the page goes at most
// this and a poll (30 seconds) without being drawn.
const REDRAW_MS = 2 * POLL_MS;

// How many times a ticket or group is asked for when each answer comes after
// a poll was applied (see loadTicket).
const MAX_LOADS = 3;

export class App extends React.Component {
  constructor(props) {
    super(props);
    setApp(this);
    this.state = initialState;
    this.socket = new Socket({
      // Staff are told of new tickets, and students of their name being
      // called or a message in their chat, even with the queue's tab hidden.
      // Only once the tab knows of their ticket or group: one made elsewhere
      // (another tab or device) reaches a hidden tab at its next slow poll, so
      // its first notification can be up to HIDDEN_POLL_MS late.
      needsPromptUpdates: () =>
        !this.state.loaded ||
        isStaff(this.state) ||
        getMyTicket(this.state) !== undefined ||
        getMyGroup(this.state) !== undefined,
    });

    this.socket.on("connect", () => {
      this.setOffline(false);
    });
    this.socket.on("disconnect", () => this.setOffline(true));
    // An update superseded by a poll (see Socket.poll) may be older than what
    // the page shows, and a poll is on its way: it only adds a ticket or group
    // the page doesn't have yet, as the one a student just made, whose page
    // they're sent to.
    this.socket.on("state", (data, { superseded }) => {
      if (superseded) {
        return;
      }
      // A poll that brings the same state as the last one changes nothing on
      // the page: it isn't drawn again, unless that was a while ago, since
      // times like "3 minutes ago" are worked out as the page is drawn.
      const sent = JSON.stringify(data);
      if (
        sent === this.lastStateSent &&
        Date.now() - this.lastRefresh < REDRAW_MS
      ) {
        return;
      }
      this.updateState(data);
      // Only once it's applied: one that failed partway is applied again.
      this.lastStateSent = sent;
    });
    this.socket.on("event", (data, { superseded }) => {
      if (!superseded || !this.state.tickets.has(data.ticket.id)) {
        this.updateTicket(data);
      }
    });
    this.socket.on("group_event", (data, { superseded }) => {
      if (
        !superseded ||
        !this.state.groups.some((group) => group.id === data.group.id)
      ) {
        this.updateGroup(data);
      }
    });
    // The state last sent, as the server wrote it, and when the page was last
    // drawn. Forgotten when a ticket or group changes some other way, as by
    // an action's answer, so the next poll is applied over it.
    this.lastStateSent = null;
    this.lastRefresh = 0;

    this.loadTicket = this.loadTicket.bind(this);
    this.loadGroup = this.loadGroup.bind(this);
    this.setNavigate = (navigate) => {
      this.navigate = navigate;
    };
    // The open page's path (see pagePath), without the course's base path.
    this.pathname = null;
    this.setPathname = (pathname, sentOn) => {
      const previousPath = this.pathname;
      this.pathname = pagePath(pathname);
      if (openPage(this.state, pathname, previousPath, sentOn)) {
        this.refresh();
      }
    };
  }

  refresh() {
    this.lastRefresh = Date.now();
    this.setState(this.state);
  }

  // Every answer says the page is online: only a change is drawn.
  setOffline(offline) {
    if (this.state.offline !== offline) {
      this.state.offline = offline;
      this.refresh();
    }
  }

  updateState(data) {
    if (Array.isArray(data.assignments)) {
      this.state.assignments = {};
      for (var assignment of data.assignments) {
        this.state.assignments[assignment.id] = assignment;
      }
    }
    if (Array.isArray(data.locations)) {
      this.state.locations = {};
      for (var location of data.locations) {
        this.state.locations[location.id] = location;
      }
    }
    // Before the tickets: whether a ticket is the person's, and so whether
    // they're told it's being helped, depends on who they are and which group
    // they're in now, not as of the last update.
    if (Object.hasOwn(data, "current_user")) {
      this.state.currentUser = data.current_user;
    }
    if (Object.hasOwn(data, "groups")) {
      this.state.groups = Array.from(data.groups).sort((a, b) => a.id - b.id);
    }
    if (Array.isArray(data.tickets)) {
      this.state.ticketCounts = data.ticket_counts || null;
      const ticketIDs = new Set();
      for (var ticket of data.tickets) {
        setTicket(this.state, ticket);
        ticketIDs.add(ticket.id);
      }
      const oldTicketIDs = this.state.tickets.keys();
      for (const oldTicketID of oldTicketIDs) {
        if (!ticketIDs.has(oldTicketID)) {
          // Resolved or deleted, so no longer sent: what it notified of is over.
          cancelNotification(oldTicketID + ".assign");
          cancelNotification(oldTicketID + ".create");
          this.state.tickets.delete(oldTicketID);
        }
      }
    }
    if (Object.hasOwn(data, "config")) {
      this.state.config = data.config;
      for (const key of [
        "party_enabled",
        "allow_private_party_tickets",
        "show_presence",
        "enable_shuffle",
        "send_ticket_notifications",
      ]) {
        this.state.config[key] = JSON.parse(this.state.config[key]);
      }
    }
    // Sent once, when the server signs someone out because their sign-in
    // expired (login.py); the navbar now offers Login.
    if (data.sign_in_expired) {
      addMessage(this.state, data.sign_in_expired, "warning", this.pathname);
    }
    if (Object.hasOwn(data, "presence")) {
      this.state.presence = data.presence;
    }
    this.state.loaded = true;
    this.refresh();
  }

  updateTicket(data) {
    setTicket(this.state, data.ticket);
    this.lastStateSent = null;
    this.refresh();
  }

  updateGroup(data) {
    setGroup(this.state, data.group);
    this.lastStateSent = null;
    this.refresh();
  }

  // A load answered after a poll was applied may have read the ticket or
  // group before the poll did (Socket.emit's superseded). If the poll brought
  // it, the poll's is kept; otherwise it's asked for again, a few times at
  // most, and then the last answer kept until the poll sent after it comes.
  loadTicket(id, tries = 0) {
    loadTicket(this.state, id);
    this.refresh();
    this.socket.emit("load_ticket", id, (ticket, { superseded }) => {
      if (superseded && this.state.tickets.has(id)) {
        receiveTicket(this.state, id, null);
        this.refresh();
        return;
      }
      if (superseded && tries < MAX_LOADS) {
        this.loadTicket(id, tries + 1);
        return;
      }
      receiveTicket(this.state, id, ticket);
      this.lastStateSent = null;
      this.refresh();
    });
  }

  loadGroup(id, tries = 0) {
    if (isStaff(this.state)) {
      this.socket.emit("load_group", id, (group, { superseded }) => {
        if (superseded && this.state.groups.some((group) => group.id === id)) {
          return;
        }
        if (superseded && tries < MAX_LOADS) {
          this.loadGroup(id, tries + 1);
          return;
        }
        receiveGroup(this.state, id, group);
        this.lastStateSent = null;
        this.refresh();
      });
    }
  }

  selectQueueTab(index) {
    this.state.queueTabIndex = index;
    this.refresh();
  }

  toggleFilter() {
    this.state.filter.enabled = !this.state.filter.enabled;
    this.refresh();
  }

  setFilter(filter) {
    filter.enabled = !!this.state.filter.enabled;
    this.state.filter = filter;
    this.refresh();
  }

  addMessage(message, category, ttl, path = this.pathname) {
    const id = addMessage(this.state, message, category, path);
    this.refresh();
    if (ttl) {
      setTimeout(() => this.clearMessage(id), ttl);
    }
  }

  clearMessage(id) {
    clearMessage(this.state, id);
    this.refresh();
  }

  makeRequest(eventType, request, follow_redirect = false, callback) {
    if (typeof request === "function") {
      follow_redirect = request;
      request = undefined;
    }
    if (typeof follow_redirect === "function") {
      callback = follow_redirect;
      follow_redirect = false;
    }
    let cb = (response) => {
      if (response == null) {
        if (callback) callback(response);
        return;
      }
      let messages = response.messages || [];
      // Messages sent with a redirect are for the page it goes to. Others are
      // for the page open when they come, even if the request was sent from
      // another, so that a refusal that comes late, as a save's after
      // someone moved on, is still seen.
      const path =
        follow_redirect && response.redirect
          ? response.redirect
          : this.pathname;
      for (var message of messages) {
        this.addMessage(message.text, message.category, message.ttl, path);
      }
      if (follow_redirect && response.redirect) {
        this.navigate(response.redirect);
      }
      if (callback) callback(response);
    };
    // A promise of whether the request succeeded (see Socket.emit).
    if (request !== undefined) {
      return this.socket.emit(eventType, request, cb);
    } else {
      return this.socket.emit(eventType, cb);
    }
  }

  render() {
    let state = this.state;

    const Root = isPartyRoot(state) ? Party : Home;

    return (
      <BrowserRouter basename={window.basePath}>
        <ReportPathname onPathname={this.setPathname} />
        <RememberNavigate onNavigate={this.setNavigate} />
        <PageErrorBoundary>
          <div>
            <Routes>
              <Route path="/" element={<Root state={state} />} />
              <Route path="/party" element={<Party state={state} />} />
              <Route path="/queue" element={<Home state={state} />} />
              <Route
                path="/online_setup"
                element={<StaffOnlineSetup state={state} />}
              />
              <Route path="/admin/*" element={<AdminLayout state={state} />} />
              <Route
                path="/activity_log/*"
                element={<ActivityLogLayout state={state} />}
              />
              <Route path="/error/*" element={<ErrorView state={state} />} />
              <Route
                path="/presence/*"
                element={
                  <main className="container mt-3">
                    <h1 className="visually-hidden">
                      {window.courseName} Queue
                    </h1>
                    <PresenceIndicator state={state} />
                  </main>
                }
              />
              <Route
                path="/tickets/:id/*"
                element={
                  <ByID
                    page={TicketLayout}
                    state={state}
                    loadTicket={this.loadTicket}
                  />
                }
              />
              <Route
                path="/groups/:id/*"
                element={
                  <ByID
                    page={PartyGroupLayout}
                    state={state}
                    loadGroup={this.loadGroup}
                  />
                }
              />
              <Route
                path="/user/:id/*"
                element={<ByID page={UserLayout} state={state} />}
              />
              <Route
                path="*"
                element={<ErrorView state={state} message="Page Not Found" />}
              />
            </Routes>
          </div>
        </PageErrorBoundary>
      </BrowserRouter>
    );
  }
}

// A new page for each ticket, group or user, so nothing typed into or loaded for
// one (a description, an assignment, a user's history) carries over to the next,
// as after Next Ticket.
function ByID({ page: Page, ...props }) {
  const { id } = useParams();
  return <Page key={id} {...props} />;
}

// Tells App which page is open, and whether the page before it sent people on
// to it by itself (with <Navigate replace>), so that App can drop the banners
// of pages that were left.
function ReportPathname({ onPathname }) {
  const { pathname } = useLocation();
  const sentOn = useNavigationType() === "REPLACE";
  React.useLayoutEffect(() => {
    onPathname(pathname, sentOn);
  }, [pathname, sentOn, onPathname]);
  return null;
}

// Gives App the router's navigate function, for following the server's redirects.
function RememberNavigate({ onNavigate }) {
  const navigate = useNavigate();
  React.useEffect(() => {
    onNavigate(navigate);
  }, [navigate, onNavigate]);
  return null;
}

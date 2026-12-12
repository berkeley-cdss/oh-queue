import { Link, Navigate, useParams } from "react-router-dom";
import Swal from "sweetalert2/dist/sweetalert2.esm.js";
import { Markdown } from "./markdown";
import React from "react";
import { app } from "../app_instance";
import { firstWebLink, joinGroup, openLink } from "../common";
import { ChatBox } from "./chat_box";
import { DescriptionBox } from "./description_box";
import { Messages } from "./messages";
import { Navbar } from "./navbar";
import { NotFound } from "./not_found";
import { Pronouns } from "./pronouns";
import { TicketButtons } from "./ticket_buttons";
import { UpdateAssignmentBox } from "./update_assignment_box";
import { UpdateCallLinkBox } from "./update_call_link_box";
import {
  getGroup,
  getTicket,
  groupIsMine,
  isGroupMissing,
  isStaff,
  isTicketHelper,
  ticketQuestion,
  ticketStatus,
  ticketTimeAgo,
} from "../state";
import { MAX_TEXT_LENGTH } from "../limits";

// A group's page: at /groups/:id, or, given groupID and ticketPage, as the
// page of the group's ticket.
export function PartyGroupLayout({
  state,
  loadGroup,
  groupID: givenID,
  ticketPage,
}) {
  const params = useParams();
  const groupID = givenID ?? +params.id;
  const group = getGroup(state, groupID);

  // The description being edited, reset whenever the group's saved one changes.
  // Before the early returns, so every render calls the same hooks.
  const [description, setDescription] = React.useState("");
  const savedDescription = group ? group.description : undefined;
  const [shownDescription, setShownDescription] = React.useState(undefined);
  if (group && savedDescription !== shownDescription) {
    setShownDescription(savedDescription);
    setDescription(savedDescription);
  }

  // Staff can open any group's page, so load it if it isn't one of the active
  // groups the page already has: once, and again whenever the connection comes
  // back, since a failed request leaves the page offline. A group that doesn't
  // exist stays missing.
  const staff = isStaff(state);
  const hasGroup = group != null;
  const missing = isGroupMissing(state, groupID);
  const online = !state.offline;
  React.useEffect(() => {
    if (staff && online && !hasGroup && !missing) {
      loadGroup(groupID);
    }
  }, [staff, online, hasGroup, missing, groupID, loadGroup]);

  // Signed-out visitors get no groups; the home page asks them to sign in.
  if (state.loaded && !state.currentUser) {
    return <Navigate to="/" replace />;
  }

  if (!group) {
    // Only staff can load a group that isn't active; students get its page
    // only for an active group, or their own.
    if (state.loaded && (!staff || missing)) {
      return <NotFound />;
    }
    return "loading...";
  }
  const ticket = getTicket(state, group.ticket_id);
  const location = state.locations[group.location_id];
  const ticketActive =
    ticket && !["resolved", "deleted"].includes(ticket.status);
  // On the ticket's own page, a resolved or deleted ticket still shows, so
  // staff can revive it or go on to the next one.
  const showTicket = ticketActive || (ticketPage && ticket);
  const helping = !!ticket && isTicketHelper(state, ticket);

  const inGroup = groupIsMine(state, group);
  // Groups stay open when staff turn party mode off, but can't ask for help.
  const partyOff = !state.config.party_enabled;

  const handleAssignmentSubmit = (args) => {
    app.makeRequest("update_group", Object.assign(args, { id: groupID }));
  };

  const handleLeaveGroup = () => {
    const leave = () => app.makeRequest("leave_group", group.id, true);

    if (
      ticketActive &&
      ticket.user &&
      ticket.user.id === state.currentUser.id
    ) {
      Swal.fire({
        title: "Are you sure?",
        text:
          "You have created a ticket for this group. If you leave the group, the" +
          " ticket will be deleted!",
        icon: "warning",
        showCancelButton: true,
        confirmButtonColor: "#3085d6",
        cancelButtonColor: "#d33",
        confirmButtonText: "Yes, do it!",
      }).then((result) => {
        if (result.value) {
          leave();
        }
      });
    } else {
      leave();
    }
  };

  const actionButton = inGroup ? (
    <React.Fragment>
      {partyOff && !ticketActive ? (
        <div className="alert alert-warning" role="status">
          Staff have turned off groups. Leave this group to ask for help on your
          own.
        </div>
      ) : (
        <PartyGroupLayoutButton
          color="default"
          disabled={ticketActive || !JSON.parse(state.config.is_queue_open)}
          onClick={() =>
            app.makeRequest("create_group_ticket", { id: group.id })
          }
        >
          {ticketActive
            ? `${
                ticket.user ? ticket.user.shortName : "Someone"
              } has asked for help`
            : JSON.parse(state.config.is_queue_open)
              ? "Ask for Help (as a group)"
              : "Queue is currently closed"}
        </PartyGroupLayoutButton>
      )}
      <hr />
      <PartyGroupLayoutButton color="danger" onClick={handleLeaveGroup}>
        Leave Group
      </PartyGroupLayoutButton>
    </React.Fragment>
  ) : (
    <React.Fragment>
      {group.group_status === "active" && (!partyOff || staff) && (
        <React.Fragment>
          <PartyGroupLayoutButton
            color="primary"
            onClick={() => joinGroup(state, group.id)}
          >
            Join Group
          </PartyGroupLayoutButton>
          <hr />
        </React.Fragment>
      )}
      <Link to="/" className="btn btn-outline-secondary btn-lg w-100">
        Return to Home
      </Link>
    </React.Fragment>
  );

  let onlineButtons = null;
  // The group's call and document, for its members. While staff help the
  // group in its room, its ticket's card has the same ones, which the server
  // keeps the ticket's: one Join Call. A ticket moved to another room has its
  // own, so the group's stay too.
  const ticketHasGroupsLinks =
    ticket &&
    ticket.status === "assigned" &&
    ticket.location_id === group.location_id;
  if (
    location.online &&
    group.group_status === "active" &&
    inGroup &&
    !ticketHasGroupsLinks
  ) {
    const callLink = firstWebLink(location.link, group.call_url);
    const docLink = firstWebLink(group.doc_url);
    const callButton = callLink && (
      <PartyGroupLayoutButton
        color="success"
        onClick={() => openLink(callLink)}
      >
        Join Call
      </PartyGroupLayoutButton>
    );
    const docButton = docLink && (
      <PartyGroupLayoutButton color="info" onClick={() => openLink(docLink)}>
        Open Shared Document
      </PartyGroupLayoutButton>
    );
    if (callButton || docButton) {
      onlineButtons = (
        <React.Fragment>
          {callButton}
          {docButton}
        </React.Fragment>
      );
    }
  }

  const handleDescriptionSubmit = () => {
    app.makeRequest("update_group", {
      id: groupID,
      description,
    });
  };

  return (
    <div>
      <Navbar state={state} mode={ticketPage ? "queue" : "party"} />
      <main>
        <div className="container pb-5">
          <Messages messages={state.messages} />
          {staff && ticket && ticket.status === "assigned" && !helping && (
            <div className="alert alert-warning text-center">
              This group is being helped by{" "}
              <strong>{ticket.helper.name}</strong>.
            </div>
          )}
          <div className="text-center">
            <h2 className="ticket-view-name">
              {state.assignments[group.assignment_id].name}{" "}
              {ticketQuestion(state, group)}
              <small className="d-block text-body-secondary mt-1">
                {group.group_status[0].toUpperCase() +
                  group.group_status.slice(1)}{" "}
                &middot; {location.name}
                {location.link && group.call_url && ` (${group.call_url})`}
              </small>
            </h2>
            {group.created && (
              <p className="ticket-view-text">
                Created {ticketTimeAgo(group)}.
              </p>
            )}
          </div>
          <div className="row">
            <div className="col-12 col-md-6 offset-md-3">
              <hr />
              <DescriptionBox
                editable
                locked={!inGroup}
                state={state}
                ticket={group}
                description={description}
                maxLength={MAX_TEXT_LENGTH}
                prompt="Encourage others to join the group!"
                placeholder="Hi! Anyone else want to work on this problem with me?"
                onChange={setDescription}
                onSubmit={handleDescriptionSubmit}
              />
            </div>
          </div>
          <div className="row">
            <div className="col-12 col-md-6 offset-md-3">
              <hr />
              <UpdateAssignmentBox
                state={state}
                elem={group}
                onSubmit={handleAssignmentSubmit}
              />
              {inGroup &&
                group.group_status === "active" &&
                location.online && (
                  <UpdateCallLinkBox group={group} location={location} />
                )}
            </div>
          </div>
          <hr />
          {(onlineButtons || actionButton) && (
            <div className="row mb-3">
              <div className="col-12 col-md-6 offset-md-3">
                <div className="card card-body bg-body-tertiary d-grid gap-2">
                  {onlineButtons}
                  {actionButton}
                </div>
              </div>
            </div>
          )}
          <div className="card-holder">
            {showTicket && (
              <div>
                <div className="card border-primary">
                  <h2 className="card-header text-bg-primary h6">
                    {inGroup ? "Your Ticket" : "Group's Ticket"}
                  </h2>
                  <div className="card-body">
                    <p className="ticket-view-text text-center">
                      {" "}
                      {ticketStatus(state, ticket)}{" "}
                    </p>
                    <hr />
                    <TicketButtons
                      embedded
                      links={inGroup || staff}
                      state={state}
                      ticket={ticket}
                    />
                  </div>
                </div>
              </div>
            )}
            <div>
              {group.attendees.map((attendance) => (
                <div className="card mb-2" key={attendance.id}>
                  <h2 className="card-header h6">
                    {attendance.user.isStaff ? "Staff" : "Student"}
                  </h2>
                  <div className="card-body">
                    {attendance.user.name}
                    <Pronouns of={attendance.user} />
                  </div>
                </div>
              ))}
            </div>
            {/* Its messages are left out for those who can't see the chat:
                a new chat box once they can, rather than one that takes the
                messages already there for new ones. */}
            <ChatBox
              key={`${group.id}-${inGroup || staff}`}
              canChat={inGroup || staff}
              currentUser={state.currentUser}
              id={group.id}
              messages={group.messages}
              mode="group"
            />
          </div>

          {state.config.ticket_prompt && (
            <div className="row">
              <div className="col-12 col-md-6 offset-md-3 text-center">
                <hr />
                <Markdown>{state.config.ticket_prompt}</Markdown>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}

function PartyGroupLayoutButton({ color, children, disabled, onClick }) {
  return (
    <button
      type="button"
      className={`btn btn-${color === "default" ? "outline-secondary" : color} btn-lg w-100`}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

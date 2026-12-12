import { useParams } from "react-router-dom";
import { Markdown } from "./markdown";
import React from "react";
import { app } from "../app_instance";
import { ChatBox } from "./chat_box";
import { DescriptionBox } from "./description_box";
import { Messages } from "./messages";
import { Navbar } from "./navbar";
import { Pronouns } from "./pronouns";
import { NotFound } from "./not_found";
import { PartyGroupLayout } from "./party_group_layout";
import { TicketButtons } from "./ticket_buttons";
import { UpdateAssignmentBox } from "./update_assignment_box";
import { UpdateLocationBox } from "./update_location_box";
import {
  getGroup,
  getTicket,
  groupIsActive,
  isActive,
  isLoading,
  isStaff,
  isTicketHelper,
  ticketAssignment,
  ticketIsMine,
  ticketLocation,
  ticketQuestion,
  ticketStatus,
} from "../state";
import { MAX_DESCRIPTION_LENGTH } from "../limits";

export function TicketLayout({ loadTicket, state }) {
  let id = +useParams().id;
  let ticket = getTicket(state, id);

  // Load the ticket if it isn't known, also when a link goes from one ticket to another.
  const missing = ticket == null;
  React.useEffect(() => {
    if (missing) {
      loadTicket(id);
    }
  }, [id, missing, loadTicket]);

  // The description being edited, reset whenever the ticket's saved one changes.
  const [description, setDescription] = React.useState("");
  const savedDescription = ticket ? ticket.description : undefined;
  const [shownDescription, setShownDescription] = React.useState(undefined);
  if (ticket && savedDescription !== shownDescription) {
    setShownDescription(savedDescription);
    setDescription(savedDescription);
  }

  const handleAssignmentSubmit = (args) => {
    app.makeRequest("update_ticket", Object.assign(args, { id }));
  };

  const handleDescriptionSubmit = () => {
    app.makeRequest("update_ticket", {
      id,
      description,
    });
  };

  if (ticket == null) {
    if (isLoading(state, id)) {
      return null; // TODO loading indicator instead of blank screen
    } else {
      return <NotFound />;
    }
  }

  if (!isStaff(state) && !ticketIsMine(state, ticket, true)) {
    return <NotFound />;
  }

  let assignment = ticketAssignment(state, ticket);
  let location = ticketLocation(state, ticket);
  let question = ticketQuestion(state, ticket);

  // A group's ticket, while the group is open, is shown as the group's page,
  // the same one its members and staff see from the party tab: its members,
  // description and ticket together, rather than the ticket's own description,
  // which says only that it's a group's. Once the group has closed, or has
  // asked for help again, it's shown as a ticket, with the ticket's own chat:
  // the page may still have this ticket as the group's, from before the group
  // asked again, but the group's page would show its new ticket.
  const group = getGroup(state, ticket.group_id);
  if (group && groupIsActive(group) && group.ticket_id === ticket.id) {
    return <PartyGroupLayout state={state} groupID={group.id} ticketPage />;
  }
  // A resolved or deleted ticket is kept as it was: the server refuses changes.
  const editable = isActive(ticket) && !ticket.group_id;

  return (
    <div>
      <Navbar state={state} mode="queue" />
      <main>
        <div className="container pb-5">
          <Messages messages={state.messages} />
          {isStaff(state) &&
            ticket.status === "assigned" &&
            !isTicketHelper(state, ticket) && (
              <div className="alert alert-warning text-center">
                This ticket is being helped by{" "}
                <strong>{ticket.helper.name}</strong>.
              </div>
            )}
          <div className="row ticket">
            <div className="col-12">
              <h2 className="ticket-view-name text-center">
                {ticket.status === "pending" && isStaff(state) ? (
                  "Help to View Name"
                ) : (
                  <>
                    {ticket.user.name}
                    <Pronouns of={ticket.user} />
                  </>
                )}
                <small className="d-block text-body-secondary mt-1">
                  {assignment.name} {question} &middot; {location.name}
                  {location.link && ticket.call_url && ` (${ticket.call_url})`}
                </small>
              </h2>
              <p className="ticket-view-text text-center">
                {" "}
                {ticketStatus(state, ticket)}{" "}
              </p>
            </div>
          </div>
          <div className="row">
            <div className="col-12 col-md-6 offset-md-3">
              <hr />
              <DescriptionBox
                locked={!editable}
                state={state}
                ticket={ticket}
                prompt="Please describe your issue below:"
                placeholder={
                  state.config.default_description ||
                  "It would be helpful if you could describe your issue. For example," +
                    ' "I have a SyntaxError in my ___ function. I’ve tried using ____ and ____."'
                }
                description={description}
                maxLength={MAX_DESCRIPTION_LENGTH}
                onChange={setDescription}
                onSubmit={handleDescriptionSubmit}
              />
            </div>
          </div>
          {editable && (
            <div className="row">
              <div className="col-12 col-md-6 offset-md-3">
                <hr />
                <UpdateAssignmentBox
                  state={state}
                  elem={ticket}
                  onSubmit={handleAssignmentSubmit}
                />
              </div>
            </div>
          )}
          {editable && (
            <div className="row">
              <div className="col-12 col-md-6 offset-md-3">
                <hr />
                <UpdateLocationBox state={state} ticket={ticket} />
              </div>
            </div>
          )}
          <TicketButtons state={state} ticket={ticket} />
          <div className="row">
            <div className="col-12 col-md-6 offset-md-3">
              <hr />
              {/* No key needed: each ticket gets a new page (ByID in app.jsx),
                  so a draft typed here doesn't carry over to the next one. */}
              <ChatBox
                // A resolved or deleted ticket's chat closes with it. A group's
                // ticket shows the group's page, whose chat stays open while
                // the group does.
                closed={!isActive(ticket)}
                currentUser={state.currentUser}
                mode="ticket"
                messages={ticket.messages}
                id={id}
              />
            </div>
          </div>
          {state.config.ticket_prompt && (
            <div className="row">
              <div className="col-12 col-md-6 offset-md-3">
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

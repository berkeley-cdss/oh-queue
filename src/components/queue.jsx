import { Navigate } from "react-router-dom";
import classNames from "classnames";
import { app } from "../app_instance";
import { loginPath } from "../common";
import { FilterControls } from "./filter_controls";
import { GroupActions } from "./group_actions";
import { Jumbotron } from "./jumbotron";
import { Messages } from "./messages";
import { MyAssignedTickets } from "./my_assigned_tickets";
import { PresenceIndicator } from "./presence_indicator";
import { RequestForm } from "./request_form";
import { Tab, Tabs } from "./tabs";
import { Ticket } from "./ticket";
import {
  applyFilter,
  getHelpingTicket,
  getMyTicket,
  getTickets,
  isStaff,
  isTicketHelper,
  ticketCount,
} from "../state";

export let Queue = ({ state }) => {
  if (!state.currentUser && state.config.party_enabled) {
    return <Navigate to="/" replace />;
  }
  let staff = isStaff(state);
  let myTicket = getMyTicket(state);
  let canAddTicket =
    !staff &&
    !myTicket &&
    (!state.config.party_enabled || state.config.allow_private_party_tickets);
  let showJumbotron = canAddTicket && !state.config.party_enabled;
  const myAssignedTickets = getTickets(state, "assigned").filter((ticket) =>
    isTicketHelper(state, ticket),
  );
  let pendingTickets = []
    .concat(
      ...getTickets(state, "rerequested").filter(
        (ticket) => isTicketHelper(state, ticket) || !ticket.helper,
      ),
    )
    .concat(...getTickets(state, "pending"))
    .concat(
      ...getTickets(state, "juggled").filter(
        (ticket) => isTicketHelper(state, ticket) || !ticket.helper,
      ),
    );
  let assignedTickets = getTickets(state, "assigned");
  const allHeldTickets = getTickets(state, "rerequested").concat(
    ...getTickets(state, "juggled"),
  );
  if (!staff) {
    assignedTickets.push(...allHeldTickets);
  }
  // On Hold is what other staff are holding. A hold that's yours, or one
  // released to anyone, is already in Waiting for you to pick up, so it isn't
  // listed twice.
  const heldTickets = allHeldTickets.filter(
    (ticket) => ticket.helper && !isTicketHelper(state, ticket),
  );
  let shouldHighlightAssigned = staff && getHelpingTicket(state);
  // Signed-out visitors get counts, not tickets: they see how long the queue is.
  let signedOut = !state.currentUser;
  let pendingCount = signedOut
    ? ticketCount(state, "pending")
    : pendingTickets.length;
  let assignedCount = signedOut
    ? ticketCount(state, "assigned")
    : assignedTickets.length;
  let signInToSee = (
    <div className="queue">
      <div className="no-results">
        <p className="h5">
          <a href={loginPath()}>Sign in</a> to see the queue
        </p>
      </div>
    </div>
  );
  let selectTab = (index) => app.selectQueueTab(index);
  let containerClass = classNames({
    container: true,
    "mt-4": !showJumbotron,
  });
  return (
    <div>
      {showJumbotron && <Jumbotron state={state} />}
      <div className={containerClass}>
        {!showJumbotron && canAddTicket && (
          <div className="row">
            <div className="col-md-8 offset-md-2">
              <div className="request-form">
                <RequestForm state={state} forceTicket />
              </div>
            </div>
          </div>
        )}
        {!showJumbotron && <Messages messages={state.messages} />}
        <PresenceIndicator
          state={state}
          hideWaitTime={!state.config.show_presence}
        />
        <MyAssignedTickets state={state} tickets={myAssignedTickets} />
        {!!myAssignedTickets.length && <hr />}
        {staff && <FilterControls state={state} />}
        {staff && <hr />}
        <Tabs selectedIndex={state.queueTabIndex} onSelect={selectTab}>
          <Tab label={`Waiting (${pendingCount})`}>
            {signedOut ? (
              signInToSee
            ) : (
              <TicketList
                tickets={pendingTickets}
                status="pending"
                state={state}
              />
            )}
          </Tab>
          {staff && (
            <Tab label={`On Hold (${heldTickets.length})`}>
              <TicketList tickets={heldTickets} status="held" state={state} />
            </Tab>
          )}
          <Tab
            label={`Assigned (${assignedCount})`}
            shouldHighlight={shouldHighlightAssigned}
          >
            {signedOut ? (
              signInToSee
            ) : (
              <TicketList
                tickets={assignedTickets}
                status="assigned"
                state={state}
              />
            )}
          </Tab>
        </Tabs>
      </div>
    </div>
  );
};

let TicketList = ({ tickets, state, status }) => {
  let filteredTickets = applyFilter(state.filter, tickets);
  let items = filteredTickets.map((ticket) => (
    <Ticket key={ticket.id} state={state} ticket={ticket} />
  ));
  var body;
  if (tickets.length === 0) {
    body = (
      <div className="no-results">
        <p className="h5">No help requests</p>
      </div>
    );
  } else if (items.length === 0) {
    body = (
      <div className="no-results">
        <p className="h5">No help requests matched your search</p>
      </div>
    );
  } else {
    body = [
      <GroupActions
        key="group"
        tickets={filteredTickets}
        status={status}
        state={state}
      />,
    ].concat(items);
  }

  return <div className="queue">{body}</div>;
};

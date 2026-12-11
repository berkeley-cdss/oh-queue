import { Link, useParams } from "react-router-dom";
import moment from "moment";
import React from "react";
import { app } from "../app_instance";
import { Messages } from "./messages";
import { Navbar } from "./navbar";
import { NotFound } from "./not_found";
import { OfflineIndicator } from "./offline_indicator";
import { Pager } from "./pager";
import { Pronouns } from "./pronouns";
import { Row } from "./row";
import { ticketLocation, timeComparator } from "../state";

export function UserLayout({ state }) {
  const userID = +useParams().id;

  // undefined until the server answers; null if the user doesn't exist or this
  // person can't see them, which the server answers with an error.
  const [userData, setUserData] = React.useState(undefined);
  const [page, setPage] = React.useState(0);

  // Asked for once, and again whenever the connection comes back, since a
  // failed request leaves the page offline and calls no callback.
  const online = !state.offline;
  const answered = userData !== undefined;
  React.useEffect(() => {
    if (online && !answered) {
      app.makeRequest("get_user", userID, (data) => {
        setUserData(data && data.user && data.tickets ? data : null);
      });
    }
  }, [userID, online, answered]);

  if (userData === undefined) {
    return (
      <div>
        <Navbar state={state} mode="ticket_history" />
        <OfflineIndicator offline={state.offline && state.loaded} />
        <div className="container mt-3">
          <Messages messages={state.messages} />
        </div>
      </div>
    );
  }

  if (userData === null) {
    return (
      <div>
        <Navbar state={state} mode="ticket_history" />
        {/* The server's reason, such as an expired sign-in. It goes when
            another page opens. */}
        <div className="container mt-3">
          <Messages messages={state.messages} />
        </div>
        <NotFound />
      </div>
    );
  }

  const rows = [...userData.tickets]
    .sort(
      (a, b) => -timeComparator(moment.utc(a.created), moment.utc(b.created)),
    )
    .map((ticket) => (
      <Row
        key={ticket.id}
        title={(ticket.user ? ticket.user.name : "Someone") + "'s Ticket"}
        link={`/tickets/${ticket.id}`}
        prop1={moment().to(moment.utc(ticket.created))}
        // The page's locations may not have arrived yet.
        prop2={ticketLocation(state, ticket)?.name ?? ""}
      />
    ));

  const me = state.currentUser;
  const fromActivityLog = !!me && me.isStaff && me.id !== userID;

  return (
    <div>
      <Navbar state={state} mode="ticket_history" />
      <OfflineIndicator offline={state.offline && state.loaded} />
      <main>
        <div className="hero">
          <div className="container">
            <h2>
              {userData.user.name}
              <Pronouns of={userData.user} />
            </h2>
            <p>{userData.user.email}</p>
            {/* Staff reach other people's histories from the Activity Log.
                A student has no Activity Log to go back to, and one's own
                history comes from the navbar, not the list. */}
            {fromActivityLog && (
              <div className="activity-buttons">
                <Link to="/activity_log" className="btn btn-warning">
                  Back to list
                </Link>
              </div>
            )}
          </div>
        </div>
        <div className="container">
          <Messages messages={state.messages} />
          <h3 className="h4">History</h3>
          <div>
            <div className="queue">
              {rows.slice(page * 50, (page + 1) * 50)}
            </div>
            <Pager page={page} setPage={setPage} pages={rows.length / 50} />
          </div>
        </div>
      </main>
    </div>
  );
}

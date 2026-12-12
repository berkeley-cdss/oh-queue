import moment from "moment";
import React from "react";
import { app } from "../app_instance";
import { firstWebLink, openLink } from "../common";
import {
  isStaff,
  isTicketHelper,
  ticketLocation,
  ticketTimeToReRequest,
} from "../state";

export class TicketButtons extends React.Component {
  constructor(props) {
    super(props);
    this.assign = this.assign.bind(this);
    this.returnTo = this.returnTo.bind(this);
    this.delete = this.delete.bind(this);
    this.resolveAndNext = this.resolveAndNext.bind(this);
    this.resolveAndLocalNext = this.resolveAndLocalNext.bind(this);
    this.comeBackLater = this.comeBackLater.bind(this);
    this.releaseToAnyone = this.releaseToAnyone.bind(this);
    this.releaseToMe = this.releaseToMe.bind(this);
    this.rerequest = this.rerequest.bind(this);
    this.cancelRerequest = this.cancelRerequest.bind(this);
    this.resolve = this.resolve.bind(this);
    this.unassign = this.unassign.bind(this);
    this.reassign = this.reassign.bind(this);
    this.next = this.next.bind(this);
    this.requestResolve = this.requestResolve.bind(this);

    this.refresher = null;
  }

  componentDidMount() {
    this.refresher = setInterval(this.forceUpdate.bind(this), 1000);
  }

  componentWillUnmount() {
    clearInterval(this.refresher);
  }

  assign() {
    app.makeRequest("assign", [this.props.ticket.id], true);
  }

  returnTo() {
    app.makeRequest("return_to", [this.props.ticket.id]);
  }

  delete() {
    if (!confirm("Delete this ticket?")) return;
    app.makeRequest("delete", [this.props.ticket.id]);
  }

  resolveAndNext() {
    this.requestResolve({ followRedirect: true });
  }

  resolveAndLocalNext() {
    this.requestResolve({ followRedirect: true, local: true });
  }

  comeBackLater() {
    app.makeRequest("juggle", { ticket_ids: [this.props.ticket.id] }, true);
  }

  releaseToAnyone() {
    if (!confirm("Release this ticket to anyone else?")) return;
    app.makeRequest("release_holds", { ticket_ids: [this.props.ticket.id] });
  }

  releaseToMe() {
    if (
      this.props.ticket.helper &&
      !confirm("Take over responsibility for this ticket?")
    )
      return;
    app.makeRequest("release_holds", {
      ticket_ids: [this.props.ticket.id],
      to_me: true,
    });
  }

  rerequest() {
    app.makeRequest("rerequest", { ticket_ids: [this.props.ticket.id] });
  }

  cancelRerequest() {
    app.makeRequest("cancel_rerequest", { ticket_ids: [this.props.ticket.id] });
  }

  resolve() {
    this.requestResolve();
  }

  unassign() {
    app.makeRequest("unassign", [this.props.ticket.id]);
  }

  reassign() {
    if (!confirm("Reassign this ticket?")) return;
    // Taking it from the staff member helping it, which Help would refuse.
    // Naming them, so if it's changed hands since, no one else loses it.
    app.makeRequest(
      "assign",
      {
        ticket_ids: [this.props.ticket.id],
        take_over_from: this.props.ticket.helper.id,
      },
      true,
    );
  }

  next() {
    app.makeRequest("next", [this.props.ticket.id], true);
  }

  requestResolve({ followRedirect = false, local = false } = {}) {
    const payload = { ticket_ids: [this.props.ticket.id] };
    if (local) {
      payload.local = true;
    }
    app.makeRequest("resolve", payload, followRedirect);
  }

  render() {
    // links: whether to offer the call and document of the help, which only
    // those helping it and those it's for may join.
    let { embedded, links = true, state, ticket } = this.props;
    let staff = isStaff(state);

    function makeButton(text, style, action) {
      return (
        <button
          type="button"
          key={text}
          onClick={action}
          // "default" was Bootstrap 3's plain button; Bootstrap 5's is the outline one.
          className={`btn btn-${style === "default" ? "outline-secondary" : style} btn-lg w-100`}
        >
          {text}
        </button>
      );
    }

    let onlineButtons = [];
    let topButtons = [];
    let bottomButtons = [];

    if (
      staff &&
      (ticket.status === "resolved" || ticket.status === "deleted")
    ) {
      topButtons.push(makeButton("Revive", "danger", this.unassign));
    }

    if (ticket.status === "pending") {
      bottomButtons.push(makeButton("Delete", "danger", this.delete));
      if (staff) {
        topButtons.push(makeButton("Help", "primary", this.assign));
      }
    }
    if (ticket.status === "assigned") {
      const callLink = firstWebLink(
        ticketLocation(state, ticket).link,
        ticket.call_url,
        ticket.helper.call_url,
      );
      if (links && callLink) {
        onlineButtons.push(
          makeButton("Join Call", "success", () => openLink(callLink)),
        );
      }
      const docLink = firstWebLink(ticket.doc_url, ticket.helper.doc_url);
      if (links && docLink) {
        onlineButtons.push(
          makeButton("Open Shared Document", "info", () => openLink(docLink)),
        );
      }

      const resolveButton = makeButton(
        "Resolve",
        "founders-rock",
        this.resolve,
      );
      if (staff && isTicketHelper(state, ticket)) {
        // The helper's three ways to resolve sit together; Requeue and
        // Come Back Later, which hand the ticket on, go below the line.
        topButtons.push(resolveButton);
        topButtons.push(
          makeButton(
            "Resolve and Next in Room",
            "primary",
            this.resolveAndLocalNext,
          ),
        );
        topButtons.push(
          makeButton("Resolve and Next", "primary", this.resolveAndNext),
        );
        bottomButtons.push(
          makeButton("Requeue", "founders-rock", this.unassign),
        );
        bottomButtons.push(
          makeButton("Come Back Later", "warning", this.comeBackLater),
        );
      } else {
        bottomButtons.push(resolveButton);
        if (staff) {
          topButtons.push(makeButton("Reassign", "warning", this.reassign));
          topButtons.push(makeButton("Next Ticket", "default", this.next));
        }
      }
    }
    if (
      staff &&
      (ticket.status === "resolved" || ticket.status === "deleted")
    ) {
      topButtons.push(makeButton("Next Ticket", "default", this.next));
    }
    if (ticket.status === "juggled") {
      const isWaiting = moment.utc(ticket.rerequest_threshold).isAfter();
      if (staff) {
        if (isTicketHelper(state, ticket)) {
          if (isWaiting) {
            topButtons.push(
              makeButton(
                "Continue helping (ahead of schedule)",
                "danger",
                this.returnTo,
              ),
            );
          } else {
            topButtons.push(
              makeButton("Continue helping", "warning", this.returnTo),
            );
          }
        } else {
          topButtons.push(makeButton("Take over", "warning", this.releaseToMe));
        }
        if (ticket.helper) {
          topButtons.push(
            makeButton("Release hold", "danger", this.releaseToAnyone),
          );
        }
        bottomButtons.push(makeButton("Delete", "danger", this.delete));
        bottomButtons.push(
          makeButton("Resolve", "founders-rock", this.resolve),
        );
      } else {
        if (isWaiting) {
          const remainingTime = ticketTimeToReRequest(ticket);
          topButtons.push(
            makeButton(
              "You can re-request help " + remainingTime,
              "warning disabled",
            ),
          );
        } else {
          topButtons.push(
            makeButton("Re-request help", "warning", this.rerequest),
          );
        }
        bottomButtons.push(
          makeButton("Resolve", "founders-rock", this.resolve),
        );
      }
    }
    if (ticket.status === "rerequested") {
      if (staff) {
        if (isTicketHelper(state, ticket)) {
          topButtons.push(
            makeButton("Continue helping", "warning", this.returnTo),
          );
        } else {
          topButtons.push(makeButton("Take over", "warning", this.releaseToMe));
        }
        if (ticket.helper) {
          topButtons.push(
            makeButton("Release hold", "danger", this.releaseToAnyone),
          );
        }
        bottomButtons.push(
          makeButton("Resolve", "founders-rock", this.resolve),
        );
      } else {
        topButtons.push(
          makeButton("Help re-requested, wait for staff", "warning disabled"),
        );
        bottomButtons.push(
          makeButton("Cancel request", "danger", this.cancelRerequest),
        );
      }
    }

    let onlineHR = onlineButtons.length ? <hr /> : null;
    let hr = topButtons.length && bottomButtons.length ? <hr /> : null;

    if (!(topButtons.length || bottomButtons.length)) {
      return null;
    }

    const contents = (
      <React.Fragment>
        {!!onlineButtons.length && (
          <div className="d-grid gap-2">{onlineButtons}</div>
        )}
        {onlineHR}
        {!!topButtons.length && (
          <div className="d-grid gap-2">{topButtons}</div>
        )}
        {hr}
        {!!bottomButtons.length && (
          <div className="d-grid gap-2">{bottomButtons}</div>
        )}
      </React.Fragment>
    );

    if (embedded) {
      return contents;
    }

    return (
      <div className="row">
        <div className="col-12 col-md-6 offset-md-3">
          <hr />
          <div className="card card-body bg-body-tertiary">{contents}</div>
        </div>
      </div>
    );
  }
}

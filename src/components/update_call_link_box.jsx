import React from "react";
import { app } from "../app_instance";
import { CallLinkField } from "./call_link_field";
import { savedCallLink } from "../common";

// For a group at an online location: changes its breakout room or call link.
export function UpdateCallLinkBox({ group, location }) {
  const id = React.useId();

  // The call link being edited, reset whenever the group's saved one changes.
  const savedLink = group.call_url || "";
  const [callLink, setCallLink] = React.useState(savedLink);
  const [shownLink, setShownLink] = React.useState(savedLink);
  if (savedLink !== shownLink) {
    setShownLink(savedLink);
    setCallLink(savedLink);
  }

  const submit = (e) => {
    e.preventDefault();
    app.makeRequest("update_group", { id: group.id, "call-link": callLink });
  };

  return (
    <form onSubmit={submit}>
      <CallLinkField
        id={id}
        linkKnown={!!location.link}
        value={callLink}
        onChange={setCallLink}
        button
        changed={savedCallLink(callLink, !!location.link) !== savedLink}
      />
    </form>
  );
}

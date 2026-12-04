import React from "react";
import { app } from "../app_instance";
import { SelectPicker } from "./select_picker";
import { isStaff } from "../state";

// For a student who has moved: changes their ticket's location and, online,
// its breakout room or call link, where the request form asks for one.
export function UpdateLocationBox({ state, ticket }) {
  const id = React.useId();
  const [locationId, setLocationId] = React.useState("");

  // The call link being edited, reset whenever the ticket's saved one changes.
  const savedLink = ticket.call_url || "";
  const [callLink, setCallLink] = React.useState(savedLink);
  const [shownLink, setShownLink] = React.useState(savedLink);
  if (savedLink !== shownLink) {
    setShownLink(savedLink);
    setCallLink(savedLink);
  }

  let filteredLocations = Object.values(state.locations)
    .filter((location) => location.visible)
    .sort((a, b) => a.name.localeCompare(b.name));
  if (isStaff(state)) {
    return null;
  }

  const moving = !!locationId && locationId != ticket.location_id;
  const location = state.locations[moving ? locationId : ticket.location_id];
  const linkKnown = !!(location && location.link);
  // As in the request form: online, but at the Online location only when
  // students set their own link there.
  const askLink =
    !!location &&
    location.online &&
    (location.name !== "Online" ||
      JSON.parse(state.config.students_set_online_link));
  const linkChanged = askLink && callLink.trim() !== savedLink;

  // A breakout room isn't a call link, nor a call link a breakout room: when
  // the chosen location asks for the other, start the field over, or go back
  // to the saved link at the ticket's own location. Otherwise keep what's typed.
  const chooseLocation = (newId) => {
    const chosen = state.locations[newId];
    if (linkKnown !== !!(chosen && chosen.link)) {
      setCallLink(newId == ticket.location_id ? savedLink : "");
    }
    setLocationId(newId);
  };

  const submit = (e) => {
    e.preventDefault();
    const data = { id: ticket.id };
    if (moving) {
      data.location_id = locationId;
    }
    if (askLink && (moving || linkChanged)) {
      data["call-link"] = callLink;
    }
    // Done moving once the move is saved (the ticket comes back, with its id),
    // but not if it's refused.
    app.makeRequest("update_ticket", data, (response) => {
      if (response && response.id) {
        setLocationId("");
      }
    });
  };

  return (
    <form onSubmit={submit}>
      <label htmlFor={id} className="form-label h5">
        If you have moved, please update your new location here:
      </label>
      <div className="input-group input-group-lg">
        <SelectPicker
          id={id}
          options={filteredLocations}
          placeholder="Location"
          name="location"
          value={locationId}
          onChange={(e) => chooseLocation(e.target.value)}
        />
        {/* Not a submit button unless moving: as the form's first, disabled,
            it would stop Enter in the link field from sending the form. */}
        <button
          type={moving ? "submit" : "button"}
          className="btn btn-outline-primary"
          aria-label="Update location"
          disabled={!moving}
        >
          Update
        </button>
      </div>
      {askLink && (
        <div className="mt-3">
          <label className="form-label" htmlFor={`${id}-call-link`}>
            {linkKnown ? "Breakout Room (optional)" : "Video Call Link"}
          </label>
          {/* Moving, the location's button saves the room too. */}
          <div className={moving ? undefined : "input-group input-group-lg"}>
            <input
              className="form-control form-control-lg"
              type="text"
              id={`${id}-call-link`}
              name="call-link"
              placeholder={
                linkKnown ? "Breakout Room 6" : "meet.google.com/xyz"
              }
              required={!linkKnown}
              value={callLink}
              onChange={(e) => setCallLink(e.target.value)}
            />
            {!moving && (
              <button
                type="submit"
                className="btn btn-outline-primary"
                aria-label={
                  linkKnown ? "Update breakout room" : "Update video call link"
                }
                disabled={!linkChanged}
              >
                Update
              </button>
            )}
          </div>
        </div>
      )}
    </form>
  );
}

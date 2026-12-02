import React from "react";
import { isStaff } from "../state";
import { CharacterCount } from "./character_count";

export function DescriptionBox({
  editable,
  locked,
  state,
  ticket,
  prompt,
  placeholder,
  description,
  maxLength,
  onChange,
  onSubmit,
}) {
  const id = React.useId();
  let staff = isStaff(state);

  if ((!editable && staff) || locked) {
    return (
      <p className="ticket-view-desc">
        {ticket.description ? ticket.description : <i>No description</i>}
      </p>
    );
  } else {
    return (
      <div>
        <label htmlFor={id} className="form-label h5">
          {prompt}
        </label>
        <textarea
          id={id}
          className="form-control description-box"
          value={description || ""}
          onChange={(e) => onChange(e.target.value)}
          rows="5"
          maxLength={maxLength}
          aria-describedby={`${id}-count`}
          placeholder={placeholder}
        />
        <CharacterCount
          id={`${id}-count`}
          length={(description || "").length}
          max={maxLength}
        />
        {description !== ticket.description ? (
          <button
            type="button"
            onClick={onSubmit}
            className="description-button btn btn-primary btn-lg w-100"
          >
            Save Description
          </button>
        ) : null}
      </div>
    );
  }
}

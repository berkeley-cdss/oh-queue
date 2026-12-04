// A ticket's or group's breakout room, at a location with its own link, or
// its video call link, at an online location without one, as the request form
// asks for them. With `button`, an Update button that sends the form.
export function CallLinkField({
  id,
  linkKnown,
  value,
  onChange,
  button,
  changed,
}) {
  return (
    <div className="mt-3">
      <label className="form-label" htmlFor={id}>
        {linkKnown ? "Breakout Room (optional)" : "Video Call Link"}
      </label>
      <div className={button ? "input-group input-group-lg" : undefined}>
        <input
          className="form-control form-control-lg"
          type="text"
          id={id}
          name="call-link"
          placeholder={linkKnown ? "Breakout Room 6" : "meet.google.com/xyz"}
          required={!linkKnown}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
        {button && (
          <button
            type="submit"
            className="btn btn-outline-primary"
            aria-label={
              linkKnown ? "Update breakout room" : "Update video call link"
            }
            disabled={!changed}
          >
            Update
          </button>
        )}
      </div>
    </div>
  );
}

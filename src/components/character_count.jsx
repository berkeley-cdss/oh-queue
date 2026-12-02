import classNames from "classnames";

// Shown from this share of the limit, so short descriptions aren't cluttered.
const SHOW_FROM = 0.8;

/* How much of a text box's maxLength is used, once it's close. The browser
 * cuts off pasted text past maxLength without saying so, so this is how
 * people find out. The text box should name it in aria-describedby. */
export function CharacterCount({ id, length, max }) {
  // Nothing until then, not an empty line taking up space (an
  // aria-describedby naming an id that isn't there is ignored).
  if (length < max * SHOW_FROM) {
    return null;
  }
  const full = length >= max;
  return (
    <div id={id} className={classNames("form-text", { "text-danger": full })}>
      {`${length.toLocaleString()} / ${max.toLocaleString()} characters` +
        (full ? ". Anything longer is cut off." : "")}
    </div>
  );
}

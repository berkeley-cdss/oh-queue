import classNames from "classnames";

// Shown from this share of the limit, so short descriptions aren't cluttered.
const SHOW_FROM = 0.8;

/* How much of a text box's maxLength is used, once it's close. The browser
 * cuts off pasted text past maxLength without saying so, so this is how
 * people find out. The text box should name it in aria-describedby. */
export function CharacterCount({ id, length, max }) {
  const near = length >= max * SHOW_FROM;
  const full = length >= max;
  return (
    <div id={id} className={classNames("form-text", { "text-danger": full })}>
      {near &&
        `${length.toLocaleString()} / ${max.toLocaleString()} characters` +
          (full ? ". Anything longer is cut off." : "")}
    </div>
  );
}

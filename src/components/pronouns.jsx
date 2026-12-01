// A person's pronouns, after their name, if they share them in bCourses.
export function Pronouns({ of }) {
  if (!of?.pronouns) {
    return null;
  }
  return (
    <small className="text-body-secondary fw-normal ms-1">
      ({of.pronouns})
    </small>
  );
}

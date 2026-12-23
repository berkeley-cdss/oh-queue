# Development

How the code fits together. To set up the app on your computer, see [Installation](../README.md#installation). To get a change merged, see [CONTRIBUTING.md](../CONTRIBUTING.md).

## Architecture

The queue is a Flask app (`oh_queue/`) and a React app (`src/`), with a Postgres database (SQLite in development). Flask renders the pages outside a course, such as the landing page and the list of courses, from `oh_queue/templates/pages/`. Everything under `/offerings/<bCourses course id>/` is the React app: Flask sends the same nearly empty page (`templates/index.html`) for each of those URLs, and React Router picks what to show.

### The page polls over HTTP

There are no websockets, though some names and comments (`src/socket.js`, `socket_error`, `emit_event`) are left from when there were. `src/socket.js` sends each request as an ordinary POST to `/offerings/<bCourses course id>/api/<name>`, one at a time.

- **Polling.** The page calls `connect` every 10 seconds, and gets the course's whole state back: tickets, groups, locations, assignments, settings, and who's signed in. A hidden tab calls it once a minute, unless its person could need a notification (staff, or a student with a ticket or group).
- **Actions.** Everything else, such as `create` or `resolve`, is sent when someone does something. The answer updates only their own page. Everyone else sees the change at their next poll.

Every answer has the same shape: `{"action": ..., "updates": [[event, payload], ...]}`. `action` is what the function returned, such as a message to show or a page to go to. `updates` are what it sent with `emit_state`, `emit_event` or `emit_group_event`, and `App` (`src/components/app.jsx`) applies them to the page's state.

`App` holds all of the page's state, and draws the whole page again when it changes. `src/state.ts` has the state's types and the functions that read and change it. Other components get the state as a prop, and call `app.makeRequest` to send a request.

### API endpoints

The page's endpoints are the functions in `oh_queue/views.py` marked `@api("<name>")`:

```python
@api("add_assignment")
@is_staff
def add_assignment(data):
```

- `@api` goes first, then who may call it: `@logged_in`, `@is_staff`, `@is_admin`, `@requires_ticket_access` or `@requires_group_access`. Without one of those, anyone can call it, signed in or not.
- **The parameter's name matters.** It picks how the request's body is checked (`REQUEST_READERS`): `data` and `form` must be an object, `ticket_ids` a list of IDs, `ticket_id`, `group_id` and `user_id` one ID, and `body` isn't checked at all. Any other name is an error when the app starts.
- Filter every query by course (`course=get_course()`), so one course can't reach another's rows.
- Convert IDs from a request with `as_id`. SQLite matches the text `"5"` to the number 5, so the tests pass, but Postgres gives an error.
- What a student may see of someone else's ticket is decided in `public_ticket_json`. A field added there goes to everyone in the course.

The functions marked `@sudo_api` are different: scripts call them with an API key (see [api.md](api.md)).

### Courses

Each course that's been set up is an `Offering`. Other tables' rows belong to one through their `course` column, which holds the offering's `key`. In production, the key is always the bCourses course ID, as text (`"1234567"`). Staging also has courses moved from the old per-course sites, which keep their old keys, such as `cs61a`. So don't treat `course` as a bCourses ID, or build a URL from it: use `Offering.canvas_id`.

People are the exception. A `User` is one person across every course, with sets of the keys of the courses they're staff, admins or students in.

### Signing in and roles

People sign in with bCourses, and their courses and roles are read only then (`oh_queue/login.py`). Someone added to a course, or given a new role, has to log out and sign in again before the queue knows. A sign-in lasts 12 hours, or 2 hours without a request, though an open queue page keeps polling.

| In bCourses | In the queue |
| --- | --- |
| Teacher, Lead TA | staff and admin |
| TA | staff |
| Student | student |
| Member of the course `ADMIN_OVERRIDE_CANVAS_COURSE_ID` | staff and admin in every course |

### Settings

A course's settings are rows in `config_entries`, stored as text (`"true"`, `"5"`). To add one, add its default to `CONFIG_DEFAULTS` in `views.py`, and its name to `CONFIG_TEXT` or `CONFIG_TOGGLES` so it's checked when it's saved. Then add a control for it on one of the Admin pages (`src/components/admin_*_manager.jsx`). Courses that already exist get the default the next time someone opens them.

The last value in `CONFIG_DEFAULTS` says whether the setting is sent to the page, for everyone who opens it. Keep it `False` for anything secret, like the magic word.

### Where things are

| Path | What it has |
| --- | --- |
| `oh_queue/views.py` | The course pages' API |
| `oh_queue/models.py` | The database's tables |
| `oh_queue/offerings.py` | The list of courses, and importing and removing them |
| `oh_queue/login.py`, `canvas_service.py` | Signing in, and the calls to bCourses |
| `oh_queue/fake_canvas.py`, `dev_login.py` | The stand-in for bCourses in development |
| `oh_queue/api_keys.py` | API keys for scripts |
| `oh_queue/sentry.py` | Reporting errors to Sentry (see [operations.md](operations.md#errors)) |
| `oh_queue/schema_check.py`, `migrations/` | Database migrations (see [migrations.md](migrations.md)) |
| `oh_queue/vite.py` | Adding the React app to the page |
| `src/components/` | The React components; `app.jsx` has the routes |
| `src/limits.ts` | The forms' copies of limits in `views.py`: change both |
| `config.py`, `.env.example` | Settings from environment variables |
| `tests/` | Server tests, with browser tests in `tests/e2e` and `tests/a11y` |

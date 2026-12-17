# API

Scripts can get a course's tickets, locations and assignments from the queue, at `/offerings/<bCourses course id>/api/sudo/<name>`, for example to chart how many tickets come in each day, or how many are online. Each request needs an API key, which a course admin (an instructor or Lead TA in bCourses) makes on the course's Admin page, under API Keys. Keys work as in sections. A key:

- works only in the course it was made in, and only while its owner is an admin there;
- stops working if its owner hasn't signed in to the queue for 7 days (`API_KEY_ROLE_MAX_AGE`, in seconds), because bCourses roles are only read at sign-in. Signing in again will make it work again;
- can only call the functions below. It can't list, create, revoke or rotate keys, or change the queue. Do that on the Admin page, where any admin can revoke any key in the course and rotate their own.

Only a hash of each key is stored, so a key is shown once, when it's made. Every request made with a key is logged (`oh_queue.api_keys`) with the key, its owner and the function. After 10 failed key attempts in 15 minutes, a client's invalid keys are refused with HTTP 429 until the window passes. Valid keys keep working, so bad attempts from a shared address can't lock out scripts with real keys. (So the limit doesn't slow guessing; keys are 256-bit random, so they can't be guessed.) Clients are told apart by `X-Forwarded-For`, so behind a load balancer set `TRUSTED_PROXY_HOPS=1` and close the service to everything else, as production does (see [Load balancer](../README.md#load-balancer)); otherwise every request looks like it came from the load balancer, and 10 bad attempts from anyone count against everyone.

## Functions

Each returns the table's rows as they're stored: every column, with times in UTC as ISO 8601 (`"2026-09-01T17:30:00+00:00"`) and statuses by name. People are only their ids (`user_id`, the student who asked, and `helper_id`, the staff member who helped), with no names or emails.

- **`get_tickets`**, with `start_time` and `end_time` in Unix seconds: the tickets created from `start_time` up to, but not including, `end_time`, oldest first, whatever their status (including deleted ones). At most 31 days at a time; for longer, ask for each month.
- **`get_locations`**: every location the course has had, including hidden ones. A ticket's `location_id` is one of these; `online` says whether it's an online location, and `asks_call_link` whether an online one asks students for a call link (or, with a `link` of its own, a breakout room); where it doesn't, helpers use their own.
- **`get_assignments`**: every assignment the course has had, including hidden ones. A ticket's `assignment_id` is one of these.

## Example Request

```
curl -X POST \
  -H "Authorization: Bearer $OH_QUEUE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"args": {"start_time": 1788220800, "end_time": 1788825600}}' \
  "https://<queue site>/offerings/<bCourses course id>/api/sudo/get_tickets"
```

The arguments go in `"args"`; for `get_locations` and `get_assignments`, send `{"args": {}}`. Unlike sections, there's no `"email"` to act as someone else, since these functions return the same data to any admin. In Python, with pandas:

```python
import os

import pandas as pd
import requests

response = requests.post(
    "https://<queue site>/offerings/<bCourses course id>/api/sudo/get_tickets",
    headers={"Authorization": f"Bearer {os.environ['OH_QUEUE_API_KEY']}"},
    json={"args": {"start_time": 1788220800, "end_time": 1788825600}},
)
body = response.json()
if not body["success"]:
    raise RuntimeError(body["message"])
tickets = pd.DataFrame(body["data"])
```

Responses are `{"success": true, "data": [...]}` on success. If the function itself fails (say, a range longer than 31 days), the response is `{"success": false, "message": ...}` with HTTP 200. If the request is refused (a bad key, a body that isn't JSON, missing arguments), it has the same shape with an HTTP error status. Check `success`, not only the status code.

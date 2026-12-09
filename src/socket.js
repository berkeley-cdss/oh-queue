function timeoutPromise(ms, promise) {
  return new Promise((resolve, reject) => {
    const timeoutId = setTimeout(() => {
      reject(new Error("promise timeout"));
    }, ms);
    promise.then(
      (res) => {
        clearTimeout(timeoutId);
        resolve(res);
      },
      (err) => {
        clearTimeout(timeoutId);
        reject(err);
      },
    );
  });
}

async function post(endpoint, data) {
  const promise = fetch(endpoint, {
    method: "POST",
    cache: "no-cache",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
  return timeoutPromise(10000, promise).then((resp) => {
    // Refused (no longer enrolled in the course), gone (the course was
    // hidden) or unavailable (the database doesn't match the migrations): if
    // the page itself now fails too, reload it, so it shows the server's
    // explanation instead of seeming offline. Checking the page first means an
    // API error alone can't make the page reload over and over. Only the app's
    // own 503, which is JSON: Cloud Run answers 503 itself when no instance is
    // free, and that passes, so it's treated as offline until the next poll.
    const isJson = (resp.headers.get("Content-Type") || "").includes(
      "application/json",
    );
    // Too big to send (MAX_CONTENT_LENGTH): a warning, as the request's
    // answer, rather than seeming offline.
    if (resp.status === 413) {
      return {
        action: {
          messages: [
            {
              category: "danger",
              text: "That's too much to send at once. Try something shorter.",
            },
          ],
        },
        updates: [],
      };
    }
    // A request the server can't read (a malformed one, which the page
    // shouldn't send): its message, as a warning, rather than seeming offline.
    if (resp.status === 400 && isJson) {
      return resp.json().then(({ message }) => ({
        action: {
          messages: [
            {
              category: "warning",
              text: message || "That request couldn't be read.",
            },
          ],
        },
        updates: [],
      }));
    }
    if (
      resp.status === 403 ||
      resp.status === 404 ||
      (resp.status === 503 && isJson)
    ) {
      // With a timeout too, so a hung check can't stop the page's polling.
      return timeoutPromise(
        10000,
        fetch(window.location.href, { cache: "no-cache" }),
      ).then((page) => {
        if (!page.ok) {
          window.location.reload();
        }
        throw new Error(`${endpoint} answered ${resp.status}`);
      });
    }
    // The body too: a server that sends the headers and then stalls would
    // otherwise leave the request, and so the page's polling, waiting forever.
    return timeoutPromise(10000, resp.json());
  });
}

// How often the page asks for the queue's state. The end to end tests set
// window.ohQueuePollMs before the page loads (tests/e2e/conftest.py), so
// they wait a second for each poll rather than ten.
export const POLL_MS = window.ohQueuePollMs || 10000;
// How often a hidden page asks, when nothing would notify its person
// (needsPromptUpdates): each poll has the server rebuild the whole queue, and
// tabs are often left open in the background all day. A minute, or six of
// the tests' polls.
export const HIDDEN_POLL_MS = 6 * POLL_MS;

export class Socket {
  // needsPromptUpdates: whether the page must keep polling every POLL_MS
  // while hidden, because an update could notify its person.
  constructor({ needsPromptUpdates = () => true } = {}) {
    this.handlers = new Map();
    this.jobs = [];
    // How many actions' answers have been applied: a poll answered after one
    // that came while it was out may be older than it (see poll).
    this.actionsAnswered = 0;
    // Whether the last poll was sent again at once, after its answer was dropped.
    this.repolled = false;
    this.needsPromptUpdates = needsPromptUpdates;
    this.polling = false;
    this.pollTimer = null;
    this.lastPollAt = 0;
    // A page shown again goes back to polling every POLL_MS: at once if
    // that long has passed since the last poll, otherwise when it has, rather
    // than when the minute set while it was hidden is up.
    document.addEventListener("visibilitychange", () => {
      if (document.hidden || this.polling) {
        return;
      }
      const wait = POLL_MS - (Date.now() - this.lastPollAt);
      if (wait <= 0) {
        this.poll();
      } else {
        clearTimeout(this.pollTimer);
        this.pollTimer = setTimeout(() => this.poll(), wait);
      }
    });
    this.poll();
  }

  // Asks for the queue's state now, then again a while after the answer
  // comes, so a slow answer never has the next poll waiting behind it.
  //
  // Not in the line of actions (emit), so a click never waits for a poll,
  // which may take up to the timeout. If an action is answered while a poll
  // is out, the server may have read the poll's state before that action, so
  // its answer is dropped rather than undo what the action showed, and asked
  // for again.
  poll() {
    if (this.polling) {
      return;
    }
    clearTimeout(this.pollTimer);
    this.polling = true;
    this.lastPollAt = Date.now();
    const actionsAnswered = this.actionsAnswered;
    const stale = () => this.actionsAnswered !== actionsAnswered;
    this.actuallyEmit(
      "connect",
      { url: window.location.href },
      null,
      stale,
    ).finally(() => {
      this.polling = false;
      // A dropped answer is asked for again at once, so the page isn't a
      // whole poll behind: but only once in a row, so actions answered during
      // every poll can't keep it polling nonstop.
      const repoll = stale() && !this.repolled;
      this.repolled = repoll;
      const delay = repoll
        ? 0
        : document.hidden && !this.needsPromptUpdates()
          ? HIDDEN_POLL_MS
          : POLL_MS;
      this.pollTimer = setTimeout(() => this.poll(), delay);
    });
  }

  on(event, handler) {
    if (!this.handlers.has(event)) {
      this.handlers.set(event, []);
    }
    this.handlers.get(event).push(handler);
  }

  trigger(event, args) {
    for (const handler of this.handlers.get(event) || []) {
      handler(args);
    }
  }

  // Sends actions one at a time, in order (polls go on their own: see poll). Returns a promise of whether this
  // one succeeded, settled once it's done (after its callback, if it has one),
  // since a failed request doesn't call its callback.
  emit(...args) {
    return new Promise((resolve) => {
      const processQueue = () => {
        if (this.jobs.length > 0) {
          const [args, done] = this.jobs[0];
          this.actuallyEmit(...args)
            .then(done)
            .finally(this.jobs.shift.bind(this.jobs))
            .then(processQueue);
        }
      };
      this.jobs.push([args, resolve]);
      if (this.jobs.length === 1) {
        processQueue();
      }
    });
  }

  // stale: for a poll, whether its answer is too old to apply.
  actuallyEmit(event, params = {}, callback = null, stale = null) {
    if (callback == null && typeof params === "function") {
      callback = params;
      params = {};
    }
    return post(`${window.basePath}/api/${event}`, params)
      .then(({ action, updates }) => {
        this.trigger("connect");
        if (stale && stale()) {
          // Except that the server signed them out: it says so only once.
          for (const [event, payload] of updates) {
            if (event === "state" && payload.sign_in_expired) {
              this.trigger(event, {
                current_user: payload.current_user,
                sign_in_expired: payload.sign_in_expired,
              });
            }
          }
          return true;
        }
        // Only an answer that changes something: one that only reads (a
        // ticket's page loading it, the magic word) can't make a poll stale.
        if (!stale && updates.length > 0) {
          this.actionsAnswered++;
        }
        for (const [event, payload] of updates) {
          this.trigger(event, payload);
        }
        if (callback != null) {
          callback(action);
        }
        return true;
      })
      .catch((e) => {
        console.error(e);
        this.trigger("disconnect");
        return false;
      });
  }
}

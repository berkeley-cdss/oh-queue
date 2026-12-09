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

// How many polls in a row may be dropped for an action answered while each
// was out (see Socket.poll): then one is applied anyway, so someone who
// keeps clicking still gets what the polls bring, and another sent at once.
const MAX_POLLS_DROPPED = 3;

export class Socket {
  // needsPromptUpdates: whether the page must keep polling every POLL_MS
  // while hidden, because an update could notify its person.
  constructor({ needsPromptUpdates = () => true } = {}) {
    this.handlers = new Map();
    this.jobs = [];
    // The poll out now may have read the state before an action it hasn't
    // seen was saved: its answer is dropped and it's sent again (see poll).
    this.pollStale = false;
    this.pollsDropped = 0;
    // How many polls' answers have been applied: a request answered after
    // one was applied since it was sent may be older than what the page shows.
    this.pollsApplied = 0;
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
  // which may take up to the timeout. So the two can pass each other, and
  // what's shown last must not be older than what was shown before it:
  // - A request answered while a poll is out: the poll may have read the
  //   state before the request changed it, so its answer is dropped and it's
  //   sent again at once.
  // - A request answered after a poll was applied: the poll may have read
  //   the state after the request did, and since, so the request is
  //   superseded: its updates are given to their handlers as such (see
  //   trigger), its callback is told, and a poll is sent at once.
  //
  // Until a poll has been applied, polls go in the line too, first: a page's
  // first requests then reach the server after its first poll, which is what
  // tells someone their sign-in expired (and signs them out, so only once).
  poll() {
    if (this.polling) {
      return;
    }
    clearTimeout(this.pollTimer);
    this.polling = true;
    this.pollStale = false;
    this.lastPollAt = Date.now();
    const send =
      this.pollsApplied === 0
        ? (...args) => this.emit(...args)
        : (...args) => this.actuallyEmit(...args);
    send("connect", { url: window.location.href }, null, true).then(
      (applied) => {
        this.polling = false;
        if (applied === "dropped" || applied === "stale") {
          this.poll();
          return;
        }
        const delay =
          document.hidden && !this.needsPromptUpdates()
            ? HIDDEN_POLL_MS
            : POLL_MS;
        this.pollTimer = setTimeout(() => this.poll(), delay);
      },
    );
  }

  on(event, handler) {
    if (!this.handlers.has(event)) {
      this.handlers.set(event, []);
    }
    this.handlers.get(event).push(handler);
  }

  // Handlers get the payload, and { superseded } (see poll): what it says
  // may be older than what the page shows.
  trigger(event, args, { superseded = false } = {}) {
    for (const handler of this.handlers.get(event) || []) {
      handler(args, { superseded });
    }
  }

  // Sends actions one at a time, in order (polls go on their own: see poll).
  // Returns a promise of whether this one succeeded, settled once it's done
  // (after its callback, if it has one), since a failed request doesn't call
  // its callback. The callback gets the answer, and { superseded }: whether a
  // poll was applied since the request was sent, so that what it read may be
  // older than what the page shows.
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

  // Resolves to whether the request succeeded; for a poll whose answer was
  // dropped, "dropped", and for one applied though stale, "stale".
  actuallyEmit(event, params = {}, callback = null, isPoll = false) {
    if (callback == null && typeof params === "function") {
      callback = params;
      params = {};
    }
    const pollsAppliedBefore = this.pollsApplied;
    return post(`${window.basePath}/api/${event}`, params)
      .then(({ action, updates }) => {
        this.trigger("connect");
        let stale = false;
        if (isPoll) {
          if (this.pollStale && this.pollsDropped < MAX_POLLS_DROPPED) {
            this.pollsDropped++;
            return "dropped";
          }
          stale = this.pollStale;
          this.pollsDropped = 0;
          this.pollsApplied++;
        }
        const superseded = !isPoll && this.pollsApplied !== pollsAppliedBefore;
        for (const [event, payload] of updates) {
          this.trigger(event, payload, { superseded });
        }
        // Any request, not only one with updates: one can change something
        // and send none, and a read costs only a poll sooner.
        if (!isPoll) {
          if (this.polling) {
            this.pollStale = true;
          } else if (superseded) {
            this.poll();
          }
        }
        if (callback != null) {
          callback(action, { superseded });
        }
        return stale ? "stale" : true;
      })
      .catch((e) => {
        console.error(e);
        this.trigger("disconnect");
        return false;
      });
  }
}

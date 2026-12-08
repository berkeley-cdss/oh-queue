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
      return fetch(window.location.href, { cache: "no-cache" }).then((page) => {
        if (!page.ok) {
          window.location.reload();
        }
        throw new Error(`${endpoint} answered ${resp.status}`);
      });
    }
    return resp.json();
  });
}

// How often the page asks for the queue's state. The end to end tests set
// window.ohQueuePollMs before the page loads (tests/e2e/conftest.py), so
// they wait a second for each poll rather than ten.
export const POLL_MS = window.ohQueuePollMs || 10000;

export class Socket {
  constructor() {
    setInterval(
      () => this.emit("connect", { url: window.location.href }),
      POLL_MS,
    );
    this.handlers = new Map();
    this.jobs = [];
    this.emit("connect", { url: window.location.href });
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

  // Sends requests one at a time, in order. Returns a promise of whether this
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

  actuallyEmit(event, params = {}, callback = null) {
    if (callback == null && typeof params === "function") {
      callback = params;
      params = {};
    }
    return post(`${window.basePath}/api/${event}`, params)
      .then(({ action, updates }) => {
        this.trigger("connect");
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

import Swal from "sweetalert2/dist/sweetalert2.esm.js";
import { app } from "./app_instance";
import { isStaff } from "./state";

// Shown notifications, by tag, so they can be closed.
const notifications = new Map();

export function requestNotificationPermission() {
  if ("Notification" in window && Notification.permission === "default") {
    Notification.requestPermission().catch(() => {});
  }
}

// Shows a notification, first asking for permission if the person hasn't been
// asked yet, as Push.js did. A tag replaces any earlier notification with the
// same tag, and lets cancelNotification close it.
export function notifyUser(title, body, tag) {
  if (!("Notification" in window) || Notification.permission === "denied") {
    return;
  }
  if (Notification.permission === "default") {
    Notification.requestPermission()
      .then((permission) => {
        if (permission === "granted") {
          showNotification(title, body, tag);
        }
      })
      .catch(() => {});
    return;
  }
  showNotification(title, body, tag);
}

function showNotification(title, body, tag) {
  const options = {
    body,
    icon: window.location.origin + "/static/img/logo-tiny.png",
  };
  if (tag != null) {
    options.tag = tag;
  }
  try {
    const notification = new Notification(title, options);
    notification.onclick = () => {
      window.focus();
      notification.close();
    };
    if (tag != null) {
      notification.onclose = () => {
        if (notifications.get(tag) === notification) {
          notifications.delete(tag);
        }
      };
      notifications.set(tag, notification);
    }
  } catch {
    // Some browsers, such as Chrome on Android, only show notifications from a service worker.
  }
}

// Plays audio file when new ticket is created on instructor device
export function playNewTicketSound() {
  const newTicketSound = new Audio("/static/img/ding.mp3");
  newTicketSound.currentTime = 0;
  newTicketSound.play().catch(() => {});
}

export function cancelNotification(tag) {
  const notification = notifications.get(tag);
  if (notification) {
    notification.close();
    notifications.delete(tag);
  }
}

// Signs in, then comes back to this page.
export function loginPath() {
  const here = window.location.pathname + window.location.search;
  return "/login/?next=" + encodeURIComponent(here);
}

export function isPartyRoot(state) {
  return (
    state.config.party_enabled &&
    (!JSON.parse(state.config.is_queue_open) || !isStaff(state))
  );
}

// The first of these links that is an http or https link. Links are only
// opened through this, so a saved link with any other scheme, such as a
// javascript: link, is never opened.
export function firstWebLink(...links) {
  return links.find((link) => link && /^https?:\/\//i.test(link));
}

// Opens a link in a new tab that can't reach back to the queue's tab, as
// links typed by students and TAs lead to pages the queue doesn't control.
export function openLink(link) {
  window.open(link, "_blank", "noopener,noreferrer");
}

// A magic word field's attributes, so that browsers and password managers
// don't offer to save or fill it, and phones don't capitalize or correct it:
// the server matches the word exactly.
export const MAGIC_WORD_ATTRIBUTES = {
  "aria-label": "Magic word",
  autocomplete: "off",
  autocapitalize: "off",
  autocorrect: "off",
  spellcheck: "false",
  "data-1p-ignore": "",
  "data-lpignore": "true",
  "data-bwignore": "",
  "data-form-type": "other",
};

// Joins a group, first asking for the magic word if the course has one: the
// queue needs it to join a group, as to make a ticket or a group.
export function joinGroup(state, groupID) {
  const join = (magicWord) =>
    app.makeRequest("join_group", { id: groupID, magic_word: magicWord }, true);
  const mode = state.config?.queue_magic_word_mode;
  // Staff join groups to help, without the magic word.
  if (!mode || mode === "none" || isStaff(state)) {
    join(undefined);
    return;
  }
  Swal.fire({
    titleText: "Magic word",
    // Text, not password: the word is shown to the whole room, and browsers
    // offer to save a password field's value as the student's login.
    input: "text",
    inputAttributes: MAGIC_WORD_ATTRIBUTES,
    showCancelButton: true,
    confirmButtonText: "Join",
    inputValidator: (value) => (value ? null : "Type the magic word."),
  }).then((result) => {
    if (result.isConfirmed) {
      join(result.value);
    }
  });
}

// The call link as the server saves it (process_call_link in
// oh_queue/views.py), to tell whether an edit changes it: a breakout room
// that's a number becomes "Breakout Room N", and a link without http:// or
// https:// gets https://.
export function savedCallLink(link, linkKnown) {
  link = link.trim();
  if (!link) {
    return link;
  }
  if (linkKnown) {
    return /^\d+$/.test(link) ? `Breakout Room ${link}` : link;
  }
  return /^https?:\/\//i.test(link) ? link : `https://${link}`;
}

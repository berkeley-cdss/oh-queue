import moment from "moment";
import React from "react";
import { SendFill } from "react-bootstrap-icons";
import { app } from "../app_instance";
import { notifyUser } from "../common";
import { MAX_TEXT_LENGTH } from "../limits";
import { CharacterCount } from "./character_count";

// canChat: whether the person may see and send its messages: a group's chat is
// only for its members and staff, and others are sent none of its messages.
// closed: a resolved or deleted ticket's chat, whose history is shown with no
// way to add to it, as the server refuses new messages.
export function ChatBox({
  canChat = true,
  closed = false,
  currentUser,
  id,
  mode,
  messages,
}) {
  const [typed, setTyped] = React.useState("");
  const historyRef = React.useRef();

  const handleChange = (e) => {
    setTyped(e.target.value);
  };

  const postMessage = () => {
    if (!typed.trim()) {
      return;
    }
    const sent = typed;
    app.makeRequest(
      "send_chat_message",
      { content: sent, mode, id },
      (response) => {
        // Kept if refused, so it isn't lost, or if more was typed meanwhile.
        if (!response?.messages) {
          setTyped((current) => (current === sent ? "" : current));
        }
      },
    );
  };

  const scrollDown = () => {
    historyRef.current.scrollTop = historyRef.current.scrollHeight;
  };

  React.useEffect(scrollDown, [messages]);

  function formatTooltip(message, omitUsername = false) {
    if (!message.created) return message.user.name;
    let time = moment.utc(message.created).local().format("ddd hh:mmA");
    if (omitUsername) return time;
    return `${message.user.name} | ${time}`;
  }

  // The messages each chat shown here had when last seen, by id, so that only
  // messages that arrive while it's open notify: not those already there when
  // it's first shown, as when the page opens. By id rather than by position:
  // a message sent first can be saved last, and so arrive in the middle of the
  // list. A ticket's page switches from its group's chat to the ticket's own
  // (often empty) once the group is gone, and may switch back; each chat keeps
  // its own, so messages sent to one while the other was shown still notify
  // when it returns.
  const chat = `${mode}-${id}`;
  const seen = React.useRef(null);
  if (seen.current === null) {
    seen.current = new Map([[chat, new Set(messages.map((m) => m.id))]]);
  }
  const currentUserID = currentUser.id;
  React.useEffect(() => {
    const before = seen.current.get(chat);
    seen.current.set(chat, new Set(messages.map((m) => m.id)));
    if (before === undefined || document.hasFocus()) {
      return;
    }
    // Others' new messages: one's own may have arrived with them.
    const fromOthers = messages.filter(
      (message) => !before.has(message.id) && message.user.id !== currentUserID,
    );
    if (fromOthers.length === 0) {
      return;
    }
    const last = fromOthers[fromOthers.length - 1];
    if (fromOthers.length === 1) {
      notifyUser(
        "New Chat Message from " + last.user.shortName,
        last.body,
        null,
      );
    } else {
      notifyUser(
        `${fromOthers.length} New Chat Messages`,
        `${last.user.shortName}: ${last.body}`,
        null,
      );
    }
  }, [chat, messages, currentUserID]);

  // Who sent each message and when: shown on hover, and read before it by screen readers.
  const bubble = (message, { mine, showIcon }) => {
    const { user, body } = message;
    const sender = mine ? "You" : user.name;
    return (
      <div key={message.id} className={mine ? "my-chat-bubble" : "chat-bubble"}>
        {!mine && (
          <div
            className={showIcon ? "chat-icon" : "chat-icon none"}
            aria-hidden="true"
          >
            {user.shortName[0]}
          </div>
        )}
        <div className="chat-text" title={formatTooltip(message, mine)}>
          <span className="visually-hidden">
            {message.created
              ? `${sender}, ${formatTooltip(message, true)}: `
              : `${sender}: `}
          </span>
          {body}
        </div>
      </div>
    );
  };

  const body = messages.map((message, i) =>
    bubble(message, {
      mine: message.user.id === currentUser.id,
      showIcon: !(
        messages[i + 1] && message.user.id === messages[i + 1].user.id
      ),
    }),
  );

  return (
    <section className="card chat-box" aria-labelledby={`chat-${mode}-${id}`}>
      <h2 className="card-header h6" id={`chat-${mode}-${id}`}>
        {closed
          ? "Chat"
          : currentUser.isStaff
            ? "Chat (students: 200 message limit)"
            : "Chat (200 message limit)"}
      </h2>
      <div className="card-body">
        <div className="chat-history" ref={historyRef} role="log">
          {body}
        </div>
        {!closed && (
          <>
            <form
              className="input-group chat-input"
              onSubmit={(e) => {
                e.preventDefault();
                postMessage();
              }}
            >
              <input
                type="text"
                className="form-control"
                aria-label="Message"
                placeholder={
                  canChat ? "Type a message..." : "Join the group to chat"
                }
                disabled={!canChat}
                maxLength={MAX_TEXT_LENGTH}
                aria-describedby={`chat-${mode}-${id}-count`}
                onChange={handleChange}
                value={typed}
              />
              <button
                className="btn btn-outline-secondary"
                type="submit"
                aria-label="Send"
                disabled={!canChat}
              >
                <SendFill aria-hidden="true" />
              </button>
            </form>
            <CharacterCount
              id={`chat-${mode}-${id}-count`}
              length={typed.length}
              max={MAX_TEXT_LENGTH}
            />
          </>
        )}
      </div>
    </section>
  );
}

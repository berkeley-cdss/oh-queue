import Alert from "react-bootstrap/Alert";
import { useLocation } from "react-router-dom";
import { app } from "../app_instance";
import { isForPage } from "../state";

// The messages for the page that's open.
export let Messages = ({ messages }) => {
  const { pathname } = useLocation();
  return (
    <div className="messages">
      {messages
        .filter((message) => isForPage(message, pathname))
        .map((message) => (
          <Message key={message.id} message={message} />
        ))}
    </div>
  );
};

export let Message = ({ message }) => {
  let { id, text, category, visible } = message;
  if (!visible) {
    return null;
  }
  return (
    <Alert
      variant={category}
      dismissible
      closeLabel="Dismiss"
      onClose={() => app.clearMessage(id)}
    >
      {text}
    </Alert>
  );
};

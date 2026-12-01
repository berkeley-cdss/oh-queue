import moment from "moment";
import React from "react";
import Alert from "react-bootstrap/Alert";
import Button from "react-bootstrap/Button";
import Form from "react-bootstrap/Form";
import InputGroup from "react-bootstrap/InputGroup";
import Table from "react-bootstrap/Table";
import { app } from "../app_instance";

function formatTime(seconds) {
  return seconds == null
    ? "Never"
    : moment.unix(seconds).format("MMM D, YYYY h:mm a");
}

// Course admins' keys for this course's API (/api/sudo/<name>), as in
// sections; see docs/api.md.
export function AdminApiKeysManager() {
  const [keys, setKeys] = React.useState(null);
  const [name, setName] = React.useState("");
  // Shown once, right after it's made: the server keeps only a hash.
  const [newKey, setNewKey] = React.useState(null);

  const showKeys = (response) => {
    if (response && response.keys) {
      setKeys(response.keys);
    }
  };
  const showNewKey = (response) => {
    showKeys(response);
    if (response && response.key) {
      setNewKey({ name: response.name, key: response.key });
      setName("");
    }
  };

  React.useEffect(() => {
    app.makeRequest("list_api_keys", showKeys);
  }, []);

  const create = (event) => {
    event.preventDefault();
    setNewKey(null);
    app.makeRequest("create_api_key", { name }, showNewKey);
  };

  return (
    <div>
      <p>
        An API key lets a script get this course&rsquo;s tickets, locations
        and assignments from the queue. It works only in this course, only
        while you&rsquo;re an instructor or Lead TA here in bCourses, and only
        if you&rsquo;ve signed in to the queue in the last week. Every request
        is logged with the key that made it. Treat a key like a password; if
        one leaks, revoke it.
      </p>
      <p>
        Send it as <code>Authorization: Bearer &lt;key&gt;</code> to{" "}
        <code>
          {window.location.origin}
          {window.basePath}/api/sudo/&lt;name&gt;
        </code>
        , where the name is <code>get_tickets</code>,{" "}
        <code>get_locations</code> or <code>get_assignments</code>.
      </p>

      {newKey != null && (
        <Alert variant="success" onClose={() => setNewKey(null)} dismissible>
          <p>
            Your new key for &ldquo;{newKey.name}&rdquo;. Copy it now: it
            won&rsquo;t be shown again.
          </p>
          <InputGroup>
            <Form.Control
              readOnly
              value={newKey.key}
              aria-label="New API key"
              className="font-monospace"
            />
            <Button
              variant="outline-secondary"
              onClick={() => navigator.clipboard.writeText(newKey.key)}
            >
              Copy
            </Button>
          </InputGroup>
        </Alert>
      )}

      <Form onSubmit={create} className="mb-3">
        <Form.Label htmlFor="api-key-name">New key</Form.Label>
        <InputGroup>
          <Form.Control
            id="api-key-name"
            placeholder="What it's for, e.g. weekly ticket stats"
            value={name}
            maxLength={255}
            onChange={(e) => setName(e.target.value)}
          />
          <Button type="submit" disabled={!name.trim()}>
            Create key
          </Button>
        </InputGroup>
      </Form>

      {keys == null ? null : keys.length === 0 ? (
        <p>No one has an API key for this course.</p>
      ) : (
        <Table striped responsive>
          <thead>
            <tr>
              <th>Name</th>
              <th>Key</th>
              <th>Owner</th>
              <th>Created</th>
              <th>Last used</th>
              <th>
                <span className="visually-hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {keys.map((key) => (
              <tr key={key.id}>
                <td>{key.name}</td>
                <td className="font-monospace">…{key.hint}</td>
                <td>
                  {key.isMine
                    ? "You"
                    : `${key.owner.name} (${key.owner.email})`}
                </td>
                <td>{formatTime(key.createdAt)}</td>
                <td>{formatTime(key.lastUsedAt)}</td>
                <td className="text-nowrap">
                  {key.isMine && (
                    <>
                      <Button
                        size="sm"
                        variant="outline-secondary"
                        aria-label={`Rotate ${key.name}`}
                        onClick={() => {
                          setNewKey(null);
                          app.makeRequest(
                            "rotate_api_key",
                            { key_id: key.id },
                            showNewKey,
                          );
                        }}
                      >
                        Rotate
                      </Button>{" "}
                    </>
                  )}
                  <Button
                    size="sm"
                    variant="outline-danger"
                    aria-label={`Revoke ${key.name}`}
                    onClick={() => {
                      if (
                        window.confirm(
                          `Revoke "${key.name}"? Scripts using it will stop working.`,
                        )
                      ) {
                        app.makeRequest(
                          "revoke_api_key",
                          { key_id: key.id },
                          showKeys,
                        );
                      }
                    }}
                  >
                    Revoke
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </div>
  );
}

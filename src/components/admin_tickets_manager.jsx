import React from "react";
import { AdminMagicWordForm } from "./admin_magic_word_form";
import { ConfigLinkedText } from "./config_linked_text";
import { ConfigLinkedToggle } from "./config_linked_toggle";
import { MAX_DESCRIPTION_LENGTH } from "../limits";

export function AdminTicketsManager({ state: { config } }) {
  return (
    <React.Fragment>
      <div className="table-responsive">
        <table className="table table-hover">
          <thead>
            <tr>
              <th>Option</th>
              <th className="col-md-3">Value</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Should the description field be required for new tickets?</td>
              <td className="col-md-1">
                <ConfigLinkedToggle
                  config={config}
                  configKey="description_required"
                  label="Description required"
                  offText="No"
                  onText="Yes"
                />
              </td>
            </tr>
            <tr>
              <td>Should staff members be able to shuffle the queue?</td>
              <td className="col-md-1">
                <ConfigLinkedToggle
                  config={config}
                  configKey="enable_shuffle"
                  label="Staff can shuffle the queue"
                  offText="No"
                  onText="Yes"
                />
              </td>
            </tr>
            <tr>
              <td>
                <p>
                  What type of magic word should the queue require to submit new
                  tickets?
                </p>
                <ul>
                  <li>Text = staff will provide a hard-coded magic word</li>
                  <li>
                    Time-based Numeric = the magic word will be a 4-digit number
                    that changes every minute. This number is displayed under
                    "Estimated Wait Time" on the homepage (staff view only).
                  </li>
                </ul>
              </td>
              <td className="col-md-3">
                <AdminMagicWordForm config={config} />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <ConfigLinkedText
        title="Description Template"
        description={
          "Text that starts out in the description box when a student asks for help, " +
          'for them to fill in: for example, headings like "Points of confusion:" ' +
          'and "Things I\'ve tried:".'
        }
        placeholder={"Points of confusion:\n\n Things I've tried:"}
        config={config}
        configKey="default_description"
        lines={10}
        maxLength={MAX_DESCRIPTION_LENGTH}
        optional
      />
    </React.Fragment>
  );
}

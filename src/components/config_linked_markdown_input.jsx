import React from "react";
import { Markdown } from "./markdown";
import { ConfigLinked } from "./config_linked_form";
import { CharacterCount } from "./character_count";
import { MAX_DESCRIPTION_LENGTH } from "../limits";

export function ConfigLinkedMarkdownInput({
  title,
  description,
  placeholder,
  config,
  configKey,
}) {
  const id = React.useId();
  return (
    <ConfigLinked
      configKey={configKey}
      config={config}
      render={({ onSubmit, onChange, value, submitButton }) => (
        <form onSubmit={onSubmit}>
          <div className="mb-3">
            <label className="form-label fw-bold" htmlFor={id}>
              {title} (supports Markdown)
            </label>
            {description && (
              <p id={`${id}-description`} className="form-text mt-0">
                {description}
              </p>
            )}
            <textarea
              id={id}
              className="form-control"
              name="ticket-input"
              placeholder={placeholder}
              value={value}
              onChange={onChange}
              maxLength={MAX_DESCRIPTION_LENGTH}
              aria-describedby={
                description ? `${id}-description ${id}-count` : `${id}-count`
              }
            />
            <CharacterCount
              id={`${id}-count`}
              length={(value || "").length}
              max={MAX_DESCRIPTION_LENGTH}
            />
          </div>
          <p className="form-label fw-bold">{title} Preview:</p>
          <div className="alert alert-info markdown-preview">
            <Markdown>{value}</Markdown>
          </div>
          <div className="mb-3">{submitButton}</div>
        </form>
      )}
    />
  );
}

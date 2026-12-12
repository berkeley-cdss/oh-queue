import React from "react";
import { ConfigLinked } from "./config_linked_form";
import { CharacterCount } from "./character_count";

export function ConfigLinkedText({
  config,
  configKey,
  lines = 1,
  placeholder,
  title,
  description,
  label,
  optional,
  maxLength,
}) {
  const id = React.useId();
  const Input = lines > 1 ? "textarea" : "input";
  return (
    <ConfigLinked
      configKey={configKey}
      config={config}
      render={({ onSubmit, onChange, value, submitButton }) => (
        <form onSubmit={onSubmit}>
          <div className="mb-3">
            {title && (
              <label className="form-label fw-bold" htmlFor={id}>
                {title}
              </label>
            )}
            {description && (
              <p id={`${id}-description`} className="form-text mt-0">
                {description}
              </p>
            )}
            <Input
              id={id}
              type="text"
              className="form-control"
              aria-label={title ? undefined : label}
              required={optional ? undefined : "required"}
              value={value}
              onChange={onChange}
              placeholder={placeholder}
              rows={lines}
              maxLength={maxLength}
              aria-describedby={
                [description && `${id}-description`, maxLength && `${id}-count`]
                  .filter(Boolean)
                  .join(" ") || undefined
              }
            />
            {maxLength && (
              <CharacterCount
                id={`${id}-count`}
                length={(value || "").length}
                max={maxLength}
              />
            )}
          </div>
          {submitButton}
        </form>
      )}
    />
  );
}

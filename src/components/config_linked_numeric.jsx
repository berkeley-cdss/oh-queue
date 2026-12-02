import { ConfigLinked } from "./config_linked_form";

// label names the field, for screen readers.
// min and max bound what the browser lets staff save.
export function ConfigLinkedNumeric({ config, configKey, label, min, max }) {
  return (
    <ConfigLinked
      configKey={configKey}
      config={config}
      render={({ onSubmit, onChange, value, submitButton }) => (
        <form onSubmit={onSubmit}>
          <div className="mb-3">
            <input
              type="number"
              className="form-control"
              aria-label={label}
              required="required"
              min={min}
              max={max}
              step="1"
              value={value}
              onChange={onChange}
            />
          </div>
          {submitButton}
        </form>
      )}
    />
  );
}

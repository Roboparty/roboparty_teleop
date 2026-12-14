import React from "react";
import { Icon } from "../../shared/components/Icon";

/* Rows of the grouped `.ios-group` forms used by the precheck and review cards. */

export function TextRow({
  id,
  label,
  value,
  placeholder,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}): React.ReactElement {
  return (
    <div className="ios-row">
      <label className="ios-row__k" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        className="ios-input"
        value={value}
        placeholder={placeholder}
        autoComplete="off"
        disabled={disabled}
        onChange={(ev) => onChange(ev.target.value)}
      />
    </div>
  );
}

export function NumberRow({
  id,
  label,
  unit,
  value,
  error,
  inputRef,
  disabled,
  hint,
  onChange,
}: {
  id: string;
  label: string;
  unit: string;
  value: string;
  error?: string;
  inputRef: React.RefObject<HTMLInputElement | null>;
  disabled: boolean;
  hint?: React.ReactNode;
  onChange: (value: string) => void;
}): React.ReactElement {
  return (
    <>
      <div className={`ios-row${error ? " is-invalid" : ""}`}>
        <label className="ios-row__k" htmlFor={id}>
          {label}
        </label>
        <span className="ios-num" onClick={() => inputRef.current?.focus()}>
          <input
            ref={inputRef}
            id={id}
            className="ios-input ios-input--num tnum"
            type="text"
            inputMode="numeric"
            value={value}
            placeholder="不限"
            aria-invalid={Boolean(error)}
            aria-describedby={error ? `${id}-err` : undefined}
            disabled={disabled}
            onChange={(ev) => onChange(ev.target.value)}
          />
          <span className="ios-num__unit">{unit}</span>
        </span>
        {hint}
      </div>
      {error && (
        <p className="ios-err" id={`${id}-err`}>
          <Icon name="error" className="ico--sm" />
          {error}
        </p>
      )}
    </>
  );
}

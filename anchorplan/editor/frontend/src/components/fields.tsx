// Form primitives used by PropertyPanel.
//
// All of these are stateless — value in, onChange out. The PropertyPanel
// owns the live values from the store and pushes patches back through
// updateObject() on every change.
//
// Visual style is deliberately minimal: native inputs styled to match
// Streamlit's default look without depending on its theme tokens.

import type { CSSProperties, ReactNode } from "react";
import { BRAND } from "../theme";

const labelStyle: CSSProperties = {
  display: "block",
  fontSize: 11,
  color: BRAND.grayMid,
  marginBottom: 2,
  marginTop: 8,
};

const inputBase: CSSProperties = {
  width: "100%",
  padding: "4px 6px",
  fontSize: 13,
  background: BRAND.surface,
  color: BRAND.white,
  border: `1px solid ${BRAND.border}`,
  borderRadius: 4,
  boxSizing: "border-box",
};

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <label style={labelStyle}>{label}</label>
      {children}
    </div>
  );
}

export function NumberField({
  label,
  value,
  onChange,
  step = "any",
  min,
  units,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  step?: number | string;
  min?: number;
  units?: string;
}) {
  return (
    <Field label={label + (units ? ` (${units})` : "")}>
      <input
        type="number"
        step={step}
        min={min}
        value={Number.isFinite(value) ? value : ""}
        onChange={(e) => {
          const v = parseFloat(e.target.value);
          if (Number.isFinite(v)) onChange(v);
        }}
        style={inputBase}
      />
    </Field>
  );
}

export function TextField({
  label,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  return (
    <Field label={label}>
      <input
        type="text"
        value={value ?? ""}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        style={inputBase}
      />
    </Field>
  );
}

export function Checkbox({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 6 }}>
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        style={{ accentColor: BRAND.gold }}
      />
      <span style={{ fontSize: 13, color: BRAND.white }}>{label}</span>
    </div>
  );
}

export function SelectField<T extends string | null>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  // Encode null as the literal "__null__" because <select> can only hold
  // string values; decode on change.
  const NULL_TOKEN = "__null__";
  return (
    <Field label={label}>
      <select
        value={value === null ? NULL_TOKEN : (value as string)}
        onChange={(e) => {
          const raw = e.target.value;
          onChange((raw === NULL_TOKEN ? null : (raw as T)) as T);
        }}
        style={inputBase}
      >
        {options.map((o) => (
          <option
            key={o.value === null ? NULL_TOKEN : (o.value as string)}
            value={o.value === null ? NULL_TOKEN : (o.value as string)}
          >
            {o.label}
          </option>
        ))}
      </select>
    </Field>
  );
}

// Tri-state for fields like Wall.blocks_los where `null` means "inherit
// from material" — distinct from `false` (explicit no-block).
export function TristateField({
  label,
  value,
  onChange,
  inheritLabel = "Inherit",
}: {
  label: string;
  value: boolean | null;
  onChange: (v: boolean | null) => void;
  inheritLabel?: string;
}) {
  return (
    <SelectField<string>
      label={label}
      value={value === null ? "inherit" : value ? "true" : "false"}
      options={[
        { value: "inherit", label: inheritLabel },
        { value: "true", label: "Yes" },
        { value: "false", label: "No" },
      ]}
      onChange={(v) => {
        if (v === "inherit") onChange(null);
        else onChange(v === "true");
      }}
    />
  );
}

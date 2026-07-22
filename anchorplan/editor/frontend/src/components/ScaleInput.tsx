// HTML <input> overlaid on the Konva canvas after the user finishes a
// scale-line drag. Sits near the midpoint of the line so they see what
// they're measuring while typing.
//
// Renders only when there's a committed pending line. ESC cancels. Enter
// commits via store.commitScale(value).

import { useEffect, useRef, useState } from "react";
import { useEditorStore } from "../store";
import { BRAND } from "../theme";
import type { Units } from "../types";

interface Props {
  units: Units;
  stageOffsetLeft: number;
  stageOffsetTop: number;
}

export function ScaleInput({ units, stageOffsetLeft, stageOffsetTop }: Props) {
  const pending = useEditorStore((s) => s.pendingScaleLine);
  const commitScale = useEditorStore((s) => s.commitScale);
  const cancelScaleDraw = useEditorStore((s) => s.cancelScaleDraw);

  const [value, setValue] = useState<string>("");
  const inputRef = useRef<HTMLInputElement>(null);

  // Auto-focus the input when the pending line is committed (mouseup)
  useEffect(() => {
    if (pending?.committed) {
      setValue("");
      // Wait a tick for the input to mount
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [pending?.committed]);

  if (!pending?.committed) return null;

  const mx = (pending.start.x + pending.current.x) / 2;
  const my = (pending.start.y + pending.current.y) / 2;

  const handleSubmit = () => {
    const parsed = parseFloat(value);
    if (!Number.isFinite(parsed) || parsed <= 0) return;
    commitScale(parsed);
  };

  return (
    <div
      style={{
        position: "absolute",
        left: stageOffsetLeft + mx + 12,
        top: stageOffsetTop + my - 14,
        background: BRAND.charcoal,
        border: `1px solid ${BRAND.gold}`,
        borderRadius: 4,
        padding: 4,
        boxShadow: "0 6px 18px rgba(0,0,0,0.5)",
        zIndex: 10,
        display: "flex",
        gap: 4,
        alignItems: "center",
        fontSize: 13,
      }}
    >
      <input
        ref={inputRef}
        type="number"
        step="any"
        min={0}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            handleSubmit();
          } else if (e.key === "Escape") {
            cancelScaleDraw();
          }
        }}
        placeholder="distance"
        style={{
          width: 70,
          padding: 2,
          fontSize: 13,
          background: BRAND.surface,
          color: BRAND.white,
          border: `1px solid ${BRAND.border}`,
          borderRadius: 3,
        }}
      />
      <span style={{ color: BRAND.grayMid }}>{units}</span>
      <button
        onClick={handleSubmit}
        style={{
          padding: "2px 8px",
          background: BRAND.gold,
          color: BRAND.black,
          border: "none",
          borderRadius: 3,
          cursor: "pointer",
          fontSize: 12,
          fontWeight: 700,
        }}
      >
        Set
      </button>
      <button
        onClick={cancelScaleDraw}
        title="Cancel (Esc)"
        style={{
          padding: "2px 6px",
          background: "transparent",
          color: BRAND.grayMid,
          border: "none",
          cursor: "pointer",
          fontSize: 14,
        }}
      >
        ×
      </button>
    </div>
  );
}

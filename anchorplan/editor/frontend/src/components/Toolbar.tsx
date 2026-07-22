// Left-rail toolbar.
//
// Tools are grouped into sections (Workspace / Geometry / Mount) so the
// list doesn't read as a wall of buttons. Adding a tool in a future phase
// is one entry in the relevant `SECTIONS` array.

import type { CSSProperties } from "react";
import { useEditorStore, type Tool } from "../store";
import { BRAND, overline } from "../theme";

interface ToolDef {
  id: Tool;
  label: string;
  shortcut?: string;
  hint: string;
}

interface Section {
  title: string;
  tools: ToolDef[];
}

// Annotation-only toolset for the training workbench: correcting wall /
// obstacle detections needs nothing else, and the full rail reads as
// clutter there.
const SIMPLE_SECTIONS: Section[] = [
  {
    title: "Annotate",
    tools: [
      { id: "select", label: "Select", shortcut: "V", hint: "Select and inspect existing objects" },
      { id: "wall", label: "Wall", shortcut: "W", hint: "Click twice to draw a wall segment" },
      { id: "obstacle", label: "Obstacle", shortcut: "O", hint: "Click two opposite corners to box a machine / rack" },
    ],
  },
];

const SECTIONS: Section[] = [
  {
    title: "Workspace",
    tools: [
      { id: "select", label: "Select", shortcut: "V", hint: "Select and inspect existing objects" },
      { id: "set_scale", label: "Set Scale", shortcut: "S", hint: "Drag a line across a known distance to calibrate" },
    ],
  },
  {
    title: "Geometry",
    tools: [
      { id: "wall", label: "Wall", shortcut: "W", hint: "Click twice to draw a wall segment" },
      { id: "tracking_zone", label: "Tracking Zone", shortcut: "T", hint: "Click points around the trackable area; double-click to close" },
      { id: "obstacle", label: "Obstacle", shortcut: "O", hint: "Click points around an obstacle; double-click to close" },
      { id: "rack", label: "Rack", hint: "Click points around a rack; double-click to close" },
      { id: "ceiling_zone", label: "Ceiling Zone", hint: "Region where ceiling-mount anchors may be placed" },
      { id: "no_mount_zone", label: "No-Mount Zone", hint: "Region where anchors must NOT be placed" },
    ],
  },
  {
    title: "Mount Points",
    tools: [
      { id: "column", label: "Column", shortcut: "C", hint: "Click to drop a mountable column" },
      { id: "manual_candidate", label: "Manual Mount Point", shortcut: "M", hint: "Click to drop a user-specified anchor candidate" },
      { id: "reference_point", label: "Reference Point", shortcut: "R", hint: "Click to set the origin used for placement offsets" },
    ],
  },
];

const baseButton: CSSProperties = {
  display: "block",
  width: "100%",
  padding: "6px 10px",
  textAlign: "left",
  fontSize: 13,
  background: "transparent",
  border: "none",
  borderLeft: "2px solid transparent",
  borderRadius: 0,
  cursor: "pointer",
  color: BRAND.grayMid,
};

const activeButton: CSSProperties = {
  ...baseButton,
  background: BRAND.charcoal,
  borderLeft: `2px solid ${BRAND.gold}`,
  color: BRAND.gold,
  fontWeight: 600,
};

const container: CSSProperties = {
  width: 170,
  padding: 8,
  borderRight: `1px solid ${BRAND.border}`,
  background: BRAND.black,
  display: "flex",
  flexDirection: "column",
  gap: 2,
};

const sectionHeader: CSSProperties = {
  ...overline,
  margin: "10px 4px 3px",
};

const shortcutBadge: CSSProperties = {
  float: "right",
  fontSize: 10,
  color: BRAND.grayDim,
  background: BRAND.surface,
  border: `1px solid ${BRAND.border}`,
  padding: "0px 5px",
  borderRadius: 3,
};

export function Toolbar({ simple = false }: { simple?: boolean }) {
  const activeTool = useEditorStore((s) => s.activeTool);
  const setActiveTool = useEditorStore((s) => s.setActiveTool);
  const sections = simple ? SIMPLE_SECTIONS : SECTIONS;

  return (
    <div style={container}>
      {sections.map((section) => (
        <div key={section.title}>
          <div style={sectionHeader}>{section.title}</div>
          {section.tools.map((t) => (
            <button
              key={t.id}
              style={activeTool === t.id ? activeButton : baseButton}
              onClick={() => setActiveTool(t.id)}
              title={t.hint}
            >
              {t.label}
              {t.shortcut && <span style={shortcutBadge}>{t.shortcut}</span>}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

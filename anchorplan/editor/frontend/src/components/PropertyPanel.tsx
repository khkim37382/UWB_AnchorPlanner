// Right-side property panel.
//
// Shows the editable form for whatever is currently selected. One form per
// object type — Wall, TrackingZone, Obstacle, Rack, CeilingZone,
// NoMountZone, Column, ManualCandidate, ReferencePoint. Each form is small
// (one component per field is overkill) and only uses the primitives in
// `./fields.tsx`.
//
// MATERIAL_OPTIONS and OBJECT_TYPE_OPTIONS are hardcoded here. They match
// what `libraries/materials.yaml` ships with. Adding a material in the
// library means updating this list too — fine for v1 because the library
// is fixed; v1.5 plumbs the option list through Python.

import type { CSSProperties } from "react";
import { candidateIdFor, useEditorStore, type SelectableType } from "../store";
import { BRAND, FONT, overline } from "../theme";
import type {
  AntennaOrientation,
  Column,
  ManualCandidate,
  MountType,
  Obstacle,
  ObjectType,
  Rack,
  ReferencePoint,
  ReflectionRisk,
  TrackingZone,
  Wall,
} from "../types";
import {
  Checkbox,
  NumberField,
  SelectField,
  TextField,
  TristateField,
} from "./fields";

const PANEL_WIDTH = 260;

const MATERIAL_OPTIONS: { value: string | null; label: string }[] = [
  { value: null, label: "Inherit (site default)" },
  { value: "drywall", label: "Drywall" },
  { value: "wood", label: "Wood" },
  { value: "glass", label: "Glass" },
  { value: "concrete", label: "Concrete" },
  { value: "metal", label: "Metal" },
];

const OBJECT_TYPE_OPTIONS: { value: ObjectType; label: string }[] = [
  { value: "wall", label: "Wall" },
  { value: "machine", label: "Machine" },
  { value: "rack", label: "Rack" },
  { value: "column", label: "Column" },
  { value: "room", label: "Room" },
  { value: "obstacle", label: "Obstacle (generic)" },
  { value: "unknown", label: "Unknown" },
];

const REFLECTION_RISK_OPTIONS: { value: ReflectionRisk; label: string }[] = [
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
];

const MOUNT_TYPE_OPTIONS: { value: MountType; label: string }[] = [
  { value: "wall", label: "Wall" },
  { value: "ceiling", label: "Ceiling" },
  { value: "column", label: "Column" },
  { value: "rack", label: "Rack" },
  { value: "manual", label: "Manual" },
];

const ANTENNA_ORIENTATION_OPTIONS: {
  value: AntennaOrientation;
  label: string;
}[] = [
  { value: "wall_horizontal", label: "Wall (horizontal)" },
  { value: "ceiling_downward", label: "Ceiling (downward)" },
  { value: "pole_omni", label: "Pole (omni)" },
  { value: "manual", label: "Manual" },
];

const panelStyle: CSSProperties = {
  width: PANEL_WIDTH,
  padding: 12,
  borderLeft: `1px solid ${BRAND.border}`,
  background: BRAND.black,
  fontFamily: FONT.body,
  color: BRAND.white,
};

const headingStyle: CSSProperties = {
  ...overline,
  fontSize: 10,
  marginBottom: 6,
};

const objectIdStyle: CSSProperties = {
  fontFamily: FONT.display,
  fontSize: 14,
  fontWeight: 700,
  color: BRAND.white,
  marginBottom: 8,
};

const deleteButtonStyle: CSSProperties = {
  marginTop: 16,
  width: "100%",
  padding: "6px 8px",
  background: "transparent",
  border: `1px solid ${BRAND.danger}`,
  color: BRAND.danger,
  borderRadius: 4,
  cursor: "pointer",
  fontSize: 12,
  fontWeight: 600,
};

export function PropertyPanel() {
  const sel = useEditorStore((s) => s.selectedObject);
  const site = useEditorStore((s) => s.siteModel);
  const deleteObject = useEditorStore((s) => s.deleteObject);

  if (!sel || !site) {
    return (
      <div style={panelStyle}>
        <div style={headingStyle}>Properties</div>
        <div style={{ fontSize: 12, color: BRAND.grayDim, marginTop: 8 }}>
          Select an object on the canvas (with the Select tool) to edit its
          properties.
        </div>
      </div>
    );
  }

  let body;
  let displayLabel = `${sel.type}: ${sel.id}`;
  switch (sel.type) {
    case "wall": {
      const obj = site.walls.find((w) => w.id === sel.id);
      body = obj ? <WallForm wall={obj} /> : <Missing />;
      break;
    }
    case "tracking_zone": {
      const obj = site.tracking_zones.find((z) => z.id === sel.id);
      body = obj ? <TrackingZoneForm zone={obj} /> : <Missing />;
      break;
    }
    case "obstacle": {
      const obj = site.obstacles.find((o) => o.id === sel.id);
      body = obj ? <ObstacleForm obstacle={obj} /> : <Missing />;
      break;
    }
    case "rack": {
      const obj = site.racks.find((r) => r.id === sel.id);
      body = obj ? <RackForm rack={obj} /> : <Missing />;
      break;
    }
    case "ceiling_zone": {
      const obj = site.ceiling_zones.find((z) => z.id === sel.id);
      body = obj ? <CeilingZoneForm zone={obj} /> : <Missing />;
      break;
    }
    case "no_mount_zone": {
      const obj = site.no_mount_zones.find((z) => z.id === sel.id);
      body = obj ? <div style={{ fontSize: 12, color: BRAND.grayMid }}>No editable fields.</div> : <Missing />;
      break;
    }
    case "column": {
      const obj = site.columns.find((c) => c.id === sel.id);
      body = obj ? <ColumnForm column={obj} /> : <Missing />;
      break;
    }
    case "manual_candidate": {
      const obj = site.manual_candidates.find((m) => m.id === sel.id);
      body = obj ? <ManualCandidateForm candidate={obj} /> : <Missing />;
      break;
    }
    case "reference_point": {
      const obj = site.reference_point;
      body = obj ? <ReferencePointForm point={obj} /> : <Missing />;
      displayLabel = "reference_point";
      break;
    }
  }

  return (
    <div style={panelStyle}>
      <div style={headingStyle}>Properties</div>
      <div style={objectIdStyle}>{displayLabel}</div>
      {body}
      <button
        style={deleteButtonStyle}
        onClick={() => deleteObject(sel.type, sel.id)}
      >
        {sel.type === "reference_point" ? "Clear reference point" : "Delete"}
      </button>
    </div>
  );
}

function Missing() {
  return (
    <div style={{ fontSize: 12, color: BRAND.grayDim }}>
      Object not found — it may have been deleted.
    </div>
  );
}

// ----- per-type forms ---------------------------------------------------

function WallForm({ wall }: { wall: Wall }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <SelectField<string | null>
        label="Material"
        value={wall.material_id}
        options={MATERIAL_OPTIONS}
        onChange={(v) => update("wall", wall.id, { material_id: v })}
      />
      <NumberField
        label="Height"
        units="m"
        min={0.01}
        value={wall.height_m}
        onChange={(v) => update("wall", wall.id, { height_m: v })}
      />
      <TristateField
        label="Blocks LOS"
        value={wall.blocks_los}
        onChange={(v) => update("wall", wall.id, { blocks_los: v })}
        inheritLabel="Inherit from material"
      />
      <SelectField<ReflectionRisk>
        label="Reflection risk"
        value={wall.reflection_risk}
        options={REFLECTION_RISK_OPTIONS}
        onChange={(v) => update("wall", wall.id, { reflection_risk: v })}
      />
    </>
  );
}

function TrackingZoneForm({ zone }: { zone: TrackingZone }) {
  const update = useEditorStore((s) => s.updateObject);
  const allowed = new Set(zone.allowed_mount_types);
  return (
    <>
      <NumberField
        label="Default mount height"
        units="m"
        min={0.01}
        value={zone.mount_height_default_m}
        onChange={(v) =>
          update("tracking_zone", zone.id, { mount_height_default_m: v })
        }
      />
      <div style={{ fontSize: 11, color: BRAND.grayMid, marginTop: 8 }}>
        Allowed mount types
      </div>
      {MOUNT_TYPE_OPTIONS.map((opt) => (
        <Checkbox
          key={opt.value}
          label={opt.label}
          checked={allowed.has(opt.value)}
          onChange={(checked) => {
            const next = new Set(allowed);
            if (checked) next.add(opt.value);
            else next.delete(opt.value);
            update("tracking_zone", zone.id, {
              allowed_mount_types: Array.from(next),
            });
          }}
        />
      ))}
    </>
  );
}

function ObstacleForm({ obstacle }: { obstacle: Obstacle }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <SelectField<ObjectType>
        label="Object type"
        value={obstacle.object_type}
        options={OBJECT_TYPE_OPTIONS}
        onChange={(v) => update("obstacle", obstacle.id, { object_type: v })}
      />
      <SelectField<string | null>
        label="Material"
        value={obstacle.material_id}
        options={MATERIAL_OPTIONS}
        onChange={(v) => update("obstacle", obstacle.id, { material_id: v })}
      />
      <TristateField
        label="Blocks LOS"
        value={obstacle.blocks_los}
        onChange={(v) => update("obstacle", obstacle.id, { blocks_los: v })}
        inheritLabel="Inherit from material"
      />
      <SelectField<ReflectionRisk>
        label="Reflection risk"
        value={obstacle.reflection_risk}
        options={REFLECTION_RISK_OPTIONS}
        onChange={(v) =>
          update("obstacle", obstacle.id, { reflection_risk: v })
        }
      />
    </>
  );
}

function RackForm({ rack }: { rack: Rack }) {
  const update = useEditorStore((s) => s.updateObject);
  const addEndcap = useEditorStore((s) => s.addRackEndcap);
  const removeEndcap = useEditorStore((s) => s.removeRackEndcap);
  const moveEndcap = useEditorStore((s) => s.moveRackEndcap);

  // Centroid of the rack polygon — used as the placement target for a new
  // endcap. Users can drag it after to wherever they want it.
  const centroid = rack.polygon.reduce(
    (acc, p) => ({ x: acc.x + p.x / rack.polygon.length, y: acc.y + p.y / rack.polygon.length }),
    { x: 0, y: 0 }
  );

  return (
    <>
      <SelectField<string | null>
        label="Material"
        value={rack.material_id}
        options={MATERIAL_OPTIONS}
        onChange={(v) => update("rack", rack.id, { material_id: v })}
      />
      <div style={{ fontSize: 11, color: BRAND.grayMid, marginTop: 12 }}>
        Mountable endcaps ({rack.mountable_endcaps.length})
      </div>
      <div style={{ fontSize: 10, color: BRAND.grayDim, marginBottom: 4 }}>
        Drag the white handles on the canvas to reposition.
      </div>
      {rack.mountable_endcaps.map((p, i) => (
        <div
          key={i}
          style={{
            display: "flex",
            gap: 4,
            alignItems: "center",
            marginBottom: 4,
            fontSize: 12,
          }}
        >
          <span style={{ width: 16, color: BRAND.grayMid }}>#{i + 1}</span>
          <input
            type="number"
            step="any"
            value={p.x}
            onChange={(e) => {
              const v = parseFloat(e.target.value);
              if (Number.isFinite(v)) moveEndcap(rack.id, i, v, p.y);
            }}
            style={endcapInput}
          />
          <input
            type="number"
            step="any"
            value={p.y}
            onChange={(e) => {
              const v = parseFloat(e.target.value);
              if (Number.isFinite(v)) moveEndcap(rack.id, i, p.x, v);
            }}
            style={endcapInput}
          />
          <button
            onClick={() => removeEndcap(rack.id, i)}
            style={removeButtonStyle}
            title="Remove endcap"
          >
            ×
          </button>
        </div>
      ))}
      <button
        onClick={() => addEndcap(rack.id, centroid)}
        style={{
          marginTop: 6,
          padding: "4px 8px",
          fontSize: 12,
          fontWeight: 600,
          background: "transparent",
          border: `1px solid ${BRAND.gold}`,
          color: BRAND.gold,
          borderRadius: 4,
          cursor: "pointer",
          width: "100%",
        }}
      >
        + Add endcap
      </button>
    </>
  );
}

const endcapInput: CSSProperties = {
  flex: 1,
  minWidth: 0,
  padding: 2,
  fontSize: 12,
  background: BRAND.surface,
  color: BRAND.white,
  border: `1px solid ${BRAND.border}`,
  borderRadius: 3,
  boxSizing: "border-box",
};

const removeButtonStyle: CSSProperties = {
  padding: "0 6px",
  fontSize: 14,
  background: "transparent",
  border: "none",
  color: BRAND.grayMid,
  cursor: "pointer",
};

function CeilingZoneForm({ zone }: { zone: { id: string; grid_spacing_m: number; mount_height_m: number } }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <NumberField
        label="Grid spacing"
        units="m"
        min={0.1}
        value={zone.grid_spacing_m}
        onChange={(v) =>
          update("ceiling_zone", zone.id, { grid_spacing_m: v })
        }
      />
      <NumberField
        label="Mount height"
        units="m"
        min={0.01}
        value={zone.mount_height_m}
        onChange={(v) => update("ceiling_zone", zone.id, { mount_height_m: v })}
      />
    </>
  );
}

function ColumnForm({ column }: { column: Column }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <Checkbox
        label="Mountable"
        checked={column.mountable}
        onChange={(v) => update("column", column.id, { mountable: v })}
      />
      <NumberField
        label="Mount height"
        units="m"
        min={0.01}
        value={column.mount_height_m}
        onChange={(v) => update("column", column.id, { mount_height_m: v })}
      />
      <SelectField<string | null>
        label="Material"
        value={column.material_id}
        options={MATERIAL_OPTIONS}
        onChange={(v) => update("column", column.id, { material_id: v })}
      />
      <FlagToggles type="column" objectId={column.id} />
      <div style={{ fontSize: 11, color: BRAND.grayDim, marginTop: 8 }}>
        position: ({column.x.toFixed(1)}, {column.y.toFixed(1)})
      </div>
    </>
  );
}

function ManualCandidateForm({ candidate }: { candidate: ManualCandidate }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <SelectField<MountType>
        label="Mount type"
        value={candidate.mount_type}
        options={MOUNT_TYPE_OPTIONS}
        onChange={(v) =>
          update("manual_candidate", candidate.id, { mount_type: v })
        }
      />
      <NumberField
        label="Mount height"
        units="m"
        min={0.01}
        value={candidate.mount_height_m}
        onChange={(v) =>
          update("manual_candidate", candidate.id, { mount_height_m: v })
        }
      />
      <SelectField<AntennaOrientation>
        label="Antenna orientation"
        value={candidate.antenna_orientation}
        options={ANTENNA_ORIENTATION_OPTIONS}
        onChange={(v) =>
          update("manual_candidate", candidate.id, { antenna_orientation: v })
        }
      />
      <Checkbox
        label="Preferred (cost bonus applies)"
        checked={candidate.preferred}
        onChange={(v) =>
          update("manual_candidate", candidate.id, { preferred: v })
        }
      />
      <FlagToggles type="manual_candidate" objectId={candidate.id} />
      <div style={{ fontSize: 11, color: BRAND.grayDim, marginTop: 8 }}>
        position: ({candidate.x.toFixed(1)}, {candidate.y.toFixed(1)})
      </div>
    </>
  );
}

// Force / Ban / Lock toggles for candidate-bearing objects (columns and
// manual mount points). Mirrors the right-click context menu.
function FlagToggles({
  type,
  objectId,
}: {
  type: SelectableType;
  objectId: string;
}) {
  const site = useEditorStore((s) => s.siteModel);
  const toggleForce = useEditorStore((s) => s.toggleForceCandidate);
  const toggleBan = useEditorStore((s) => s.toggleBanCandidate);
  const toggleLock = useEditorStore((s) => s.toggleLockCandidate);
  if (!site) return null;

  const cid = candidateIdFor(type, objectId);
  const isForced = site.constraints.forced_candidate_ids.includes(cid);
  const isBanned = site.constraints.banned_candidate_ids.includes(cid);
  const isLocked = site.constraints.locked_anchor_ids.includes(cid);

  return (
    <div
      style={{
        marginTop: 12,
        padding: "6px 8px",
        background: BRAND.charcoal,
        border: `1px solid ${BRAND.border}`,
        borderRadius: 4,
      }}
    >
      <div style={{ fontSize: 11, color: BRAND.grayMid, marginBottom: 4 }}>
        Optimizer flags
      </div>
      <Checkbox
        label="Force include in layout"
        checked={isForced}
        onChange={() => toggleForce(cid)}
      />
      <Checkbox
        label="Ban from layout"
        checked={isBanned}
        onChange={() => toggleBan(cid)}
      />
      <Checkbox
        label="Lock position"
        checked={isLocked}
        onChange={() => toggleLock(cid)}
      />
    </div>
  );
}

function ReferencePointForm({ point }: { point: ReferencePoint }) {
  const update = useEditorStore((s) => s.updateObject);
  return (
    <>
      <TextField
        label="Label"
        value={point.label}
        onChange={(v) => update("reference_point", "reference", { label: v })}
        placeholder="reference"
      />
      <div style={{ fontSize: 11, color: BRAND.grayDim, marginTop: 8 }}>
        position: ({point.x.toFixed(1)}, {point.y.toFixed(1)})
      </div>
    </>
  );
}

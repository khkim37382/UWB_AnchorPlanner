// Renders every committed SiteModel geometry object as Konva primitives.
//
// When `selectable` is true (i.e. the Select tool is active), each shape
// listens for clicks and dispatches setSelectedObject(...) to the store.
// When false, the layer is non-interactive so drawing tools see clicks on
// the Stage directly.
//
// Selected shapes are draggable. Polygons/walls additionally show small
// vertex handles that drag independently of the whole-shape drag. Racks
// also show their mountable_endcaps as draggable handles.

import type Konva from "konva";
import { Circle, Group, Line, Path, Star, Text } from "react-konva";
import { candidateIdFor, useEditorStore, type SelectableType } from "../store";
import { BRAND } from "../theme";
import type { Point2D } from "../types";

// Konva LineConfig expects mutable number[] for dash; not using `as const`
// keeps the spreads compatible.
//
// These render on the light blueprint canvas, so the palette here is the
// brand's data set: sky #5A96F0 for tracking/candidate data, semantic
// red/green kept for hazard/confirmed states, gold reserved for selection.
const STYLES = {
  wall: { stroke: "#222", strokeWidth: 3 },
  tracking_zone: {
    stroke: BRAND.sky,
    strokeWidth: 2,
    dash: [10, 5],
    fill: "rgba(90, 150, 240, 0.08)",
  },
  obstacle: {
    stroke: "#d9534f",
    strokeWidth: 2,
    fill: "rgba(217, 83, 79, 0.18)",
  },
  rack: {
    stroke: "#666",
    strokeWidth: 2,
    fill: "rgba(102, 102, 102, 0.15)",
  },
  ceiling_zone: {
    stroke: "#d9a900",
    strokeWidth: 2,
    dash: [6, 6],
    fill: "rgba(217, 169, 0, 0.10)",
  },
  no_mount_zone: {
    stroke: "#7a1b1b",
    strokeWidth: 2,
    dash: [3, 3],
    fill: "rgba(122, 27, 27, 0.10)",
  },
  column: { fill: "#222", radius: 5 },
  manual_candidate: { fill: BRAND.sky, radius: 5 },
  endcap: { fill: "#666", radius: 4 },
  reference: { stroke: BRAND.success, strokeWidth: 2, size: 10 },
};

const SELECTED_STROKE = BRAND.gold;
const SELECTED_STROKE_WIDTH = 4;
const VERTEX_HANDLE_RADIUS = 6;
const VERTEX_HANDLE_FILL = "#fff";
const VERTEX_HANDLE_STROKE = BRAND.gold;

function flatten(polygon: Point2D[]): number[] {
  return polygon.flatMap((p) => [p.x, p.y]);
}

// Read the dragged Konva node's offset, reset it to (0, 0), and return
// the (dx, dy). Used for whole-shape drag-to-move on Lines (which
// translate via shape.x/shape.y rather than mutating `points`).
function consumeDragOffset(node: Konva.Node): { dx: number; dy: number } {
  const dx = node.x();
  const dy = node.y();
  node.x(0);
  node.y(0);
  return { dx, dy };
}

interface Props {
  selectable: boolean;
}

export function GeometryLayer({ selectable }: Props) {
  const site = useEditorStore((s) => s.siteModel);
  const selected = useEditorStore((s) => s.selectedObject);
  const multiSelection = useEditorStore((s) => s.multiSelection);
  const setSelected = useEditorStore((s) => s.setSelectedObject);
  const moveObject = useEditorStore((s) => s.moveObject);
  const moveVertex = useEditorStore((s) => s.moveVertex);
  const moveRackEndcap = useEditorStore((s) => s.moveRackEndcap);
  const openContextMenu = useEditorStore((s) => s.openContextMenu);
  if (!site) return null;

  const forced = new Set(site.constraints.forced_candidate_ids);
  const banned = new Set(site.constraints.banned_candidate_ids);
  const locked = new Set(site.constraints.locked_anchor_ids);

  const flagsFor = (type: SelectableType, objectId: string) => {
    const cid = candidateIdFor(type, objectId);
    return {
      forced: forced.has(cid),
      banned: banned.has(cid),
      locked: locked.has(cid),
    };
  };

  const isSelected = (type: SelectableType, id: string) =>
    (selected?.type === type && selected.id === id) ||
    multiSelection.some((m) => m.type === type && m.id === id);

  const handleClick =
    (type: SelectableType, id: string) =>
    (e: Konva.KonvaEventObject<MouseEvent>) => {
      if (!selectable) return;
      // Stop propagation so the Stage's empty-click deselect doesn't fire.
      e.cancelBubble = true;
      setSelected({ type, id });
    };

  // Right-click handler for candidate markers — opens the context menu.
  // Available regardless of active tool so users don't have to switch back
  // to Select just to set a flag.
  const handleContextMenu =
    (type: SelectableType, objectId: string) =>
    (e: Konva.KonvaEventObject<PointerEvent>) => {
      e.evt.preventDefault();
      e.cancelBubble = true;
      openContextMenu({
        type,
        objectId,
        x: e.evt.clientX,
        y: e.evt.clientY,
      });
    };

  return (
    <>
      {/* polygons (drawn first so other objects stack on top) */}
      <Group listening={selectable}>
        {site.tracking_zones.map((z) => {
          const sel = isSelected("tracking_zone", z.id);
          return (
            <Line
              key={z.id}
              points={flatten(z.polygon)}
              closed
              {...STYLES.tracking_zone}
              stroke={sel ? SELECTED_STROKE : STYLES.tracking_zone.stroke}
              strokeWidth={
                sel ? SELECTED_STROKE_WIDTH : STYLES.tracking_zone.strokeWidth
              }
              hitStrokeWidth={12}
              onClick={handleClick("tracking_zone", z.id)}
              draggable={sel}
              onDragEnd={(e) => {
                const { dx, dy } = consumeDragOffset(e.target);
                moveObject("tracking_zone", z.id, dx, dy);
              }}
            />
          );
        })}
        {site.no_mount_zones.map((z) => {
          const sel = isSelected("no_mount_zone", z.id);
          return (
            <Line
              key={z.id}
              points={flatten(z.polygon)}
              closed
              {...STYLES.no_mount_zone}
              stroke={sel ? SELECTED_STROKE : STYLES.no_mount_zone.stroke}
              strokeWidth={
                sel ? SELECTED_STROKE_WIDTH : STYLES.no_mount_zone.strokeWidth
              }
              hitStrokeWidth={12}
              onClick={handleClick("no_mount_zone", z.id)}
              draggable={sel}
              onDragEnd={(e) => {
                const { dx, dy } = consumeDragOffset(e.target);
                moveObject("no_mount_zone", z.id, dx, dy);
              }}
            />
          );
        })}
        {site.ceiling_zones.map((z) => {
          const sel = isSelected("ceiling_zone", z.id);
          return (
            <Line
              key={z.id}
              points={flatten(z.polygon)}
              closed
              {...STYLES.ceiling_zone}
              stroke={sel ? SELECTED_STROKE : STYLES.ceiling_zone.stroke}
              strokeWidth={
                sel ? SELECTED_STROKE_WIDTH : STYLES.ceiling_zone.strokeWidth
              }
              hitStrokeWidth={12}
              onClick={handleClick("ceiling_zone", z.id)}
              draggable={sel}
              onDragEnd={(e) => {
                const { dx, dy } = consumeDragOffset(e.target);
                moveObject("ceiling_zone", z.id, dx, dy);
              }}
            />
          );
        })}
        {site.obstacles.map((o) => {
          const sel = isSelected("obstacle", o.id);
          return (
            <Line
              key={o.id}
              points={flatten(o.polygon)}
              closed
              {...STYLES.obstacle}
              stroke={sel ? SELECTED_STROKE : STYLES.obstacle.stroke}
              strokeWidth={
                sel ? SELECTED_STROKE_WIDTH : STYLES.obstacle.strokeWidth
              }
              hitStrokeWidth={12}
              onClick={handleClick("obstacle", o.id)}
              draggable={sel}
              onDragEnd={(e) => {
                const { dx, dy } = consumeDragOffset(e.target);
                moveObject("obstacle", o.id, dx, dy);
              }}
            />
          );
        })}
        {site.racks.map((r) => {
          const sel = isSelected("rack", r.id);
          return (
            <Group key={r.id}>
              <Line
                points={flatten(r.polygon)}
                closed
                {...STYLES.rack}
                stroke={sel ? SELECTED_STROKE : STYLES.rack.stroke}
                strokeWidth={
                  sel ? SELECTED_STROKE_WIDTH : STYLES.rack.strokeWidth
                }
                hitStrokeWidth={12}
                onClick={handleClick("rack", r.id)}
                draggable={sel}
                onDragEnd={(e) => {
                  const { dx, dy } = consumeDragOffset(e.target);
                  moveObject("rack", r.id, dx, dy);
                }}
              />
              {r.mountable_endcaps.map((p, i) => (
                <Circle
                  key={`endcap-${i}`}
                  x={p.x}
                  y={p.y}
                  radius={sel ? VERTEX_HANDLE_RADIUS : STYLES.endcap.radius}
                  fill={sel ? VERTEX_HANDLE_FILL : STYLES.endcap.fill}
                  stroke={sel ? VERTEX_HANDLE_STROKE : "#fff"}
                  strokeWidth={sel ? 2 : 1}
                  listening={sel}
                  draggable={sel}
                  onDragEnd={(e) =>
                    moveRackEndcap(r.id, i, e.target.x(), e.target.y())
                  }
                />
              ))}
            </Group>
          );
        })}
      </Group>

      {/* walls */}
      <Group listening={selectable}>
        {site.walls.map((w) => {
          const sel = isSelected("wall", w.id);
          return (
            <Line
              key={w.id}
              points={[w.p1.x, w.p1.y, w.p2.x, w.p2.y]}
              {...STYLES.wall}
              stroke={sel ? SELECTED_STROKE : STYLES.wall.stroke}
              strokeWidth={
                sel ? SELECTED_STROKE_WIDTH : STYLES.wall.strokeWidth
              }
              hitStrokeWidth={12}
              onClick={handleClick("wall", w.id)}
              draggable={sel}
              onDragEnd={(e) => {
                const { dx, dy } = consumeDragOffset(e.target);
                moveObject("wall", w.id, dx, dy);
              }}
            />
          );
        })}
      </Group>

      {/* points */}
      <Group listening={selectable}>
        {site.columns.map((c) => {
          const sel = isSelected("column", c.id);
          const flags = flagsFor("column", c.id);
          return (
            <Group key={c.id}>
              <Circle
                x={c.x}
                y={c.y}
                radius={STYLES.column.radius + (sel ? 2 : 0)}
                fill={STYLES.column.fill}
                stroke={sel ? SELECTED_STROKE : "#fff"}
                strokeWidth={sel ? 3 : 1.5}
                onClick={handleClick("column", c.id)}
                onContextMenu={handleContextMenu("column", c.id)}
                draggable={sel}
                onDragEnd={(e) =>
                  moveObject("column", c.id, e.target.x() - c.x, e.target.y() - c.y)
                }
              />
              <FlagOverlay x={c.x} y={c.y} flags={flags} />
              <Text
                x={c.x + 8}
                y={c.y - 12}
                text={c.id}
                fontSize={10}
                fill="#444"
                listening={false}
              />
            </Group>
          );
        })}
        {site.manual_candidates.map((m) => {
          const sel = isSelected("manual_candidate", m.id);
          const flags = flagsFor("manual_candidate", m.id);
          return (
            <Group key={m.id}>
              <Star
                x={m.x}
                y={m.y}
                numPoints={4}
                innerRadius={3}
                outerRadius={STYLES.manual_candidate.radius + (sel ? 2 : 1)}
                fill={STYLES.manual_candidate.fill}
                rotation={45}
                stroke={sel ? SELECTED_STROKE : "#fff"}
                strokeWidth={sel ? 3 : 1.5}
                onClick={handleClick("manual_candidate", m.id)}
                onContextMenu={handleContextMenu("manual_candidate", m.id)}
                draggable={sel}
                onDragEnd={(e) =>
                  moveObject(
                    "manual_candidate",
                    m.id,
                    e.target.x() - m.x,
                    e.target.y() - m.y
                  )
                }
              />
              <FlagOverlay x={m.x} y={m.y} flags={flags} />
              {m.preferred && (
                <Text
                  x={m.x + 8}
                  y={m.y - 14}
                  text="★"
                  fontSize={12}
                  fill={STYLES.manual_candidate.fill}
                  listening={false}
                />
              )}
            </Group>
          );
        })}
        {site.reference_point && (
          <ReferenceMarker
            x={site.reference_point.x}
            y={site.reference_point.y}
            label={site.reference_point.label}
            selected={isSelected("reference_point", "reference")}
            onClick={handleClick("reference_point", "reference")}
            onDragEnd={(nx, ny) =>
              moveObject(
                "reference_point",
                "reference",
                nx - (site.reference_point?.x ?? 0),
                ny - (site.reference_point?.y ?? 0)
              )
            }
          />
        )}
      </Group>

      {/* vertex handles for the currently-selected polygon or wall */}
      <VertexHandles
        site={site}
        selected={selected}
        moveVertex={moveVertex}
      />
    </>
  );
}

// ----- Flag overlays ----------------------------------------------------
//
// Visual indicators for force / ban / lock on candidate markers:
//   - forced:  green ring around the marker
//   - banned:  red diagonal X over the marker
//   - locked:  small lock icon (♦) at the top-right

const FLAG_RING_RADIUS = 11;

function FlagOverlay({
  x,
  y,
  flags,
}: {
  x: number;
  y: number;
  flags: { forced: boolean; banned: boolean; locked: boolean };
}) {
  if (!flags.forced && !flags.banned && !flags.locked) return null;
  return (
    <Group listening={false}>
      {flags.forced && (
        <Circle
          x={x}
          y={y}
          radius={FLAG_RING_RADIUS}
          stroke={BRAND.success}
          strokeWidth={2}
          fillEnabled={false}
        />
      )}
      {flags.banned && (
        <>
          <Line
            points={[x - 9, y - 9, x + 9, y + 9]}
            stroke="#d9534f"
            strokeWidth={2.5}
          />
          <Line
            points={[x + 9, y - 9, x - 9, y + 9]}
            stroke="#d9534f"
            strokeWidth={2.5}
          />
        </>
      )}
      {flags.locked && (
        // Konva Path with a simple padlock-shaped SVG fragment.
        <Path
          x={x + 8}
          y={y - 14}
          data="M0,3 L0,8 L6,8 L6,3 L5,3 L5,1.5 A1.5,1.5 0 0,0 1,1.5 L1,3 Z"
          fill="#444"
          scaleX={1.1}
          scaleY={1.1}
        />
      )}
    </Group>
  );
}

// ----- Vertex handles ----------------------------------------------------

function VertexHandles({
  site,
  selected,
  moveVertex,
}: {
  site: NonNullable<ReturnType<typeof useEditorStore.getState>["siteModel"]>;
  selected: ReturnType<typeof useEditorStore.getState>["selectedObject"];
  moveVertex: ReturnType<typeof useEditorStore.getState>["moveVertex"];
}) {
  if (!selected) return null;

  let vertices: Point2D[] = [];
  let type: SelectableType | null = null;
  let id: string | null = null;
  switch (selected.type) {
    case "wall": {
      const w = site.walls.find((x) => x.id === selected.id);
      if (w) {
        vertices = [w.p1, w.p2];
        type = "wall";
        id = w.id;
      }
      break;
    }
    case "tracking_zone": {
      const z = site.tracking_zones.find((x) => x.id === selected.id);
      if (z) {
        vertices = z.polygon;
        type = "tracking_zone";
        id = z.id;
      }
      break;
    }
    case "obstacle": {
      const o = site.obstacles.find((x) => x.id === selected.id);
      if (o) {
        vertices = o.polygon;
        type = "obstacle";
        id = o.id;
      }
      break;
    }
    case "rack": {
      const r = site.racks.find((x) => x.id === selected.id);
      if (r) {
        vertices = r.polygon;
        type = "rack";
        id = r.id;
      }
      break;
    }
    case "ceiling_zone": {
      const z = site.ceiling_zones.find((x) => x.id === selected.id);
      if (z) {
        vertices = z.polygon;
        type = "ceiling_zone";
        id = z.id;
      }
      break;
    }
    case "no_mount_zone": {
      const z = site.no_mount_zones.find((x) => x.id === selected.id);
      if (z) {
        vertices = z.polygon;
        type = "no_mount_zone";
        id = z.id;
      }
      break;
    }
    default:
      return null; // points have no per-vertex handles
  }

  if (!type || !id || vertices.length === 0) return null;

  return (
    <Group>
      {vertices.map((v, i) => (
        <Circle
          key={i}
          x={v.x}
          y={v.y}
          radius={VERTEX_HANDLE_RADIUS}
          fill={VERTEX_HANDLE_FILL}
          stroke={VERTEX_HANDLE_STROKE}
          strokeWidth={2}
          draggable
          onDragEnd={(e) => moveVertex(type!, id!, i, e.target.x(), e.target.y())}
        />
      ))}
    </Group>
  );
}

function ReferenceMarker({
  x,
  y,
  label,
  selected,
  onClick,
  onDragEnd,
}: {
  x: number;
  y: number;
  label: string;
  selected: boolean;
  onClick: (e: Konva.KonvaEventObject<MouseEvent>) => void;
  onDragEnd: (newX: number, newY: number) => void;
}) {
  const r = STYLES.reference.size;
  const stroke = selected ? SELECTED_STROKE : STYLES.reference.stroke;
  const strokeWidth = selected
    ? SELECTED_STROKE_WIDTH
    : STYLES.reference.strokeWidth;
  return (
    <Group
      x={x}
      y={y}
      draggable={selected}
      onDragEnd={(e) => onDragEnd(e.target.x(), e.target.y())}
      onClick={onClick}
    >
      <Line
        points={[-r, 0, r, 0]}
        stroke={stroke}
        strokeWidth={strokeWidth}
        hitStrokeWidth={12}
      />
      <Line
        points={[0, -r, 0, r]}
        stroke={stroke}
        strokeWidth={strokeWidth}
        hitStrokeWidth={12}
      />
      <Text
        x={r + 4}
        y={-r}
        text={label}
        fontSize={10}
        fill={STYLES.reference.stroke}
        listening={false}
      />
    </Group>
  );
}

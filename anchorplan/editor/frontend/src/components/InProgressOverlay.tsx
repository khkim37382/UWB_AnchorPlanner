// Visual overlay for in-flight tool drafts (pending wall, pending polygon).
//
// Drawn into the same Konva layer as the ScaleOverlay so it's always on top
// of the GeometryLayer. The pending elements never live in the SiteModel —
// they only exist in the editor store and disappear on commit/cancel.

import { Circle, Group, Line, Rect } from "react-konva";
import { useEditorStore } from "../store";
import { BRAND } from "../theme";

// In-flight drafts draw in brand gold — the "active operation" accent.
const PENDING_GOLD = BRAND.gold;
const PENDING_DASH = [6, 4];

export function InProgressOverlay() {
  const pendingWall = useEditorStore((s) => s.pendingWall);
  const pendingPolygon = useEditorStore((s) => s.pendingPolygon);
  const pendingRect = useEditorStore((s) => s.pendingRect);
  const marquee = useEditorStore((s) => s.marquee);

  return (
    <Group listening={false}>
      {/* Pending wall — straight rubber-band line */}
      {pendingWall && (
        <>
          <Line
            points={[
              pendingWall.start.x,
              pendingWall.start.y,
              pendingWall.current.x,
              pendingWall.current.y,
            ]}
            stroke={PENDING_GOLD}
            strokeWidth={2}
            dash={PENDING_DASH}
          />
          <Circle
            x={pendingWall.start.x}
            y={pendingWall.start.y}
            radius={4}
            fill={PENDING_GOLD}
          />
        </>
      )}

      {/* Marquee — drag-select box (Select mode) */}
      {marquee && (
        <Rect
          x={Math.min(marquee.start.x, marquee.current.x)}
          y={Math.min(marquee.start.y, marquee.current.y)}
          width={Math.abs(marquee.current.x - marquee.start.x)}
          height={Math.abs(marquee.current.y - marquee.start.y)}
          stroke={BRAND.sky}
          strokeWidth={1}
          dash={[4, 4]}
          fill="rgba(90, 150, 240, 0.10)"
        />
      )}

      {/* Pending rect — live box from anchor corner to cursor */}
      {pendingRect && (
        <>
          <Rect
            x={Math.min(pendingRect.anchor.x, pendingRect.current.x)}
            y={Math.min(pendingRect.anchor.y, pendingRect.current.y)}
            width={Math.abs(pendingRect.current.x - pendingRect.anchor.x)}
            height={Math.abs(pendingRect.current.y - pendingRect.anchor.y)}
            stroke={PENDING_GOLD}
            strokeWidth={2}
            dash={PENDING_DASH}
            fill="rgba(253, 175, 7, 0.08)"
          />
          <Circle
            x={pendingRect.anchor.x}
            y={pendingRect.anchor.y}
            radius={4}
            fill={PENDING_GOLD}
          />
        </>
      )}

      {/* Pending polygon — confirmed segments solid, hover edge dashed */}
      {pendingPolygon && pendingPolygon.vertices.length > 0 && (
        <>
          {/* Solid edges between confirmed vertices */}
          {pendingPolygon.vertices.length >= 2 && (
            <Line
              points={pendingPolygon.vertices.flatMap((p) => [p.x, p.y])}
              stroke={PENDING_GOLD}
              strokeWidth={2}
            />
          )}
          {/* Hover edge from last confirmed vertex to current cursor */}
          {pendingPolygon.hover && (
            <Line
              points={[
                pendingPolygon.vertices[pendingPolygon.vertices.length - 1].x,
                pendingPolygon.vertices[pendingPolygon.vertices.length - 1].y,
                pendingPolygon.hover.x,
                pendingPolygon.hover.y,
              ]}
              stroke={PENDING_GOLD}
              strokeWidth={2}
              dash={PENDING_DASH}
            />
          )}
          {/* Vertex markers */}
          {pendingPolygon.vertices.map((v, i) => (
            <Circle
              key={i}
              x={v.x}
              y={v.y}
              radius={i === 0 ? 5 : 3}
              fill={PENDING_GOLD}
              stroke="#fff"
              strokeWidth={1}
            />
          ))}
        </>
      )}
    </Group>
  );
}

// Renders the active and committed scale lines as Konva primitives.
//
// Two states are drawn:
//   - The pending line (during set-scale tool drag) — solid blue, no label
//   - The committed line (already saved into SiteModel.blueprint.scale) —
//     dashed green with the real distance label at its midpoint

import { Circle, Group, Line, Text } from "react-konva";
import { useEditorStore } from "../store";
import { BRAND } from "../theme";
import type { Units } from "../types";

interface Props {
  units: Units;
}

// Pending drag in brand gold (active operation); committed in green
// (confirmed state).
const PENDING_COLOR = BRAND.gold;
const COMMITTED_COLOR = BRAND.success;

export function ScaleOverlay({ units }: Props) {
  const pending = useEditorStore((s) => s.pendingScaleLine);
  const site = useEditorStore((s) => s.siteModel);

  const committedLine = site?.blueprint?.scale?.scale_line;
  const committedDistance = committedLine?.real_distance;

  return (
    <Group listening={false}>
      {committedLine && (
        <CommittedLine
          x1={committedLine.x1}
          y1={committedLine.y1}
          x2={committedLine.x2}
          y2={committedLine.y2}
          label={`${committedDistance?.toFixed(2)} ${units}`}
        />
      )}
      {pending && (
        <PendingLine
          x1={pending.start.x}
          y1={pending.start.y}
          x2={pending.current.x}
          y2={pending.current.y}
        />
      )}
    </Group>
  );
}

function PendingLine({
  x1,
  y1,
  x2,
  y2,
}: {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}) {
  return (
    <>
      <Line
        points={[x1, y1, x2, y2]}
        stroke={PENDING_COLOR}
        strokeWidth={2}
        dash={[]}
      />
      <Circle x={x1} y={y1} radius={4} fill={PENDING_COLOR} />
      <Circle x={x2} y={y2} radius={4} fill={PENDING_COLOR} />
    </>
  );
}

function CommittedLine({
  x1,
  y1,
  x2,
  y2,
  label,
}: {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  label: string;
}) {
  const mx = (x1 + x2) / 2;
  const my = (y1 + y2) / 2;
  return (
    <>
      <Line
        points={[x1, y1, x2, y2]}
        stroke={COMMITTED_COLOR}
        strokeWidth={2}
        dash={[6, 4]}
      />
      <Circle x={x1} y={y1} radius={4} fill={COMMITTED_COLOR} />
      <Circle x={x2} y={y2} radius={4} fill={COMMITTED_COLOR} />
      <Text
        x={mx + 8}
        y={my - 8}
        text={label}
        fontSize={12}
        fontStyle="bold"
        fill={COMMITTED_COLOR}
      />
    </>
  );
}

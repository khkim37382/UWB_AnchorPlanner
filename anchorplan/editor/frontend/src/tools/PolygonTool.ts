// Polygon-tool event handlers, parametrized over the target collection.
//
// Click adds a vertex. Mouse-move updates the hover point so the open edge
// from the last vertex to the cursor stays drawn. Double-click closes the
// polygon (or press Enter — handled in App.tsx). Backspace pops the last
// vertex (also in App.tsx).
//
// One file serves five tools: tracking_zone, obstacle, rack, ceiling_zone,
// no_mount_zone. The store's pendingPolygon.target tells them apart.

import type Konva from "konva";
import { useEditorStore, type PolygonTarget } from "../store";

function stagePoint(stage: Konva.Stage): { x: number; y: number } | null {
  const p = stage.getPointerPosition();
  return p ? { x: p.x, y: p.y } : null;
}

export function onPolygonClick(
  e: Konva.KonvaEventObject<MouseEvent>,
  target: PolygonTarget
) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;

  const { pendingPolygon, startPolygon, addPolygonVertex } =
    useEditorStore.getState();
  if (!pendingPolygon || pendingPolygon.target !== target) {
    startPolygon(target, p);
  } else {
    addPolygonVertex(p);
  }
}

export function onPolygonMouseMove(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  const { pendingPolygon, updatePolygonCursor } = useEditorStore.getState();
  if (!pendingPolygon) return;
  updatePolygonCursor(p);
}

export function onPolygonDoubleClick() {
  const { pendingPolygon, completePolygon } = useEditorStore.getState();
  if (!pendingPolygon) return;
  completePolygon();
}

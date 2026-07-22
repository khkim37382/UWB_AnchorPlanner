// Rect-tool event handlers — two-click axis-aligned box.
//
//   click #1 → anchor corner
//   mousemove → live rectangle preview to the cursor
//   click #2 → commit a 4-corner polygon and reset
//
// Used for obstacles in the workbench's simple mode: machines and racks
// on a floor plan are axis-aligned boxes, and tracing four polygon
// corners (plus a double-click) for every one of them is busywork.

import type Konva from "konva";
import { useEditorStore, type PolygonTarget } from "../store";

function stagePoint(stage: Konva.Stage): { x: number; y: number } | null {
  const p = stage.getPointerPosition();
  return p ? { x: p.x, y: p.y } : null;
}

export function onRectClick(
  e: Konva.KonvaEventObject<MouseEvent>,
  target: PolygonTarget
) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;

  const { pendingRect, beginRectDraw, completeRectDraw } =
    useEditorStore.getState();
  if (!pendingRect || pendingRect.target !== target) {
    beginRectDraw(target, p);
  } else {
    completeRectDraw();
  }
}

export function onRectMouseMove(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  const { pendingRect, updateRectDraw } = useEditorStore.getState();
  if (!pendingRect) return;
  updateRectDraw(p);
}

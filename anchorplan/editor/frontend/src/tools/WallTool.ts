// Wall-tool event handlers.
//
// Two-click flow:
//   click #1 → set start
//   mousemove → rubber-band the end point
//   click #2 → commit the wall and reset
//
// This is more ergonomic than drag-to-draw for walls because architects
// often want to slowly position the second endpoint by inspection.

import type Konva from "konva";
import { useEditorStore } from "../store";

function stagePoint(stage: Konva.Stage): { x: number; y: number } | null {
  const p = stage.getPointerPosition();
  return p ? { x: p.x, y: p.y } : null;
}

export function onWallClick(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;

  const { pendingWall, beginWallDraw, completeWallDraw } =
    useEditorStore.getState();
  if (!pendingWall) {
    beginWallDraw(p);
  } else {
    completeWallDraw();
  }
}

export function onWallMouseMove(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  const { pendingWall, updateWallDraw } = useEditorStore.getState();
  if (!pendingWall) return;
  updateWallDraw(p);
}

// Scale-tool event handlers.
//
// These are *plain functions* that take Konva pointer events and dispatch
// to the editor store. App.tsx wires them into the Konva Stage's onMouseDown
// / onMouseMove / onMouseUp when activeTool === "set_scale".
//
// The handlers refuse to do anything while a *committed* pending line is
// already on screen — that means the user is currently typing the real
// distance, and clicking shouldn't start a new drag mid-typing. If they
// want to redraw they should cancel via ESC or the × button.

import type Konva from "konva";
import { useEditorStore } from "../store";

function stagePoint(stage: Konva.Stage): { x: number; y: number } | null {
  const p = stage.getPointerPosition();
  return p ? { x: p.x, y: p.y } : null;
}

export function onScaleMouseDown(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;

  const { pendingScaleLine, beginScaleDraw } = useEditorStore.getState();
  if (pendingScaleLine?.committed) return; // input is open; ignore drags
  beginScaleDraw(p);
}

export function onScaleMouseMove(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;

  const { pendingScaleLine, updateScaleDraw } = useEditorStore.getState();
  if (!pendingScaleLine || pendingScaleLine.committed) return;
  updateScaleDraw(p);
}

export function onScaleMouseUp() {
  const { pendingScaleLine, completeScaleDraw } = useEditorStore.getState();
  if (!pendingScaleLine || pendingScaleLine.committed) return;
  completeScaleDraw();
}

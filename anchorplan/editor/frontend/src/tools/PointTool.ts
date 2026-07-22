// Single-click point-placement tools. One handler per target collection
// (column, manual_candidate, reference_point) so each gets the right
// store action — keeps the App-side dispatch trivial.

import type Konva from "konva";
import { useEditorStore } from "../store";

function stagePoint(stage: Konva.Stage): { x: number; y: number } | null {
  const p = stage.getPointerPosition();
  return p ? { x: p.x, y: p.y } : null;
}

export function onColumnClick(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  useEditorStore.getState().addColumn(p);
}

export function onManualCandidateClick(e: Konva.KonvaEventObject<MouseEvent>) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  useEditorStore.getState().addManualCandidate(p);
}

export function onReferencePointClick(
  e: Konva.KonvaEventObject<MouseEvent>
) {
  const stage = e.target.getStage();
  if (!stage) return;
  const p = stagePoint(stage);
  if (!p) return;
  // Reference point is a singleton — placing one overwrites any prior.
  useEditorStore.getState().setReferencePoint(p);
}

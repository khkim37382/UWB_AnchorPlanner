// AnchorPlan editor — top-level React component.
//
// Phase 9.3: full geometry toolset wired in. The Stage's pointer event
// handlers and keyboard shortcuts dispatch based on `activeTool`. Each
// tool lives in `src/tools/<Tool>.ts` as a set of pure functions; this
// file owns only the dispatch table.
//
// Future phases extend this file additively:
//   9.5 — selection / transform / undo-redo
//   9.6 — right-click context menu for lock/force/ban

import { useEffect, useRef, useState } from "react";
import { Image as KonvaImage, Layer, Stage } from "react-konva";
import {
  ComponentProps,
  Streamlit,
  withStreamlitConnection,
} from "streamlit-component-lib";
import { ContextMenu } from "./components/ContextMenu";
import { GeometryLayer } from "./components/GeometryLayer";
import { InProgressOverlay } from "./components/InProgressOverlay";
import { PropertyPanel } from "./components/PropertyPanel";
import { ScaleInput } from "./components/ScaleInput";
import { ScaleOverlay } from "./components/ScaleOverlay";
import { Toolbar } from "./components/Toolbar";
import { canonicalJson, useEditorStore, type Tool } from "./store";
import {
  onPolygonClick,
  onPolygonDoubleClick,
  onPolygonMouseMove,
} from "./tools/PolygonTool";
import {
  onColumnClick,
  onManualCandidateClick,
  onReferencePointClick,
} from "./tools/PointTool";
import {
  onScaleMouseDown,
  onScaleMouseMove,
  onScaleMouseUp,
} from "./tools/ScaleTool";
import { onRectClick, onRectMouseMove } from "./tools/RectTool";
import { onWallClick, onWallMouseMove } from "./tools/WallTool";
import { BRAND, FONT } from "./theme";
import type { SiteModel } from "./types";

interface EditorArgs {
  site_model_json: string;
  blueprint_data_url: string | null;
  width?: number;
  height?: number;
  // Trimmed annotation-only toolbar (Select / Wall / Obstacle) — used by
  // the training workbench, where scale/zones/mounts are out of scope.
  simple_mode?: boolean;
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new window.Image();
    img.onload = () => resolve(img);
    img.onerror = (e) => reject(e);
    img.src = src;
  });
}

const POLYGON_TOOLS: ReadonlySet<Tool> = new Set([
  "tracking_zone",
  "obstacle",
  "rack",
  "ceiling_zone",
  "no_mount_zone",
]);

function isPolygonTool(t: Tool): boolean {
  return POLYGON_TOOLS.has(t);
}

function Editor({ args }: ComponentProps) {
  const a = args as unknown as EditorArgs;
  const stageWidth = a.width ?? 900;
  const stageHeight = a.height ?? 600;

  const siteModel = useEditorStore((s) => s.siteModel);
  const setSiteModel = useEditorStore((s) => s.setSiteModel);
  const activeTool = useEditorStore((s) => s.activeTool);
  const cancelScaleDraw = useEditorStore((s) => s.cancelScaleDraw);
  const cancelWallDraw = useEditorStore((s) => s.cancelWallDraw);
  const cancelRectDraw = useEditorStore((s) => s.cancelRectDraw);
  const completePolygon = useEditorStore((s) => s.completePolygon);
  const cancelPolygon = useEditorStore((s) => s.cancelPolygon);
  const popPolygonVertex = useEditorStore((s) => s.popPolygonVertex);
  const selectedObject = useEditorStore((s) => s.selectedObject);
  const clearSelection = useEditorStore((s) => s.clearSelection);
  const deleteObject = useEditorStore((s) => s.deleteObject);
  const undo = useEditorStore((s) => s.undo);
  const redo = useEditorStore((s) => s.redo);

  const [bgImage, setBgImage] = useState<HTMLImageElement | null>(null);
  const stageContainerRef = useRef<HTMLDivElement>(null);

  // Sync incoming SiteModel from Python whenever args change. The store is
  // local source of truth; only re-initialize when Python gives us a
  // GENUINELY new model (upload, detection accept, re-detect).
  //
  // Every committed edit round-trips: setComponentValue → Python rerun →
  // the same model echoes back as args with different JSON text (pydantic
  // key order / explicit nulls). Re-initializing on echoes wiped undo
  // history, and a LATE echo racing a faster follow-up edit would
  // resurrect deleted walls / erase a just-drawn polygon — the editor
  // jank. Canonical comparison against the current model and the ring of
  // recently-sent models filters every echo out.
  useEffect(() => {
    if (!a.site_model_json) return;
    const parsed = JSON.parse(a.site_model_json) as SiteModel;
    const incoming = canonicalJson(parsed);
    const store = useEditorStore.getState();
    if (store.siteModel && canonicalJson(store.siteModel) === incoming) {
      return; // exact echo of what we already show
    }
    if (store.sentRing.includes(incoming)) {
      return; // stale echo of an edit we made — never roll back to it
    }
    setSiteModel(parsed);
  }, [a.site_model_json, setSiteModel]);

  useEffect(() => {
    if (!a.blueprint_data_url) {
      setBgImage(null);
      return;
    }
    loadImage(a.blueprint_data_url).then(setBgImage).catch(() => setBgImage(null));
  }, [a.blueprint_data_url]);

  useEffect(() => {
    Streamlit.setFrameHeight(stageHeight + 90);
  }, [stageHeight]);

  // Global keyboard shortcuts for in-progress tools, selection, and undo/redo.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      const inField = tag === "INPUT" || tag === "TEXTAREA";

      // Undo / redo (Cmd-Z, Cmd-Shift-Z / Cmd-Y). Allowed even inside form
      // fields so a user can recover from a bad property-panel edit.
      const cmd = e.metaKey || e.ctrlKey;
      if (cmd && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
        return;
      }
      if (cmd && e.key.toLowerCase() === "y") {
        e.preventDefault();
        redo();
        return;
      }

      if (e.key === "Escape") {
        cancelScaleDraw();
        cancelWallDraw();
        cancelPolygon();
        cancelRectDraw();
        useEditorStore.getState().cancelMarquee();
        clearSelection();
        return;
      }
      if (e.key === "Enter" && isPolygonTool(activeTool)) {
        completePolygon();
        return;
      }
      if (e.key === "Backspace" && isPolygonTool(activeTool) && !inField) {
        e.preventDefault();
        popPolygonVertex();
        return;
      }
      if (
        (e.key === "Delete" || e.key === "Backspace") &&
        activeTool === "select" &&
        !inField
      ) {
        const store = useEditorStore.getState();
        if (store.multiSelection.length > 0) {
          e.preventDefault();
          store.deleteMultiSelection();
          return;
        }
        if (selectedObject) {
          e.preventDefault();
          deleteObject(selectedObject.type, selectedObject.id);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    activeTool,
    cancelScaleDraw,
    cancelWallDraw,
    cancelPolygon,
    cancelRectDraw,
    completePolygon,
    popPolygonVertex,
    selectedObject,
    clearSelection,
    deleteObject,
    undo,
    redo,
  ]);

  // Dispatch Konva stage events based on the active tool.
  const stageProps: Partial<{
    onMouseDown: (e: import("konva").default.KonvaEventObject<MouseEvent>) => void;
    onMouseMove: (e: import("konva").default.KonvaEventObject<MouseEvent>) => void;
    onMouseUp: (e: import("konva").default.KonvaEventObject<MouseEvent>) => void;
    onClick: (e: import("konva").default.KonvaEventObject<MouseEvent>) => void;
    onDblClick: (e: import("konva").default.KonvaEventObject<MouseEvent>) => void;
  }> = {};

  switch (activeTool) {
    case "set_scale":
      stageProps.onMouseDown = onScaleMouseDown;
      stageProps.onMouseMove = onScaleMouseMove;
      stageProps.onMouseUp = onScaleMouseUp;
      break;
    case "wall":
      stageProps.onClick = onWallClick;
      stageProps.onMouseMove = onWallMouseMove;
      break;
    case "tracking_zone":
    case "obstacle":
    case "rack":
    case "ceiling_zone":
    case "no_mount_zone": {
      const target = activeTool;
      // Simple (workbench) mode: obstacles are two-click rectangles —
      // machines/racks are axis-aligned boxes, and the n-click polygon
      // flow is busywork there. Full mode keeps polygons for irregular
      // shapes.
      if ((a.simple_mode ?? false) && target === "obstacle") {
        stageProps.onClick = (e) => onRectClick(e, target);
        stageProps.onMouseMove = onRectMouseMove;
      } else {
        stageProps.onClick = (e) => onPolygonClick(e, target);
        stageProps.onMouseMove = onPolygonMouseMove;
        stageProps.onDblClick = onPolygonDoubleClick;
      }
      break;
    }
    case "column":
      stageProps.onClick = onColumnClick;
      break;
    case "manual_candidate":
      stageProps.onClick = onManualCandidateClick;
      break;
    case "reference_point":
      stageProps.onClick = onReferencePointClick;
      break;
    case "select":
      // Drag on bare stage = marquee multi-select (window selection;
      // mass delete is the use case). A tiny drag degrades to the old
      // click-to-clear behavior inside completeMarquee. Shape clicks
      // bubble-cancel in GeometryLayer and never reach the stage.
      stageProps.onMouseDown = (e) => {
        const stage = e.target.getStage();
        if (e.target !== stage || !stage) return;
        const p = stage.getPointerPosition();
        if (p) useEditorStore.getState().beginMarquee(p);
      };
      stageProps.onMouseMove = (e) => {
        const stage = e.target.getStage();
        if (!stage || !useEditorStore.getState().marquee) return;
        const p = stage.getPointerPosition();
        if (p) useEditorStore.getState().updateMarquee(p);
      };
      stageProps.onMouseUp = () => {
        useEditorStore.getState().completeMarquee();
      };
      break;
  }

  const cursor = activeTool === "select" ? "default" : "crosshair";
  const units = siteModel?.units ?? "m";
  const realPerPx = siteModel?.blueprint?.scale?.real_per_px;

  const selectMode = activeTool === "select";

  return (
    <div
      style={{
        fontFamily: FONT.body,
        display: "flex",
        gap: 0,
        background: BRAND.black,
        color: BRAND.white,
      }}
    >
      <Toolbar simple={a.simple_mode ?? false} />
      <div style={{ flex: 1, padding: 8 }}>
        <StatusBar
          projectName={siteModel?.project_name ?? "(no project)"}
          activeTool={activeTool}
          units={units}
          realPerPx={realPerPx}
          counts={{
            walls: siteModel?.walls.length ?? 0,
            zones: siteModel?.tracking_zones.length ?? 0,
            obstacles: siteModel?.obstacles.length ?? 0,
            columns: siteModel?.columns.length ?? 0,
            manual: siteModel?.manual_candidates.length ?? 0,
          }}
        />
        <div
          ref={stageContainerRef}
          style={{ position: "relative", display: "inline-block", cursor }}
        >
          <Stage
            width={stageWidth}
            height={stageHeight}
            style={{
              // Light-table canvas: blueprint paper stays light inside the
              // dark console chrome.
              background: "#fff",
              border: `1px solid ${BRAND.border}`,
              boxShadow: "0 10px 30px rgba(0,0,0,0.5)",
            }}
            {...stageProps}
          >
            <Layer listening={false}>
              {bgImage && (
                <KonvaImage
                  image={bgImage}
                  x={0}
                  y={0}
                  width={stageWidth}
                  height={stageHeight}
                />
              )}
            </Layer>
            <Layer listening={selectMode}>
              <GeometryLayer selectable={selectMode} />
            </Layer>
            <Layer listening={false}>
              <ScaleOverlay units={units} />
              <InProgressOverlay />
            </Layer>
          </Stage>
          <ScaleInput units={units} stageOffsetLeft={0} stageOffsetTop={0} />
        </div>
        <ToolHint activeTool={activeTool} hasScale={!!realPerPx} />
      </div>
      <PropertyPanel />
      <ContextMenu />
    </div>
  );
}

function StatusBar({
  projectName,
  activeTool,
  units,
  realPerPx,
  counts,
}: {
  projectName: string;
  activeTool: string;
  units: string;
  realPerPx: number | undefined;
  counts: {
    walls: number;
    zones: number;
    obstacles: number;
    columns: number;
    manual: number;
  };
}) {
  return (
    <div
      style={{
        display: "flex",
        gap: 12,
        marginBottom: 8,
        padding: "5px 10px",
        fontSize: 12,
        color: BRAND.grayMid,
        alignItems: "center",
        background: BRAND.charcoal,
        border: `1px solid ${BRAND.border}`,
        borderRadius: 4,
      }}
    >
      <span style={{ color: BRAND.white, fontWeight: 600 }}>
        {projectName}
      </span>
      <span>units: {units}</span>
      <span>
        scale:{" "}
        {realPerPx ? `${realPerPx.toFixed(4)} ${units}/px` : "(not set)"}
      </span>
      <span style={{ color: BRAND.grayDim }}>
        W:{counts.walls} • Z:{counts.zones} • O:{counts.obstacles} •
        C:{counts.columns} • M:{counts.manual}
      </span>
      <span style={{ marginLeft: "auto" }}>
        tool:{" "}
        <strong style={{ color: BRAND.gold, textTransform: "uppercase", letterSpacing: "0.08em", fontSize: 11 }}>
          {activeTool}
        </strong>
      </span>
    </div>
  );
}

function ToolHint({
  activeTool,
  hasScale,
}: {
  activeTool: Tool;
  hasScale: boolean;
}) {
  let text = "";
  switch (activeTool) {
    case "set_scale":
      text = hasScale
        ? "Drag a new line to replace the current scale, then type the real distance."
        : "Drag a line across a known distance on the blueprint, then type the real distance.";
      break;
    case "wall":
      text = "Click once to start a wall, click again to finish. Esc cancels.";
      break;
    case "tracking_zone":
    case "obstacle":
    case "rack":
    case "ceiling_zone":
    case "no_mount_zone":
      text =
        "Click each polygon vertex. Double-click or press Enter to close. Backspace undoes the last vertex. Esc cancels.";
      break;
    case "column":
      text = "Click anywhere to place a mountable column.";
      break;
    case "manual_candidate":
      text = "Click anywhere to drop a manual mount-point candidate.";
      break;
    case "reference_point":
      text = "Click to set the reference origin (offsets in the PDF/CSV are measured from here).";
      break;
    case "select":
      text = "Phase 9.3 — Select tool is read-only until 9.5 ships transform + delete.";
      break;
  }
  return (
    <div style={{ marginTop: 8, fontSize: 11, color: BRAND.grayMid }}>
      <span style={{ color: BRAND.gold, marginRight: 6 }}>▸</span>
      {text}
    </div>
  );
}

export default withStreamlitConnection(Editor);

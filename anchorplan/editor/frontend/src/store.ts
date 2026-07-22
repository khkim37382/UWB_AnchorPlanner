// Zustand store for editor state.
//
// We hold the SiteModel as the single source of truth and treat all edits
// (scale, walls, zones, columns, etc.) as pure functional updates on it.
// Streamlit sync happens explicitly via `syncToStreamlit()` — not on every
// keystroke — so we don't spam the bridge with intermediate states.
//
// Transient editor state (the active tool + any in-flight pending drag /
// polygon / wall draw) lives next to the canonical state in this same
// store so all tools can share consistent atomicity guarantees.

import { Streamlit } from "streamlit-component-lib";
import { create } from "zustand";
import type {
  CeilingZone,
  Column,
  ManualCandidate,
  NoMountZone,
  Obstacle,
  Point2D,
  Rack,
  ReferencePoint,
  ScaleLine,
  SiteModel,
  TrackingZone,
  Wall,
} from "./types";

export type Tool =
  | "select"
  | "set_scale"
  | "wall"
  | "tracking_zone"
  | "obstacle"
  | "rack"
  | "ceiling_zone"
  | "no_mount_zone"
  | "column"
  | "manual_candidate"
  | "reference_point";

export interface PendingScaleLine {
  start: Point2D;
  current: Point2D;
  committed: boolean; // mouseup happened; input is showing
}

export interface PendingWall {
  start: Point2D;
  current: Point2D; // hover position before second click
}

export type PolygonTarget =
  | "tracking_zone"
  | "obstacle"
  | "rack"
  | "ceiling_zone"
  | "no_mount_zone";

export interface PendingPolygon {
  target: PolygonTarget;
  vertices: Point2D[]; // confirmed clicks
  hover: Point2D | null; // last mouse position (renders the open segment)
}

// Two-click rectangle draft: anchor corner + live opposite corner. Most
// obstacles on a floor plan are axis-aligned boxes; clicking 4 corners
// of a polygon to trace one is busywork (and the open-ring rubber band
// reads as broken). The workbench's obstacle tool draws these instead.
export interface PendingRect {
  target: PolygonTarget;
  anchor: Point2D;
  current: Point2D;
}

// Object types that can be selected and edited via the property panel.
// `reference_point` is a singleton, identified by the sentinel id "reference".
export type SelectableType =
  | "wall"
  | "tracking_zone"
  | "obstacle"
  | "rack"
  | "ceiling_zone"
  | "no_mount_zone"
  | "column"
  | "manual_candidate"
  | "reference_point";

export interface SelectedObject {
  type: SelectableType;
  id: string;
}

// Partial patches for each object type. `keyof` would be elegant but we have
// nine collections; a discriminated union with `any`-typed patches keeps the
// store dispatcher one switch instead of nine generic functions.
export type ObjectPatch =
  | Partial<Wall>
  | Partial<TrackingZone>
  | Partial<Obstacle>
  | Partial<Rack>
  | Partial<CeilingZone>
  | Partial<NoMountZone>
  | Partial<Column>
  | Partial<ManualCandidate>
  | Partial<ReferencePoint>;

// Context menu (right-click on candidate markers).
//
// Only Columns and Manual Mount Points are "candidate-bearing" geometry in
// v1 (walls and racks produce N candidates each at generation time, which
// is too fine-grained to expose individually). The menu opens on right-
// click and offers Force / Ban / Lock / Clear / Delete.
export interface ContextMenuState {
  x: number; // viewport pixel coordinates
  y: number;
  type: SelectableType;
  objectId: string;
}

interface EditorState {
  // ---- canonical state ----
  siteModel: SiteModel | null;

  // ---- transient UI state ----
  activeTool: Tool;
  pendingScaleLine: PendingScaleLine | null;
  pendingWall: PendingWall | null;
  pendingPolygon: PendingPolygon | null;
  pendingRect: PendingRect | null;
  selectedObject: SelectedObject | null;
  // Marquee (drag-a-box) selection in Select mode: the in-flight drag
  // rectangle and the objects it captured. Mass delete is the use case —
  // clearing dozens of junk detection lines one click at a time is the
  // single most painful correction chore.
  marquee: { start: Point2D; current: Point2D } | null;
  multiSelection: SelectedObject[];
  contextMenu: ContextMenuState | null;

  // ---- undo/redo ----
  historyPast: SiteModel[];
  historyFuture: SiteModel[];

  // ---- echo tracking ----
  // Canonical forms of the last few models pushed to Python. The args
  // sync effect consults this to ignore stale echoes of our own edits.
  sentRing: string[];

  // ---- actions ----
  setSiteModel: (s: SiteModel) => void;
  setActiveTool: (t: Tool) => void;

  // Selection
  setSelectedObject: (sel: SelectedObject | null) => void;
  clearSelection: () => void;
  updateObject: (
    type: SelectableType,
    id: string,
    patch: ObjectPatch
  ) => void;
  deleteObject: (type: SelectableType, id: string) => void;

  // Transform (drag-to-move and per-vertex drag)
  moveObject: (type: SelectableType, id: string, dx: number, dy: number) => void;
  moveVertex: (
    type: SelectableType,
    id: string,
    vertexIndex: number,
    x: number,
    y: number
  ) => void;

  // Rack endcaps
  addRackEndcap: (rackId: string, point: Point2D) => void;
  removeRackEndcap: (rackId: string, index: number) => void;
  moveRackEndcap: (rackId: string, index: number, x: number, y: number) => void;

  // Candidate-flag controls (force / ban / lock).
  // Mutual exclusion: forcing a candidate that was banned clears the ban,
  // and vice versa. Lock is independent.
  toggleForceCandidate: (candidateId: string) => void;
  toggleBanCandidate: (candidateId: string) => void;
  toggleLockCandidate: (candidateId: string) => void;
  clearCandidateFlags: (candidateId: string) => void;

  // Context menu
  openContextMenu: (menu: ContextMenuState) => void;
  closeContextMenu: () => void;

  // Undo / redo
  undo: () => void;
  redo: () => void;
  canUndo: () => boolean;
  canRedo: () => boolean;

  // Scale-tool actions
  beginScaleDraw: (start: Point2D) => void;
  updateScaleDraw: (current: Point2D) => void;
  completeScaleDraw: () => void;
  cancelScaleDraw: () => void;
  commitScale: (realDistance: number) => void;

  // Wall-tool actions (two-click flow: start, then commit on second click)
  beginWallDraw: (start: Point2D) => void;
  updateWallDraw: (current: Point2D) => void;
  completeWallDraw: () => void;
  cancelWallDraw: () => void;

  // Polygon-tool actions
  startPolygon: (target: PolygonTarget, first: Point2D) => void;
  addPolygonVertex: (p: Point2D) => void;
  updatePolygonCursor: (p: Point2D) => void;
  popPolygonVertex: () => void;
  completePolygon: () => void;
  cancelPolygon: () => void;

  // Rect-tool actions (two-click axis-aligned box → 4-corner polygon)
  beginRectDraw: (target: PolygonTarget, anchor: Point2D) => void;
  updateRectDraw: (p: Point2D) => void;
  completeRectDraw: () => void;
  cancelRectDraw: () => void;

  // Marquee-selection actions (Select mode drag → multi-select → delete)
  beginMarquee: (p: Point2D) => void;
  updateMarquee: (p: Point2D) => void;
  completeMarquee: () => void;
  cancelMarquee: () => void;
  deleteMultiSelection: () => void;

  // Point-tool actions (one-click commits immediately)
  addColumn: (p: Point2D) => void;
  addManualCandidate: (p: Point2D) => void;
  setReferencePoint: (p: Point2D) => void;

  // Streamlit sync
  syncToStreamlit: () => void;
}

const MIN_SCALE_PIXELS = 10;
const MIN_WALL_PIXELS = 8;
const MIN_POLYGON_VERTICES = 3;
const MAX_HISTORY = 50;
// A double-click fires two click events before dblclick, which used to
// add two stacked vertices at the close point — and a polygon whose ring
// collapses below 3 distinct points fails Python-side validation and
// silently vanishes. Vertices closer than this to the previous one are
// ignored.
const MIN_VERTEX_GAP_PX = 3;
// Echo memory: canonical forms of the last models we sent to Python, so
// a late echo of our own edit is never mistaken for a Python-side change.
const SENT_RING_SIZE = 8;

// Order-independent, null-stripped serialization. Python (pydantic) and
// JS stringify the same model differently (key order, explicit nulls);
// comparing canonical forms answers "is this semantically the same
// model?" — the test that decides echo vs. genuine update.
export function canonicalJson(v: unknown): string {
  if (Array.isArray(v)) return "[" + v.map(canonicalJson).join(",") + "]";
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    const keys = Object.keys(o)
      .filter((k) => o[k] !== null && o[k] !== undefined)
      .sort();
    return (
      "{" +
      keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(o[k])).join(",") +
      "}"
    );
  }
  return JSON.stringify(v);
}

// Drop consecutive duplicate vertices (and a last==first wraparound) so
// committed rings always satisfy the schema's "≥3 distinct points" rule.
function dedupeRing(verts: Point2D[]): Point2D[] {
  const out: Point2D[] = [];
  for (const p of verts) {
    const last = out[out.length - 1];
    if (last && Math.hypot(last.x - p.x, last.y - p.y) < MIN_VERTEX_GAP_PX) {
      continue;
    }
    out.push(p);
  }
  while (
    out.length > 1 &&
    Math.hypot(
      out[0].x - out[out.length - 1].x,
      out[0].y - out[out.length - 1].y
    ) < MIN_VERTEX_GAP_PX
  ) {
    out.pop();
  }
  return out;
}

function translatePoints(pts: Point2D[], dx: number, dy: number): Point2D[] {
  return pts.map((p) => ({ x: p.x + dx, y: p.y + dy }));
}

// Translate a SiteModel object id to the candidate id used by the Python
// generator in `anchorplan/optimize/candidates.py`. Walls and obstacles
// don't produce single candidates (a wall generates N spaced candidates),
// so they're not selectable for force/ban in v1. Racks similarly produce
// N endcap candidates; v1 skips per-endcap flagging.
//
// **Keep this prefix table in sync with `candidates.py`.** Renaming a
// prefix on the Python side requires updating this function too.
export function candidateIdFor(type: SelectableType, objectId: string): string {
  switch (type) {
    case "column":
      return `col_${objectId}`;
    case "manual_candidate":
      return `manual_${objectId}`;
    default:
      // Walls/zones/obstacles aren't candidate-bearing in v1.
      return objectId;
  }
}

// Build the partial state update for an action that mutates SiteModel and
// should be undoable. Captures the *current* (pre-change) siteModel into
// historyPast and clears historyFuture.
function withHistory(
  current: SiteModel | null,
  historyPast: SiteModel[],
  next: SiteModel
): {
  siteModel: SiteModel;
  historyPast: SiteModel[];
  historyFuture: SiteModel[];
} {
  if (!current) {
    return { siteModel: next, historyPast: [], historyFuture: [] };
  }
  const past = [...historyPast, current];
  return {
    siteModel: next,
    historyPast: past.length > MAX_HISTORY ? past.slice(-MAX_HISTORY) : past,
    historyFuture: [],
  };
}

// After undo/redo, the restored SiteModel may no longer contain the
// previously-selected object — clear selection in that case.
function resolveSelectionAfter(
  sel: SelectedObject | null,
  restored: SiteModel
): SelectedObject | null {
  if (!sel) return null;
  if (sel.type === "reference_point") {
    return restored.reference_point ? sel : null;
  }
  const collections = {
    wall: restored.walls,
    tracking_zone: restored.tracking_zones,
    obstacle: restored.obstacles,
    rack: restored.racks,
    ceiling_zone: restored.ceiling_zones,
    no_mount_zone: restored.no_mount_zones,
    column: restored.columns,
    manual_candidate: restored.manual_candidates,
  } as const;
  const coll = collections[sel.type];
  return coll.some((o) => o.id === sel.id) ? sel : null;
}

function pixelLength(a: Point2D, b: Point2D): number {
  return Math.hypot(b.x - a.x, b.y - a.y);
}

function nextId(prefix: string, existing: { id: string }[]): string {
  const ids = new Set(existing.map((e) => e.id));
  let i = 1;
  // eslint-disable-next-line no-constant-condition
  while (true) {
    const candidate = `${prefix}_${i}`;
    if (!ids.has(candidate)) return candidate;
    i += 1;
  }
}

// Default object factories. Match the Pydantic schema defaults so the
// optimizer can ingest fresh edits without further mutation.

function newWall(p1: Point2D, p2: Point2D, id: string): Wall {
  return {
    id,
    p1,
    p2,
    height_m: 3.0,
    material_id: null,
    blocks_los: null,
    reflection_risk: "medium",
  };
}

function newTrackingZone(polygon: Point2D[], id: string): TrackingZone {
  return {
    id,
    polygon,
    mount_height_default_m: 3.0,
    allowed_mount_types: ["wall", "ceiling", "column", "rack", "manual"],
  };
}

function newObstacle(polygon: Point2D[], id: string): Obstacle {
  return {
    id,
    polygon,
    object_type: "obstacle",
    material_id: null,
    blocks_los: null,
    reflection_risk: "medium",
  };
}

function newRack(polygon: Point2D[], id: string): Rack {
  return {
    id,
    polygon,
    material_id: null,
    mountable_endcaps: [],
  };
}

function newCeilingZone(polygon: Point2D[], id: string): CeilingZone {
  return {
    id,
    polygon,
    grid_spacing_m: 5.0,
    mount_height_m: 4.5,
  };
}

function newNoMountZone(polygon: Point2D[], id: string): NoMountZone {
  return { id, polygon };
}

function newColumn(p: Point2D, id: string): Column {
  return {
    id,
    x: p.x,
    y: p.y,
    material_id: null,
    mountable: true,
    mount_height_m: 3.0,
  };
}

function newManualCandidate(p: Point2D, id: string): ManualCandidate {
  return {
    id,
    x: p.x,
    y: p.y,
    mount_type: "wall",
    mount_height_m: 3.0,
    antenna_orientation: "wall_horizontal",
    preferred: false,
  };
}

function newReferencePoint(p: Point2D): ReferencePoint {
  return { x: p.x, y: p.y, label: "reference" };
}

export const useEditorStore = create<EditorState>((set, get) => ({
  siteModel: null,
  activeTool: "select",
  pendingScaleLine: null,
  pendingWall: null,
  pendingPolygon: null,
  pendingRect: null,
  selectedObject: null,
  marquee: null,
  multiSelection: [],
  contextMenu: null,
  historyPast: [],
  historyFuture: [],
  sentRing: [],

  setSiteModel: (s) =>
    // Initial load from Python: do NOT push onto history. History only
    // tracks user-initiated mutations within this session.
    set({ siteModel: s, historyPast: [], historyFuture: [] }),
  setActiveTool: (t) =>
    set((state) => ({
      activeTool: t,
      // Switching tools always clears any non-matching pending state.
      pendingScaleLine: t === "set_scale" ? state.pendingScaleLine : null,
      pendingWall: t === "wall" ? state.pendingWall : null,
      pendingPolygon:
        state.pendingPolygon && state.pendingPolygon.target === polygonTargetForTool(t)
          ? state.pendingPolygon
          : null,
      pendingRect:
        state.pendingRect && state.pendingRect.target === polygonTargetForTool(t)
          ? state.pendingRect
          : null,
      // Selection survives tool switches — common workflow is "click an
      // anchor, switch to Wall to add one near it, switch back to Select."
      selectedObject: state.selectedObject,
    })),

  // -------- selection -----------------------------------------------------

  setSelectedObject: (sel) =>
    set({ selectedObject: sel, multiSelection: [] }),
  clearSelection: () => set({ selectedObject: null, multiSelection: [] }),

  // -------- undo/redo helpers --------------------------------------------
  //
  // pushHistory() captures the CURRENT siteModel before applying a change.
  // Call it inside every committing action that should be undoable. Adds
  // to historyPast and clears historyFuture (new edits invalidate the
  // redo branch). We avoid calling pushHistory in updateObject so that
  // typing in the property panel doesn't fragment history per keystroke.

  canUndo: () => get().historyPast.length > 0,
  canRedo: () => get().historyFuture.length > 0,

  undo: () => {
    const state = get();
    if (state.historyPast.length === 0 || !state.siteModel) return;
    const past = state.historyPast.slice();
    const previous = past.pop()!;
    set({
      siteModel: previous,
      historyPast: past,
      historyFuture: [state.siteModel, ...state.historyFuture].slice(
        0,
        MAX_HISTORY
      ),
      selectedObject: resolveSelectionAfter(state.selectedObject, previous),
    });
    get().syncToStreamlit();
  },

  redo: () => {
    const state = get();
    if (state.historyFuture.length === 0 || !state.siteModel) return;
    const [next, ...rest] = state.historyFuture;
    set({
      siteModel: next,
      historyPast: [...state.historyPast, state.siteModel].slice(-MAX_HISTORY),
      historyFuture: rest,
      selectedObject: resolveSelectionAfter(state.selectedObject, next),
    });
    get().syncToStreamlit();
  },

  updateObject: (type, id, patch) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;

    const next: SiteModel = { ...site };
    switch (type) {
      case "wall":
        next.walls = site.walls.map((w) =>
          w.id === id ? { ...w, ...(patch as Partial<Wall>) } : w
        );
        break;
      case "tracking_zone":
        next.tracking_zones = site.tracking_zones.map((z) =>
          z.id === id ? { ...z, ...(patch as Partial<TrackingZone>) } : z
        );
        break;
      case "obstacle":
        next.obstacles = site.obstacles.map((o) =>
          o.id === id ? { ...o, ...(patch as Partial<Obstacle>) } : o
        );
        break;
      case "rack":
        next.racks = site.racks.map((r) =>
          r.id === id ? { ...r, ...(patch as Partial<Rack>) } : r
        );
        break;
      case "ceiling_zone":
        next.ceiling_zones = site.ceiling_zones.map((z) =>
          z.id === id ? { ...z, ...(patch as Partial<CeilingZone>) } : z
        );
        break;
      case "no_mount_zone":
        next.no_mount_zones = site.no_mount_zones.map((z) =>
          z.id === id ? { ...z, ...(patch as Partial<NoMountZone>) } : z
        );
        break;
      case "column":
        next.columns = site.columns.map((c) =>
          c.id === id ? { ...c, ...(patch as Partial<Column>) } : c
        );
        break;
      case "manual_candidate":
        next.manual_candidates = site.manual_candidates.map((m) =>
          m.id === id ? { ...m, ...(patch as Partial<ManualCandidate>) } : m
        );
        break;
      case "reference_point":
        if (!site.reference_point) return;
        next.reference_point = {
          ...site.reference_point,
          ...(patch as Partial<ReferencePoint>),
        };
        break;
    }
    set({ siteModel: next });
    get().syncToStreamlit();
  },

  deleteObject: (type, id) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;

    const next: SiteModel = { ...site };
    switch (type) {
      case "wall":
        next.walls = site.walls.filter((w) => w.id !== id);
        break;
      case "tracking_zone":
        next.tracking_zones = site.tracking_zones.filter((z) => z.id !== id);
        break;
      case "obstacle":
        next.obstacles = site.obstacles.filter((o) => o.id !== id);
        break;
      case "rack":
        next.racks = site.racks.filter((r) => r.id !== id);
        break;
      case "ceiling_zone":
        next.ceiling_zones = site.ceiling_zones.filter((z) => z.id !== id);
        break;
      case "no_mount_zone":
        next.no_mount_zones = site.no_mount_zones.filter((z) => z.id !== id);
        break;
      case "column":
        next.columns = site.columns.filter((c) => c.id !== id);
        break;
      case "manual_candidate":
        next.manual_candidates = site.manual_candidates.filter(
          (m) => m.id !== id
        );
        break;
      case "reference_point":
        next.reference_point = null;
        break;
    }

    set({
      ...withHistory(site, state.historyPast, next),
      selectedObject:
        state.selectedObject?.type === type && state.selectedObject.id === id
          ? null
          : state.selectedObject,
    });
    get().syncToStreamlit();
  },

  // -------- transform (drag-to-move) -------------------------------------

  moveObject: (type, id, dx, dy) => {
    if (dx === 0 && dy === 0) return;
    const state = get();
    const site = state.siteModel;
    if (!site) return;

    const next: SiteModel = { ...site };
    switch (type) {
      case "wall":
        next.walls = site.walls.map((w) =>
          w.id !== id
            ? w
            : {
                ...w,
                p1: { x: w.p1.x + dx, y: w.p1.y + dy },
                p2: { x: w.p2.x + dx, y: w.p2.y + dy },
              }
        );
        break;
      case "tracking_zone":
        next.tracking_zones = site.tracking_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: translatePoints(z.polygon, dx, dy) }
        );
        break;
      case "obstacle":
        next.obstacles = site.obstacles.map((o) =>
          o.id !== id ? o : { ...o, polygon: translatePoints(o.polygon, dx, dy) }
        );
        break;
      case "rack":
        // Rack endcaps live in the rack's frame and translate with it.
        next.racks = site.racks.map((r) =>
          r.id !== id
            ? r
            : {
                ...r,
                polygon: translatePoints(r.polygon, dx, dy),
                mountable_endcaps: translatePoints(r.mountable_endcaps, dx, dy),
              }
        );
        break;
      case "ceiling_zone":
        next.ceiling_zones = site.ceiling_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: translatePoints(z.polygon, dx, dy) }
        );
        break;
      case "no_mount_zone":
        next.no_mount_zones = site.no_mount_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: translatePoints(z.polygon, dx, dy) }
        );
        break;
      case "column":
        next.columns = site.columns.map((c) =>
          c.id !== id ? c : { ...c, x: c.x + dx, y: c.y + dy }
        );
        break;
      case "manual_candidate":
        next.manual_candidates = site.manual_candidates.map((m) =>
          m.id !== id ? m : { ...m, x: m.x + dx, y: m.y + dy }
        );
        break;
      case "reference_point":
        if (!site.reference_point) return;
        next.reference_point = {
          ...site.reference_point,
          x: site.reference_point.x + dx,
          y: site.reference_point.y + dy,
        };
        break;
    }
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  moveVertex: (type, id, vertexIndex, x, y) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;

    const next: SiteModel = { ...site };
    const replaceVertex = (poly: Point2D[]): Point2D[] =>
      poly.map((p, i) => (i === vertexIndex ? { x, y } : p));

    switch (type) {
      case "wall":
        next.walls = site.walls.map((w) => {
          if (w.id !== id) return w;
          if (vertexIndex === 0) return { ...w, p1: { x, y } };
          if (vertexIndex === 1) return { ...w, p2: { x, y } };
          return w;
        });
        break;
      case "tracking_zone":
        next.tracking_zones = site.tracking_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: replaceVertex(z.polygon) }
        );
        break;
      case "obstacle":
        next.obstacles = site.obstacles.map((o) =>
          o.id !== id ? o : { ...o, polygon: replaceVertex(o.polygon) }
        );
        break;
      case "rack":
        next.racks = site.racks.map((r) =>
          r.id !== id ? r : { ...r, polygon: replaceVertex(r.polygon) }
        );
        break;
      case "ceiling_zone":
        next.ceiling_zones = site.ceiling_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: replaceVertex(z.polygon) }
        );
        break;
      case "no_mount_zone":
        next.no_mount_zones = site.no_mount_zones.map((z) =>
          z.id !== id ? z : { ...z, polygon: replaceVertex(z.polygon) }
        );
        break;
      // Point-shaped objects don't have vertices.
      case "column":
      case "manual_candidate":
      case "reference_point":
        return;
    }
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  // -------- rack endcaps --------------------------------------------------

  addRackEndcap: (rackId, point) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const next: SiteModel = {
      ...site,
      racks: site.racks.map((r) =>
        r.id !== rackId
          ? r
          : { ...r, mountable_endcaps: [...r.mountable_endcaps, point] }
      ),
    };
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  removeRackEndcap: (rackId, index) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const next: SiteModel = {
      ...site,
      racks: site.racks.map((r) =>
        r.id !== rackId
          ? r
          : {
              ...r,
              mountable_endcaps: r.mountable_endcaps.filter(
                (_, i) => i !== index
              ),
            }
      ),
    };
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  moveRackEndcap: (rackId, index, x, y) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const next: SiteModel = {
      ...site,
      racks: site.racks.map((r) =>
        r.id !== rackId
          ? r
          : {
              ...r,
              mountable_endcaps: r.mountable_endcaps.map((p, i) =>
                i === index ? { x, y } : p
              ),
            }
      ),
    };
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  // -------- candidate flags (force / ban / lock) -------------------------

  toggleForceCandidate: (candidateId) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const c = site.constraints;
    const isForced = c.forced_candidate_ids.includes(candidateId);
    const nextConstraints = {
      ...c,
      forced_candidate_ids: isForced
        ? c.forced_candidate_ids.filter((x) => x !== candidateId)
        : [...c.forced_candidate_ids, candidateId],
      // Mutual exclusion with banned — toggling force clears any prior ban.
      banned_candidate_ids: c.banned_candidate_ids.filter(
        (x) => x !== candidateId
      ),
    };
    set(
      withHistory(site, state.historyPast, {
        ...site,
        constraints: nextConstraints,
      })
    );
    get().syncToStreamlit();
  },

  toggleBanCandidate: (candidateId) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const c = site.constraints;
    const isBanned = c.banned_candidate_ids.includes(candidateId);
    const nextConstraints = {
      ...c,
      banned_candidate_ids: isBanned
        ? c.banned_candidate_ids.filter((x) => x !== candidateId)
        : [...c.banned_candidate_ids, candidateId],
      forced_candidate_ids: c.forced_candidate_ids.filter(
        (x) => x !== candidateId
      ),
    };
    set(
      withHistory(site, state.historyPast, {
        ...site,
        constraints: nextConstraints,
      })
    );
    get().syncToStreamlit();
  },

  toggleLockCandidate: (candidateId) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const c = site.constraints;
    const isLocked = c.locked_anchor_ids.includes(candidateId);
    const nextConstraints = {
      ...c,
      locked_anchor_ids: isLocked
        ? c.locked_anchor_ids.filter((x) => x !== candidateId)
        : [...c.locked_anchor_ids, candidateId],
    };
    set(
      withHistory(site, state.historyPast, {
        ...site,
        constraints: nextConstraints,
      })
    );
    get().syncToStreamlit();
  },

  clearCandidateFlags: (candidateId) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const c = site.constraints;
    const nextConstraints = {
      forced_candidate_ids: c.forced_candidate_ids.filter(
        (x) => x !== candidateId
      ),
      banned_candidate_ids: c.banned_candidate_ids.filter(
        (x) => x !== candidateId
      ),
      locked_anchor_ids: c.locked_anchor_ids.filter((x) => x !== candidateId),
    };
    set(
      withHistory(site, state.historyPast, {
        ...site,
        constraints: nextConstraints,
      })
    );
    get().syncToStreamlit();
  },

  // -------- context menu -------------------------------------------------

  openContextMenu: (menu) => set({ contextMenu: menu }),
  closeContextMenu: () => set({ contextMenu: null }),

  // -------- scale ---------------------------------------------------------

  beginScaleDraw: (start) =>
    set({
      pendingScaleLine: { start, current: start, committed: false },
    }),

  updateScaleDraw: (current) =>
    set((state) =>
      state.pendingScaleLine && !state.pendingScaleLine.committed
        ? { pendingScaleLine: { ...state.pendingScaleLine, current } }
        : {}
    ),

  completeScaleDraw: () =>
    set((state) => {
      if (!state.pendingScaleLine) return {};
      if (
        pixelLength(
          state.pendingScaleLine.start,
          state.pendingScaleLine.current
        ) < MIN_SCALE_PIXELS
      ) {
        return { pendingScaleLine: null };
      }
      return {
        pendingScaleLine: { ...state.pendingScaleLine, committed: true },
      };
    }),

  cancelScaleDraw: () => set({ pendingScaleLine: null }),

  commitScale: (realDistance) => {
    const state = get();
    const p = state.pendingScaleLine;
    const site = state.siteModel;
    if (!p || !site || realDistance <= 0) return;
    const pxLen = pixelLength(p.start, p.current);
    if (pxLen < MIN_SCALE_PIXELS) return;
    const scaleLine: ScaleLine = {
      x1: p.start.x,
      y1: p.start.y,
      x2: p.current.x,
      y2: p.current.y,
      real_distance: realDistance,
    };
    const next: SiteModel = {
      ...site,
      blueprint: {
        ...site.blueprint,
        scale: { real_per_px: realDistance / pxLen, scale_line: scaleLine },
      },
    };
    set({
      ...withHistory(site, state.historyPast, next),
      pendingScaleLine: null,
      activeTool: "select",
    });
    get().syncToStreamlit();
  },

  // -------- wall ----------------------------------------------------------

  beginWallDraw: (start) => set({ pendingWall: { start, current: start } }),
  updateWallDraw: (current) =>
    set((state) =>
      state.pendingWall ? { pendingWall: { ...state.pendingWall, current } } : {}
    ),
  cancelWallDraw: () => set({ pendingWall: null }),

  completeWallDraw: () => {
    const state = get();
    const p = state.pendingWall;
    const site = state.siteModel;
    if (!p || !site) return;
    if (pixelLength(p.start, p.current) < MIN_WALL_PIXELS) {
      set({ pendingWall: null });
      return;
    }
    const id = nextId("wall", site.walls);
    const wall = newWall(p.start, p.current, id);
    const next: SiteModel = { ...site, walls: [...site.walls, wall] };
    set({
      ...withHistory(site, state.historyPast, next),
      pendingWall: null,
    });
    get().syncToStreamlit();
  },

  // -------- polygon -------------------------------------------------------

  startPolygon: (target, first) =>
    set({
      pendingPolygon: { target, vertices: [first], hover: first },
    }),

  addPolygonVertex: (p) =>
    set((state) => {
      if (!state.pendingPolygon) return {};
      const verts = state.pendingPolygon.vertices;
      const last = verts[verts.length - 1];
      // Double-clicks fire two click events first — swallow the stacked
      // duplicate instead of recording it.
      if (last && Math.hypot(last.x - p.x, last.y - p.y) < MIN_VERTEX_GAP_PX) {
        return {
          pendingPolygon: { ...state.pendingPolygon, hover: p },
        };
      }
      return {
        pendingPolygon: {
          ...state.pendingPolygon,
          vertices: [...verts, p],
          hover: p,
        },
      };
    }),

  updatePolygonCursor: (p) =>
    set((state) =>
      state.pendingPolygon
        ? {
            pendingPolygon: { ...state.pendingPolygon, hover: p },
          }
        : {}
    ),

  popPolygonVertex: () =>
    set((state) => {
      if (!state.pendingPolygon || state.pendingPolygon.vertices.length === 0) {
        return {};
      }
      const verts = state.pendingPolygon.vertices.slice(0, -1);
      if (verts.length === 0) return { pendingPolygon: null };
      return {
        pendingPolygon: { ...state.pendingPolygon, vertices: verts },
      };
    }),

  cancelPolygon: () => set({ pendingPolygon: null }),

  completePolygon: () => {
    const state = get();
    const pending = state.pendingPolygon;
    const site = state.siteModel;
    if (!pending || !site) return;
    // Commit a cleaned ring: stacked/wraparound duplicate vertices would
    // fail Python-side validation and make the whole polygon silently
    // vanish. If too few distinct points remain, stay in drawing mode so
    // the user can keep clicking instead of losing their work.
    const ring = dedupeRing(pending.vertices);
    if (ring.length < MIN_POLYGON_VERTICES) return;

    const next = commitRing(site, pending.target, ring);
    set({
      ...withHistory(site, state.historyPast, next),
      pendingPolygon: null,
    });
    get().syncToStreamlit();
  },

  // -------- rect tool -------------------------------------------------------

  beginRectDraw: (target, anchor) =>
    set({ pendingRect: { target, anchor, current: anchor } }),

  updateRectDraw: (p) =>
    set((state) =>
      state.pendingRect
        ? { pendingRect: { ...state.pendingRect, current: p } }
        : {}
    ),

  completeRectDraw: () => {
    const state = get();
    const pending = state.pendingRect;
    const site = state.siteModel;
    if (!pending || !site) return;
    const { anchor, current } = pending;
    // A degenerate box (second click on/near the first) stays pending —
    // same philosophy as polygons: never silently drop user intent.
    if (
      Math.abs(anchor.x - current.x) < MIN_VERTEX_GAP_PX ||
      Math.abs(anchor.y - current.y) < MIN_VERTEX_GAP_PX
    ) {
      return;
    }
    const x0 = Math.min(anchor.x, current.x);
    const x1 = Math.max(anchor.x, current.x);
    const y0 = Math.min(anchor.y, current.y);
    const y1 = Math.max(anchor.y, current.y);
    const ring: Point2D[] = [
      { x: x0, y: y0 },
      { x: x1, y: y0 },
      { x: x1, y: y1 },
      { x: x0, y: y1 },
    ];
    const next = commitRing(site, pending.target, ring);
    set({
      ...withHistory(site, state.historyPast, next),
      pendingRect: null,
    });
    get().syncToStreamlit();
  },

  cancelRectDraw: () => set({ pendingRect: null }),

  // -------- marquee selection ----------------------------------------------

  beginMarquee: (p) => set({ marquee: { start: p, current: p } }),

  updateMarquee: (p) =>
    set((state) =>
      state.marquee ? { marquee: { ...state.marquee, current: p } } : {}
    ),

  completeMarquee: () => {
    const state = get();
    const m = state.marquee;
    if (!m) return;
    const site = state.siteModel;
    const x0 = Math.min(m.start.x, m.current.x);
    const x1 = Math.max(m.start.x, m.current.x);
    const y0 = Math.min(m.start.y, m.current.y);
    const y1 = Math.max(m.start.y, m.current.y);
    // A tiny drag is just a click on empty canvas — clear selection,
    // matching the old stage-click behavior.
    if (!site || (x1 - x0 < 4 && y1 - y0 < 4)) {
      set({ marquee: null, multiSelection: [], selectedObject: null });
      return;
    }
    const inside = (p: Point2D) =>
      p.x >= x0 && p.x <= x1 && p.y >= y0 && p.y <= y1;
    // Window selection (CAD convention): an object is captured only when
    // it lies FULLY inside the box — dragging across a crowded area never
    // grabs the long perimeter wall that merely passes through.
    const hits: SelectedObject[] = [];
    for (const w of site.walls) {
      if (inside(w.p1) && inside(w.p2)) hits.push({ type: "wall", id: w.id });
    }
    for (const o of site.obstacles) {
      if (o.polygon.every(inside)) hits.push({ type: "obstacle", id: o.id });
    }
    for (const r of site.racks) {
      if (r.polygon.every(inside)) hits.push({ type: "rack", id: r.id });
    }
    set({
      marquee: null,
      multiSelection: hits,
      selectedObject: hits.length === 1 ? hits[0] : null,
    });
  },

  cancelMarquee: () => set({ marquee: null }),

  deleteMultiSelection: () => {
    const state = get();
    const site = state.siteModel;
    const sel = state.multiSelection;
    if (!site || sel.length === 0) return;
    const ids = new Set(sel.map((s) => s.type + ":" + s.id));
    const next: SiteModel = {
      ...site,
      walls: site.walls.filter((w) => !ids.has("wall:" + w.id)),
      obstacles: site.obstacles.filter((o) => !ids.has("obstacle:" + o.id)),
      racks: site.racks.filter((r) => !ids.has("rack:" + r.id)),
    };
    set({
      ...withHistory(site, state.historyPast, next),
      multiSelection: [],
      selectedObject: null,
    });
    get().syncToStreamlit();
  },

  // -------- points --------------------------------------------------------

  addColumn: (p) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const id = nextId("col", site.columns);
    const next: SiteModel = {
      ...site,
      columns: [...site.columns, newColumn(p, id)],
    };
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  addManualCandidate: (p) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    const id = nextId("mc", site.manual_candidates);
    const next: SiteModel = {
      ...site,
      manual_candidates: [
        ...site.manual_candidates,
        newManualCandidate(p, id),
      ],
    };
    set(withHistory(site, state.historyPast, next));
    get().syncToStreamlit();
  },

  setReferencePoint: (p) => {
    const state = get();
    const site = state.siteModel;
    if (!site) return;
    set({
      ...withHistory(site, state.historyPast, { ...site, reference_point: newReferencePoint(p) }),
    });
    get().syncToStreamlit();
  },

  // -------- streamlit -----------------------------------------------------

  syncToStreamlit: () => {
    const { siteModel, sentRing } = get();
    if (!siteModel) return;
    set({
      sentRing: [...sentRing, canonicalJson(siteModel)].slice(-SENT_RING_SIZE),
    });
    Streamlit.setComponentValue(JSON.stringify(siteModel));
  },
}));

// Append a closed ring to the collection `target` selects. Shared by the
// polygon tool (n clicks) and the rect tool (2 clicks → 4-corner ring).
function commitRing(
  site: SiteModel,
  target: PolygonTarget,
  verts: Point2D[]
): SiteModel {
  const next = { ...site };
  switch (target) {
    case "tracking_zone": {
      const id = nextId("tz", site.tracking_zones);
      next.tracking_zones = [
        ...site.tracking_zones,
        newTrackingZone(verts, id),
      ];
      break;
    }
    case "obstacle": {
      const id = nextId("obs", site.obstacles);
      next.obstacles = [...site.obstacles, newObstacle(verts, id)];
      break;
    }
    case "rack": {
      const id = nextId("rack", site.racks);
      next.racks = [...site.racks, newRack(verts, id)];
      break;
    }
    case "ceiling_zone": {
      const id = nextId("cz", site.ceiling_zones);
      next.ceiling_zones = [...site.ceiling_zones, newCeilingZone(verts, id)];
      break;
    }
    case "no_mount_zone": {
      const id = nextId("nmz", site.no_mount_zones);
      next.no_mount_zones = [
        ...site.no_mount_zones,
        newNoMountZone(verts, id),
      ];
      break;
    }
  }
  return next;
}

function polygonTargetForTool(t: Tool): PolygonTarget | null {
  switch (t) {
    case "tracking_zone":
    case "obstacle":
    case "rack":
    case "ceiling_zone":
    case "no_mount_zone":
      return t;
    default:
      return null;
  }
}

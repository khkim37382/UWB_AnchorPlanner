import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Boxes,
  Check,
  FileArchive,
  ImagePlus,
  Layers,
  Trash2,
} from "lucide-react";
import type { Overview, ProjectSummary } from "@/lib/api";
import { api } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { StatusBar } from "@/components/workspace/StatusBar";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

interface Props {
  data: Overview;
  sitePass: boolean | null;
  onNavigate: (s: string) => void;
  onReload: () => Promise<void> | void;
}

export function Project({ data, sitePass, onNavigate, onReload }: Props) {
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const blueprintRef = useRef<HTMLInputElement>(null);
  const pointcloudRef = useRef<HTMLInputElement>(null);
  const importRef = useRef<HTMLInputElement>(null);

  const refreshList = useCallback(async () => {
    setLoading(true);
    try {
      setProjects((await api.projects()).projects);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshList();
  }, [refreshList]);

  const newFromBlueprint = useCallback(
    async (file: File) => {
      setBusy("new");
      setError(null);
      try {
        const name = file.name.replace(/\.[^.]+$/, "");
        await api.newProject(file, name);
        await onReload();
        onNavigate("annotate"); // land in Annotate to detect/draw geometry
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setBusy(null);
      }
    },
    [onReload, onNavigate],
  );

  const newFromPointcloud = useCallback(
    async (file: File) => {
      setBusy("pointcloud");
      setError(null);
      try {
        const name = file.name.replace(/\.[^.]+$/, "");
        await api.newPointcloud(file, name);
        await onReload();
        onNavigate("annotate"); // land in Annotate to review extracted geometry
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setBusy(null);
      }
    },
    [onReload, onNavigate],
  );

  const importArchive = useCallback(
    async (file: File) => {
      setBusy("import");
      setError(null);
      try {
        await api.importProject(file);
        await onReload();
        onNavigate("overview");
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setBusy(null);
      }
    },
    [onReload, onNavigate],
  );

  const open = useCallback(
    async (id: string) => {
      setBusy(id);
      setError(null);
      try {
        await api.openProject(id);
        await onReload();
        onNavigate("overview");
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setBusy(null);
      }
    },
    [onReload, onNavigate],
  );

  const remove = useCallback(
    async (id: string) => {
      await api.deleteProject(id);
      await Promise.all([refreshList(), onReload()]);
    },
    [refreshList, onReload],
  );

  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool="select" onTool={() => {}} solving={busy !== null} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="project" onNavigate={onNavigate} />
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-5xl px-8 py-8">
            <div className="mb-6">
              <div className="overline mb-2 text-gold/80">Projects</div>
              <h1 className="font-display text-[28px] font-extrabold leading-none tracking-tight text-fg">
                Your projects
              </h1>
              <p className="mt-2 max-w-prose text-sm text-fg-muted">
                Start a new plan from a blueprint, import a saved{" "}
                <code className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[12px] text-gold">.anchorproj</code>,
                or open one you've worked on.
              </p>
            </div>

            <input ref={blueprintRef} type="file" accept=".pdf,.png,.jpg,.jpeg" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) void newFromBlueprint(f); e.target.value = ""; }} />
            <input ref={pointcloudRef} type="file" accept=".las,.laz" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) void newFromPointcloud(f); e.target.value = ""; }} />
            <input ref={importRef} type="file" accept=".anchorproj,.zip" className="hidden"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) void importArchive(f); e.target.value = ""; }} />

            {/* new project actions */}
            <div className="mb-7 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <button type="button" disabled={busy !== null} onClick={() => blueprintRef.current?.click()}
                className="group flex items-center gap-4 rounded-xl border border-dashed border-border-strong bg-surface/60 px-5 py-5 text-left transition-colors hover:border-gold/50 disabled:opacity-50">
                <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg border border-gold/30 bg-gold/10">
                  <ImagePlus className="h-5 w-5 text-gold" strokeWidth={1.75} />
                </span>
                <span>
                  <span className="block text-sm font-semibold text-fg">
                    {busy === "new" ? "Creating…" : "New from blueprint"}
                  </span>
                  <span className="mt-0.5 block text-[12px] text-fg-subtle">Upload a PDF / PNG / JPEG to start fresh</span>
                </span>
              </button>
              <button type="button" disabled={busy !== null} onClick={() => pointcloudRef.current?.click()}
                className="group flex items-center gap-4 rounded-xl border border-dashed border-border-strong bg-surface/60 px-5 py-5 text-left transition-colors hover:border-gold/50 disabled:opacity-50">
                <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg border border-gold/30 bg-gold/10">
                  <Boxes className="h-5 w-5 text-gold" strokeWidth={1.75} />
                </span>
                <span>
                  <span className="block text-sm font-semibold text-fg">
                    {busy === "pointcloud" ? "Scanning…" : "New from point cloud"}
                  </span>
                  <span className="mt-0.5 block text-[12px] text-fg-subtle">Upload a LAS / LAZ scan — walls auto-detected</span>
                </span>
              </button>
              <button type="button" disabled={busy !== null} onClick={() => importRef.current?.click()}
                className="group flex items-center gap-4 rounded-xl border border-dashed border-border-strong bg-surface/60 px-5 py-5 text-left transition-colors hover:border-gold/50 disabled:opacity-50">
                <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg border border-border bg-surface-2">
                  <FileArchive className="h-5 w-5 text-fg-muted" strokeWidth={1.75} />
                </span>
                <span>
                  <span className="block text-sm font-semibold text-fg">
                    {busy === "import" ? "Opening…" : "Import .anchorproj"}
                  </span>
                  <span className="mt-0.5 block text-[12px] text-fg-subtle">Open a saved project archive</span>
                </span>
              </button>
            </div>

            {error && (
              <div className="mb-4 flex items-start gap-2 rounded-md border border-danger/30 bg-danger/5 px-3 py-2 text-[12px] text-danger">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <div className="mb-3 flex items-center gap-2">
              <Layers className="h-4 w-4 text-fg-subtle" />
              <span className="overline">Library · {projects.length}</span>
            </div>

            {loading ? (
              <div className="py-16 text-center font-mono text-xs uppercase tracking-wider text-fg-subtle">
                Loading projects…
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {projects.map((p) => (
                  <div
                    key={p.id}
                    className={cn(
                      "group overflow-hidden rounded-xl border bg-surface shadow-card transition-colors",
                      p.active ? "border-gold/50" : "border-border hover:border-border-strong",
                    )}
                  >
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => open(p.id)}
                      className="block w-full text-left"
                    >
                      <div className="relative aspect-[4/3] overflow-hidden border-b border-border bg-[#F4F3ED]">
                        <img
                          src={api.projectThumb(p.id)}
                          alt={p.name}
                          className="h-full w-full object-contain p-2"
                          loading="lazy"
                        />
                        {p.active && (
                          <span className="absolute left-2 top-2">
                            <Badge tone="gold">Active</Badge>
                          </span>
                        )}
                        {busy === p.id && (
                          <span className="absolute inset-0 grid place-items-center bg-bg/50 font-mono text-[11px] text-gold">
                            Opening…
                          </span>
                        )}
                      </div>
                      <div className="px-4 pt-3">
                        <div className="truncate font-display text-sm font-semibold text-fg">{p.name}</div>
                        <div className="mt-1 font-mono text-[11px] text-fg-subtle">
                          {p.walls} walls · {p.obstacles} obstacles · {p.tracking_zones} zone
                          {p.tracking_zones === 1 ? "" : "s"}
                        </div>
                      </div>
                    </button>
                    <div className="flex items-center justify-between px-4 pb-3 pt-2">
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] text-fg-subtle">
                        {p.active ? <Check className="h-3 w-3 text-gold" /> : null}
                        {p.active ? "open" : "click to open"}
                      </span>
                      <button
                        type="button"
                        title="Delete project"
                        onClick={(e) => { e.stopPropagation(); void remove(p.id); }}
                        className="grid h-7 w-7 place-items-center rounded-md text-fg-subtle hover:bg-surface-2 hover:text-danger"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
      <StatusBar
        cursor={null}
        zoomPct={100}
        sitePass={sitePass}
        candidates={data.preflight.candidates}
        gridPoints={data.preflight.grid_points}
        hardware={data.project.hardware_profile_id}
        onFit={() => {}}
      />
    </div>
  );
}

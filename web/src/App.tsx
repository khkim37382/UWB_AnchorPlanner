import { useCallback, useEffect, useState } from "react";
import { Anchor, RefreshCw, ServerCrash } from "lucide-react";
import {
  api,
  type Coverage,
  type Overview as OverviewData,
  type ResultsData,
} from "@/lib/api";
import { Workspace } from "@/screens/Workspace";
import { Results } from "@/screens/Results";
import { Optimize } from "@/screens/Optimize";
import { Annotate } from "@/screens/Annotate";
import { Settings } from "@/screens/Settings";
import { Export } from "@/screens/Export";
import { Project } from "@/screens/Project";
import { Button } from "@/components/ui/button";

type Screen =
  | "project"
  | "overview"
  | "annotate"
  | "settings"
  | "optimize"
  | "results"
  | "export";
const SCREENS = ["project", "annotate", "settings", "optimize", "results", "export"];

export default function App() {
  const [screen, setScreen] = useState<Screen>(() => {
    const h = window.location.hash.replace("#", "");
    return SCREENS.includes(h) ? (h as Screen) : "overview";
  });
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  const [coverageLoading, setCoverageLoading] = useState(false);
  const [coverageError, setCoverageError] = useState<string | null>(null);
  const [results, setResults] = useState<ResultsData | null>(null);

  // coverage + per-point results share the cached solve on the server;
  // re-fetched on load and after a re-optimize so all screens stay consistent.
  const refreshSolveData = useCallback(async () => {
    setCoverageLoading(true);
    setCoverageError(null);
    try {
      const [cov, res] = await Promise.all([api.coverage(), api.results()]);
      setCoverage(cov);
      setResults(res);
    } catch (e) {
      setCoverageError(e instanceof Error ? e.message : String(e));
    } finally {
      setCoverageLoading(false);
    }
  }, []);

  // Run the optimizer at a chosen speed profile (grid / candidate spacing),
  // then refresh coverage + results. Drives the Fast/Medium/Slow buttons.
  const runProfile = useCallback(async (grid: number, cand: number) => {
    setCoverageLoading(true);
    setCoverageError(null);
    try {
      await api.optimize({ grid, cand, max_anchors: 80, refine: true, min_separation_m: 5 });
      const [cov, res] = await Promise.all([api.coverage(), api.results()]);
      setCoverage(cov);
      setResults(res);
    } catch (e) {
      setCoverageError(e instanceof Error ? e.message : String(e));
    } finally {
      setCoverageLoading(false);
    }
  }, []);

  const load = useCallback(async () => {
    // Load only the project snapshot — never auto-run the solver. Coverage /
    // results are computed on demand (Re-solve in the ribbon, or Optimize → Run).
    setOverviewError(null);
    try {
      setOverview(await api.overview());
      setCoverage(null);
      setResults(null);
    } catch (e) {
      setOverviewError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const navigate = useCallback((s: string) => {
    setScreen(s as Screen);
    window.location.hash = s === "overview" ? "" : `#${s}`;
  }, []);

  if (overviewError) {
    return (
      <div className="grid min-h-screen place-items-center bg-bg p-6">
        <div className="max-w-md rounded-xl border border-border bg-surface p-8 text-center shadow-card">
          <div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-lg border border-danger/30 bg-danger/10">
            <ServerCrash className="h-6 w-6 text-danger" />
          </div>
          <h2 className="font-display text-lg font-semibold text-fg">
            Can’t reach the AnchorPlan API
          </h2>
          <p className="mt-2 text-sm leading-relaxed text-fg-muted">
            The backend didn’t respond. Start it from the project root with{" "}
            <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[12px] text-gold">
              uvicorn anchorplan.api.main:app --port 8000
            </code>{" "}
            then retry.
          </p>
          <p className="mt-2 font-mono text-[11px] text-fg-subtle">{overviewError}</p>
          <Button variant="primary" className="mt-5" onClick={() => void load()}>
            <RefreshCw className="h-4 w-4" />
            Retry
          </Button>
        </div>
      </div>
    );
  }

  if (!overview) {
    return (
      <div className="grid min-h-screen place-items-center bg-bg">
        <div className="flex flex-col items-center gap-3 text-fg-subtle">
          <span className="grid h-12 w-12 animate-pulse place-items-center rounded-lg border border-gold/30 bg-gold/10">
            <Anchor className="h-6 w-6 text-gold" />
          </span>
          <span className="font-mono text-xs uppercase tracking-wider">
            Loading workspace…
          </span>
        </div>
      </div>
    );
  }

  const sitePass = coverage?.site_pass ?? null;

  if (screen === "project") {
    return (
      <Project
        data={overview}
        sitePass={sitePass}
        onNavigate={navigate}
        onReload={load}
      />
    );
  }

  if (screen === "annotate") {
    return <Annotate data={overview} sitePass={sitePass} onNavigate={navigate} />;
  }

  if (screen === "settings") {
    return (
      <Settings
        data={overview}
        sitePass={sitePass}
        onNavigate={navigate}
        onApplied={() => void refreshSolveData()}
      />
    );
  }

  if (screen === "export") {
    return <Export data={overview} sitePass={sitePass} onNavigate={navigate} />;
  }

  if (screen === "optimize") {
    return (
      <Optimize
        data={overview}
        coverage={coverage}
        onNavigate={navigate}
        onReoptimized={() => void refreshSolveData()}
      />
    );
  }

  if (screen === "results") {
    return (
      <Results
        data={overview}
        coverage={coverage}
        results={results}
        loading={coverageLoading}
        onNavigate={navigate}
        onSolve={() => void refreshSolveData()}
      />
    );
  }

  return (
    <Workspace
      data={overview}
      coverage={coverage}
      coverageLoading={coverageLoading}
      coverageError={coverageError}
      onNavigate={navigate}
      onSolve={() => void refreshSolveData()}
      onRunProfile={(g, c) => void runProfile(g, c)}
    />
  );
}

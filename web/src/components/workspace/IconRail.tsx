import {
  Activity,
  Anchor,
  Cpu,
  FileDown,
  FolderOpen,
  LayoutGrid,
  PencilRuler,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import { cn } from "@/lib/utils";

const NAV: { key: string; label: string; icon: LucideIcon }[] = [
  { key: "project", label: "Project", icon: FolderOpen },
  { key: "overview", label: "Workspace", icon: LayoutGrid },
  { key: "annotate", label: "Annotate", icon: PencilRuler },
  { key: "settings", label: "Settings", icon: SlidersHorizontal },
  { key: "optimize", label: "Optimize", icon: Cpu },
  { key: "results", label: "Results", icon: Activity },
  { key: "export", label: "Export", icon: FileDown },
];

// Slim module rail (VS Code / Figma activity-bar pattern) — icon-only nav.
const IMPLEMENTED = new Set([
  "project",
  "overview",
  "annotate",
  "settings",
  "optimize",
  "results",
  "export",
]);

export function IconRail({
  active = "overview",
  onNavigate,
}: {
  active?: string;
  onNavigate?: (key: string) => void;
}) {
  return (
    <nav className="flex w-14 shrink-0 flex-col items-center border-r border-border bg-surface/60 py-3">
      <div className="mb-3 grid h-9 w-9 place-items-center rounded-md border border-gold/30 bg-gold/10 shadow-gold-glow">
        <Anchor className="h-[18px] w-[18px] text-gold" strokeWidth={2.25} />
      </div>
      <div className="mb-3 h-px w-7 bg-border" />
      <ul className="flex flex-1 flex-col gap-1">
        {NAV.map(({ key, label, icon: Icon }) => {
          const isActive = key === active;
          const enabled = IMPLEMENTED.has(key);
          return (
            <li key={key}>
              <button
                type="button"
                title={enabled ? label : `${label} — not in this build yet`}
                aria-label={label}
                aria-current={isActive ? "page" : undefined}
                disabled={!enabled}
                onClick={() => enabled && onNavigate?.(key)}
                className={cn(
                  "group relative grid h-10 w-10 place-items-center rounded-md transition-colors",
                  isActive
                    ? "bg-surface-2 text-gold"
                    : enabled
                      ? "text-fg-subtle hover:bg-surface-2/60 hover:text-fg-muted"
                      : "cursor-not-allowed text-fg-subtle/40",
                )}
              >
                {isActive && (
                  <span className="absolute left-0 top-1.5 h-7 w-[3px] -translate-x-[7px] rounded-full bg-gold" />
                )}
                <Icon className="h-[19px] w-[19px]" strokeWidth={2} />
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

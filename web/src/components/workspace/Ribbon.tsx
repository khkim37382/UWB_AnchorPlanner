import {
  Hand,
  MousePointer2,
  Plus,
  RotateCw,
  Ruler,
  Save,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const TOOLS: { key: string; label: string; icon: LucideIcon; hint: string }[] = [
  { key: "select", label: "Select", icon: MousePointer2, hint: "V" },
  { key: "pan", label: "Pan", icon: Hand, hint: "H" },
  { key: "measure", label: "Measure", icon: Ruler, hint: "M" },
  { key: "anchor", label: "Add anchor", icon: Plus, hint: "A" },
];

interface RibbonProps {
  projectName: string;
  tool: string;
  onTool: (k: string) => void;
  solving: boolean;
  onResolve?: () => void;
}

export function Ribbon({ projectName, tool, onTool, solving, onResolve }: RibbonProps) {
  return (
    <header className="flex h-[52px] shrink-0 items-center justify-between border-b border-border bg-bg/85 px-4 py-2.5 backdrop-blur-md">
      <div className="flex items-center gap-3">
        <span className="text-sm font-medium text-fg">{projectName}</span>
        <span className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-fg-subtle">
          .anchorproj
        </span>
      </div>

      {/* tool group */}
      <div
        role="group"
        aria-label="Canvas tools"
        className="flex items-center gap-0.5 rounded-lg border border-border bg-surface p-1"
      >
        {TOOLS.map(({ key, label, icon: Icon, hint }) => {
          const isActive = key === tool;
          return (
            <button
              key={key}
              type="button"
              aria-pressed={isActive}
              title={`${label} (${hint})`}
              onClick={() => onTool(key)}
              className={cn(
                "flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] transition-colors",
                isActive
                  ? "bg-elevated text-fg shadow-sm"
                  : "text-fg-muted hover:text-fg",
              )}
            >
              <Icon className="h-4 w-4" strokeWidth={2} />
              <span className="hidden lg:inline">{label}</span>
            </button>
          );
        })}
      </div>

      <div className="flex items-center gap-2.5">
        {onResolve && (
          <Button variant="secondary" size="sm" disabled={solving} onClick={onResolve}>
            <RotateCw className={cn("h-4 w-4", solving && "animate-spin")} />
            {solving ? "Solving…" : "Run solve"}
          </Button>
        )}
        <Button variant="primary" size="sm">
          <Save className="h-4 w-4" />
          Save
        </Button>
      </div>
    </header>
  );
}

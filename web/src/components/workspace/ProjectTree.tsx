import { useState, type ReactNode } from "react";
import {
  Anchor,
  Box,
  ChevronRight,
  Cpu,
  Crosshair,
  Minus,
  Square,
  Target,
  type LucideIcon,
} from "lucide-react";
import type { AnchorPlacement, Overview } from "@/lib/api";
import { cn } from "@/lib/utils";
import { percentileLabel } from "@/lib/format";

function Group({
  icon: Icon,
  label,
  count,
  defaultOpen,
  children,
}: {
  icon: LucideIcon;
  label: string;
  count: number | string;
  defaultOpen?: boolean;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen ?? false);
  const hasChildren = Boolean(children);
  return (
    <div>
      <button
        type="button"
        onClick={() => hasChildren && setOpen((o) => !o)}
        className="group flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-sm text-fg-muted hover:bg-surface-2/60 hover:text-fg"
      >
        <ChevronRight
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-fg-subtle transition-transform",
            hasChildren ? "opacity-100" : "opacity-0",
            open && "rotate-90",
          )}
        />
        <Icon className="h-4 w-4 shrink-0 text-fg-subtle" strokeWidth={2} />
        <span className="flex-1 text-left">{label}</span>
        <span className="font-mono text-[11px] text-fg-subtle">{count}</span>
      </button>
      {open && hasChildren && <div className="ml-3.5 border-l border-border pl-2">{children}</div>}
    </div>
  );
}

function Leaf({
  label,
  meta,
  active,
  onClick,
}: {
  label: string;
  meta?: string;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex w-full items-center justify-between rounded-md px-2 py-1 text-[13px] transition-colors",
        active
          ? "bg-gold/10 text-gold"
          : "text-fg-subtle hover:bg-surface-2/60 hover:text-fg-muted",
        onClick ? "cursor-pointer" : "cursor-default",
      )}
    >
      <span className="flex items-center gap-2">
        <span
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            active ? "bg-gold" : "bg-fg-subtle/50",
          )}
        />
        {label}
      </span>
      {meta && <span className="font-mono text-[11px]">{meta}</span>}
    </button>
  );
}

interface Props {
  data: Overview;
  placements: AnchorPlacement[] | null;
  selected: number | null;
  onSelect: (i: number | null) => void;
}

export function ProjectTree({ data, placements, selected, onSelect }: Props) {
  const { composition, geometry, accuracy_targets, project } = data;

  const obstacleTypes = geometry.obstacles.reduce<Record<string, number>>((acc, o) => {
    acc[o.type] = (acc[o.type] ?? 0) + 1;
    return acc;
  }, {});

  return (
    <aside
      aria-label="Project tree"
      className="flex w-[252px] shrink-0 flex-col border-r border-border bg-surface/50"
    >
      <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
        <span className="overline">Project</span>
        <Crosshair className="h-3.5 w-3.5 text-fg-subtle" />
      </div>
      <div className="flex-1 overflow-y-auto p-2">
        <Group icon={Square} label="Tracking zones" count={composition.tracking_zones} defaultOpen>
          <Leaf label="floor" meta="zone" />
        </Group>

        <Group
          icon={Anchor}
          label="Anchors"
          count={placements ? placements.length : "…"}
          defaultOpen
        >
          {placements?.map((p, i) => (
            <Leaf
              key={p.id}
              label={`A${i + 1}`}
              meta={`${p.x.toFixed(1)}, ${p.y.toFixed(1)}`}
              active={selected === i}
              onClick={() => onSelect(i)}
            />
          ))}
        </Group>

        <Group icon={Minus} label="Walls" count={composition.walls} />

        <Group icon={Box} label="Obstacles" count={composition.obstacles}>
          {Object.entries(obstacleTypes).map(([type, n]) => (
            <Leaf key={type} label={type} meta={`×${n}`} />
          ))}
        </Group>

        <Group icon={Target} label="Accuracy targets" count={accuracy_targets.length}>
          {accuracy_targets.map((t, i) => (
            <Leaf
              key={i}
              label={`${percentileLabel(t.percentile)} ≤ ${t.threshold_m} m`}
              meta={`${t.required_area_pct}%`}
            />
          ))}
        </Group>

        <Group icon={Cpu} label="Hardware" count={1}>
          <Leaf label={project.hardware_name} meta={project.hardware_profile_id} />
        </Group>
      </div>
    </aside>
  );
}

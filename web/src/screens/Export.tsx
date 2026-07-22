import { useState } from "react";
import {
  Download,
  FileArchive,
  FileText,
  Grid3x3,
  Table2,
  type LucideIcon,
} from "lucide-react";
import type { Overview } from "@/lib/api";
import { api } from "@/lib/api";
import { IconRail } from "@/components/workspace/IconRail";
import { Ribbon } from "@/components/workspace/Ribbon";
import { StatusBar } from "@/components/workspace/StatusBar";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

interface Props {
  data: Overview;
  sitePass: boolean | null;
  onNavigate: (s: string) => void;
}

function DownloadCard({
  icon: Icon,
  title,
  format,
  desc,
  href,
  generate,
}: {
  icon: LucideIcon;
  title: string;
  format: string;
  desc: string;
  href?: string;
  generate?: boolean;
}) {
  const [busy, setBusy] = useState(false);

  const onGenerate = async () => {
    if (!href) return;
    setBusy(true);
    try {
      const res = await fetch(href);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = href.split("/").pop() ?? "report.pdf";
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="flex flex-col p-5">
      <div className="flex items-start justify-between">
        <div className="grid h-10 w-10 place-items-center rounded-lg border border-border bg-surface-2">
          <Icon className="h-5 w-5 text-gold" strokeWidth={1.75} />
        </div>
        <Badge tone="neutral">{format}</Badge>
      </div>
      <h3 className="mt-3.5 font-display text-[15px] font-semibold text-fg">{title}</h3>
      <p className="mt-1 flex-1 text-[13px] leading-relaxed text-fg-muted">{desc}</p>
      {generate ? (
        <Button variant="secondary" className="mt-4 w-full" disabled={busy} onClick={onGenerate}>
          <Download className="h-4 w-4" />
          {busy ? "Generating…" : "Generate & download"}
        </Button>
      ) : (
        <a
          href={href}
          className="mt-4 inline-flex h-9 w-full items-center justify-center gap-2 rounded-md border border-border bg-surface-2 px-4 text-sm font-medium text-fg transition-colors hover:border-border-strong hover:bg-elevated"
        >
          <Download className="h-4 w-4" />
          Download
        </a>
      )}
    </Card>
  );
}

export function Export({ data, sitePass, onNavigate }: Props) {
  return (
    <div className="flex h-screen flex-col bg-bg">
      <Ribbon projectName={data.project.name} tool="select" onTool={() => {}} solving={false} />
      <div className="flex min-h-0 flex-1">
        <IconRail active="export" onNavigate={onNavigate} />
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-4xl px-8 py-8">
            <div className="mb-6">
              <div className="overline mb-2 text-gold/80">Deliverables</div>
              <h1 className="font-display text-[28px] font-extrabold leading-none tracking-tight text-fg">
                Export
              </h1>
              <p className="mt-2 max-w-prose text-sm text-fg-muted">
                Hand-off artifacts for the committed {data.composition.walls}-wall site and its
                anchor solution. Everything is generated from the live project — nothing is mocked.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <DownloadCard
                icon={FileArchive}
                title="Project archive"
                format=".anchorproj"
                desc="The complete project: SiteModel JSON, the blueprint image, and cached results — re-openable later."
                href={api.exportUrls.project}
              />
              <DownloadCard
                icon={Table2}
                title="Anchor schedule"
                format="CSV"
                desc="One row per placed anchor: label, candidate id, X/Y/Z position, mount type, and source."
                href={api.exportUrls.anchorsCsv}
              />
              <DownloadCard
                icon={Grid3x3}
                title="Grid-point detail"
                format="CSV"
                desc="Per-grid-point coverage at 1 m resolution: pass/fail, p90/p99 error, detectable count, GDOP."
                href={api.exportUrls.gridCsv}
              />
              <DownloadCard
                icon={FileText}
                title="PDF report"
                format="PDF"
                desc="The 9-section deliverable: cover, assumptions, annotated blueprint, heatmaps, anchor schedule, weak zones, BOM, installer notes."
                href={api.exportUrls.pdf}
                generate
              />
            </div>
          </div>
        </div>
      </div>
      <StatusBar cursor={null} zoomPct={100} sitePass={sitePass}
        candidates={data.preflight.candidates} gridPoints={data.preflight.grid_points}
        hardware={data.project.hardware_profile_id} onFit={() => {}} />
    </div>
  );
}
